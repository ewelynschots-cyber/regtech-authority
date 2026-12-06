"""Consulta assistida das fontes oficiais sem integração automática permitida.

Verificado em 06/12/2026:
- MEDIADOR (MTE): sem API. A base aberta (dados.gov.br) aponta para uma pasta OneDrive do MTE
  (arquivos mensais, 15,1 GB, layout não publicado); a consulta pública é feita no site.
- CJPG (TJSP): sem API nem dados abertos; o formulário não busca por CNPJ ou nome de parte.
- JUS.BR (CNJ): consulta processual exige login gov.br, CPF/senha ou certificado digital.
- CENSEC (CNB): a API de busca de atos exige AppToken emitido para sistemas de cartórios; a consulta
  pública do CESDI é feita no site, por CPF/CNPJ.

A plataforma não coleta senhas, não contorna login ou captcha e não raspa páginas. O analista consulta
a fonte oficial, anexa o comprovante (PDF) aos documentos da empresa e registra aqui o resultado.
O registro guarda quem consultou, quando, o que foi pesquisado, o resultado e o SHA-256 do comprovante.
"""
import hashlib
import json
from datetime import datetime
from typing import Literal

from pathlib import Path

from fastapi import Depends, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import Column, String, Table, Text, select

from src.platform import storage as db

SOURCES = {
    'mediador': {'name': 'MEDIADOR — instrumentos coletivos (MTE)',
                 'url': 'https://mediador.trabalho.gov.br/sistemas/mediador/ConsultarInstColetivo',
                 'access': 'Sem API. Base aberta sem endereço oficial estável e sem layout publicado; consulta pública no site.'},
    'cjpg': {'name': 'CJPG — julgados de primeiro grau (TJSP)', 'url': 'https://esaj.tjsp.jus.br/cjpg/',
             'access': 'Sem API ou dados abertos; o formulário não busca por CNPJ ou nome de parte.'},
    'jusbr': {'name': 'JUS.BR — portal do Poder Judiciário (CNJ)', 'url': 'https://www.jus.br/',
              'access': 'Exige login gov.br, CPF/senha ou certificado digital da própria pessoa; sem API pública.'},
    'censec': {'name': 'CENSEC — central notarial (CNB)', 'url': 'https://censec.org.br/cesdi',
               'access': 'API de busca restrita a cartórios (AppToken); consulta pública do CESDI no site.'},
}
RESULTS = {'encontrado': 'Consta registro', 'nada_consta': 'Nada consta na consulta',
           'parcial': 'Consulta parcial', 'indisponivel': 'Fonte indisponível ou acesso negado'}

source_checks = Table('pilot_source_checks', db.metadata,
    Column('id', String, primary_key=True), Column('tenant_id', String, nullable=False, index=True),
    Column('company_id', String, nullable=False, index=True), Column('source', String, nullable=False),
    Column('created_by', String, nullable=False), Column('created_at', String, nullable=False),
    Column('input_json', Text, nullable=False), Column('evidence_sha256', String, nullable=False))


def canonical(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def sha256_text(text):
    return hashlib.sha256(text.encode()).hexdigest()


class SourceCheckInput(BaseModel):
    source: Literal['mediador', 'cjpg', 'jusbr', 'censec']
    result: Literal['encontrado', 'nada_consta', 'parcial', 'indisponivel']
    consulted_at: datetime
    query: str = Field(min_length=3, max_length=500)
    summary: str = Field(min_length=10, max_length=4000)
    reference: str = Field(default='', max_length=500)
    document_id: str | None = Field(default=None, max_length=64)

    @field_validator('consulted_at')
    @classmethod
    def with_timezone(cls, value):
        if value.utcoffset() is None:
            raise ValueError('Informe data e hora da consulta com fuso horário.')
        return value


def register_source_check_routes(app, engine, current_user, owned, event, uid, now):
    def verified(row):
        if sha256_text(row['input_json']) != row['evidence_sha256']:
            raise HTTPException(409, 'Falha de integridade do registro de consulta.')
        return {'id': row['id'], 'company_id': row['company_id'], 'source': row['source'],
                'created_at': row['created_at'], 'created_by': row['created_by'],
                'evidence_sha256': row['evidence_sha256'], **json.loads(row['input_json'])}

    @app.get('/sources.js', include_in_schema=False)
    def sources_script():
        return FileResponse(Path(__file__).with_name('sources.js'), media_type='application/javascript')

    @app.get('/api/source-checks/sources')
    def catalog(user=Depends(current_user)):
        return {'sources': [{'key': k} | v for k, v in SOURCES.items()], 'results': RESULTS}

    @app.post('/api/companies/{company_id}/source-checks', status_code=201)
    def record_check(company_id: str, data: SourceCheckInput, user=Depends(current_user)):
        if data.result in ('encontrado', 'nada_consta') and not data.document_id:
            raise HTTPException(422, 'Anexe o comprovante da consulta (PDF em Documentos) para registrar este resultado.')
        if data.consulted_at.timestamp() > datetime.now(data.consulted_at.tzinfo).timestamp() + 300:
            raise HTTPException(422, 'A data da consulta não pode estar no futuro.')
        with engine.begin() as c:
            owned(c, db.companies, company_id, user)
            document = None
            if data.document_id:
                document = owned(c, db.documents, data.document_id, user)
                if document['company_id'] != company_id:
                    raise HTTPException(422, 'O comprovante pertence a outra empresa.')
            content = canonical({
                'source': data.source, 'source_name': SOURCES[data.source]['name'],
                'source_url': SOURCES[data.source]['url'], 'access': SOURCES[data.source]['access'],
                'method': 'consulta_assistida', 'result': data.result, 'result_label': RESULTS[data.result],
                'consulted_at': data.consulted_at.isoformat(), 'query': data.query.strip(),
                'summary': data.summary.strip(), 'reference': data.reference.strip(),
                'document': document and {'id': document['id'], 'filename': document['filename'],
                                          'sha256': document['sha256']}})
            row = {'id': uid(), 'tenant_id': user['tenant_id'], 'company_id': company_id, 'source': data.source,
                   'created_by': user['id'], 'created_at': now(), 'input_json': content,
                   'evidence_sha256': sha256_text(content)}
            c.execute(source_checks.insert().values(**row))
            event(c, user, 'source_check:' + data.source, row['id'])
        return verified(row)

    @app.get('/api/companies/{company_id}/source-checks')
    def list_checks(company_id: str, offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100),
                    user=Depends(current_user)):
        with engine.connect() as c:
            owned(c, db.companies, company_id, user)
            rows = c.execute(select(source_checks).where(
                source_checks.c.tenant_id == user['tenant_id'], source_checks.c.company_id == company_id)
                .order_by(source_checks.c.created_at.desc(), source_checks.c.id).offset(offset).limit(limit)).mappings()
            checks = [verified(dict(r)) for r in rows]
            emails = dict(c.execute(select(db.users.c.id, db.users.c.email).where(
                db.users.c.tenant_id == user['tenant_id'])).all())
            return [check | {'created_by_email': emails.get(check['created_by'])} for check in checks]

    @app.get('/api/source-checks/{check_id}')
    def get_check(check_id: str, user=Depends(current_user)):
        with engine.connect() as c:
            return verified(owned(c, source_checks, check_id, user))
