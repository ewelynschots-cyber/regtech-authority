"""Preservação de PDFs originais e conferência manual autenticada."""
import hashlib
import json
from src.platform.extraction import extract_page
from src.platform.dfp_dre import extract_dre_page
from io import BytesIO
from typing import Literal
from urllib.parse import quote
from fastapi import Depends, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field, model_validator
from pypdf import PdfReader
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool
from src.platform import storage as db

MAX_BYTES = 20 * 1024 * 1024

class DocumentReview(BaseModel):
    decision: Literal['examined', 'request_information']
    rationale: str = Field(min_length=10, max_length=4000)
    page: int | None = Field(default=None, ge=1)

    @model_validator(mode='after')
    def check_reason(self):
        self.rationale = self.rationale.strip()
        if len(self.rationale) < 10:
            raise ValueError('Justifique a conferência.')
        return self


def validate_pdf(content):
    if not content.startswith(b'%PDF-'):
        raise ValueError('Envie um arquivo PDF válido.')
    reader = PdfReader(BytesIO(content), strict=True)
    if reader.is_encrypted:
        raise ValueError('PDF protegido por senha não é aceito. Envie uma cópia acessível.')
    count = len(reader.pages)
    if not 1 <= count <= 300:
        raise ValueError('O PDF deve conter de 1 a 300 páginas.')
    return count


def document_metadata(row):
    return {k: v for k, v in dict(row).items() if k != 'content'}


def register_document_routes(app, engine, current_user, owned, event, uid, now):
    @app.post('/api/companies/{company_id}/documents', status_code=201)
    async def upload_document(company_id: str, request: Request,
                              filename: str = Query(min_length=5, max_length=200),
                              user=Depends(current_user)):
        filename = filename.strip()
        if not filename.lower().endswith('.pdf') or any(ord(c) < 32 or c in '/\\' for c in filename):
            raise HTTPException(422, 'Use um nome simples terminado em .pdf.')
        with engine.connect() as connection:
            owned(connection, db.companies, company_id, user)
        content = bytearray()
        async for chunk in request.stream():
            if len(content) + len(chunk) > MAX_BYTES:
                raise HTTPException(413, 'O PDF deve ter até 20 MiB.')
            content.extend(chunk)
        payload = bytes(content)
        try:
            pages = await run_in_threadpool(validate_pdf, payload)
        except Exception as exc:
            raise HTTPException(422, 'PDF inválido, protegido ou fora do limite de 1 a 300 páginas.') from exc
        row = {'id': uid(), 'tenant_id': user['tenant_id'], 'company_id': company_id,
               'created_by': user['id'], 'created_at': now(), 'filename': filename,
               'size': len(payload), 'pages': pages, 'sha256': hashlib.sha256(payload).hexdigest(),
               'content': payload}
        with engine.begin() as connection:
            connection.execute(db.documents.insert().values(**row))
            event(connection, user, 'document_uploaded', row['id'])
        return document_metadata(row)

    @app.get('/api/companies/{company_id}/documents')
    def list_documents(company_id: str, offset: int = Query(0, ge=0),
                       limit: int = Query(100, ge=1, le=100), user=Depends(current_user)):
        with engine.connect() as connection:
            owned(connection, db.companies, company_id, user)
            columns = [c for c in db.documents.c if c.name != 'content']
            return [dict(r) for r in connection.execute(select(*columns).where(
                db.documents.c.company_id == company_id, db.documents.c.tenant_id == user['tenant_id']
            ).order_by(db.documents.c.created_at.desc(), db.documents.c.id).offset(offset).limit(limit)).mappings()]

    @app.get('/api/documents/{document_id}')
    def get_document(document_id: str, user=Depends(current_user)):
        with engine.connect() as connection:
            result = document_metadata(owned(connection, db.documents, document_id, user))
            result['reviews'] = [dict(r) for r in connection.execute(select(db.document_reviews).where(
                db.document_reviews.c.document_id == document_id, db.document_reviews.c.tenant_id == user['tenant_id']
            ).order_by(db.document_reviews.c.created_at, db.document_reviews.c.id)).mappings()]
            return result

    @app.post('/api/documents/{document_id}/extract', status_code=201)
    def extract_document(document_id: str, page: int = Query(ge=1, le=300), user=Depends(current_user)):
        return preserve_extraction(document_id, page, user, extract_page)

    @app.post('/api/documents/{document_id}/extract-dre', status_code=201)
    def extract_dre_document(document_id: str, page: int = Query(ge=1, le=300), user=Depends(current_user)):
        return preserve_extraction(document_id, page, user, extract_dre_page)

    def preserve_extraction(document_id, page, user, extractor):
        with engine.connect() as connection:
            document = owned(connection, db.documents, document_id, user)
        if hashlib.sha256(document['content']).hexdigest() != document['sha256']:
            raise HTTPException(409, 'Falha de integridade do arquivo preservado.')
        if page > document['pages']:
            raise HTTPException(422, 'A página indicada não existe no PDF.')
        try:
            result = extractor(document['content'], page)
        except Exception as exc:
            raise HTTPException(422, 'Não foi possível extrair esta página. Confira o original e use preenchimento manual.') from exc
        row = {'id': uid(), 'tenant_id': user['tenant_id'], 'document_id': document_id,
               'created_by': user['id'], 'created_at': now(), 'document_sha256': document['sha256'],
               'result_json': json.dumps(result, ensure_ascii=False)}
        with engine.begin() as connection:
            connection.execute(db.document_extractions.insert().values(**row))
            event(connection, user, 'document_text_extracted', row['id'])
        return {k: v for k, v in row.items() if k != 'result_json'} | {'result': result}

    @app.get('/api/documents/{document_id}/download')
    def download_document(document_id: str, user=Depends(current_user)):
        with engine.begin() as connection:
            row = owned(connection, db.documents, document_id, user)
            if hashlib.sha256(row['content']).hexdigest() != row['sha256']:
                raise HTTPException(409, 'Falha de integridade do arquivo preservado.')
            event(connection, user, 'document_downloaded', document_id)
        return Response(row['content'], media_type='application/pdf', headers={
            'Content-Disposition': "attachment; filename*=UTF-8''" + quote(row['filename'], safe=''),
            'Content-Security-Policy': "sandbox; default-src 'none'"})

    @app.post('/api/documents/{document_id}/reviews', status_code=201)
    def review_document(document_id: str, data: DocumentReview, user=Depends(current_user)):
        with engine.begin() as connection:
            document = owned(connection, db.documents, document_id, user)
            if data.page is not None and data.page > document['pages']:
                raise HTTPException(422, 'A página indicada não existe no PDF.')
            row = {'id': uid(), 'document_id': document_id, 'tenant_id': user['tenant_id'],
                   'user_id': user['id'], 'created_at': now(), **data.model_dump()}
            connection.execute(db.document_reviews.insert().values(**row))
            event(connection, user, 'document_review_recorded', document_id)
        return row
