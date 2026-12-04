"""API dos módulos de lastro e risco do emissor, com evidências e isolamento."""
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
from fastapi import Depends, HTTPException, Query
from fastapi.responses import FileResponse, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from src.platform import storage as db
from src.platform.diligence_routes import canonical, digest, unpack
from src.platform.documents import document_metadata
from src.platform.public_financial import fetch_issuer, fetch_fund, PublicSourceError
from src.platform.financial_risk import BackingInput, IssuerInput, FinancialReview, FinancialFindingReview, parse_backing_csv, CSV_TEMPLATE, evidence_refs, assess_backing, assess_issuer


def register_financial_routes(app, engine, current_user, owned, event, uid, now, demo):
    @app.get('/financial.js', include_in_schema=False)
    def script():return FileResponse(Path(__file__).with_name('financial.js'),media_type='application/javascript')

    def checked(c, report_id, user):
        row=unpack(owned(c,db.financial_reports,report_id,user))
        if digest(canonical({'input':row['input'],'assessment':row['assessment']}))!=row['evidence_sha256']:
            raise HTTPException(409,'Falha de integridade do relatório financeiro.')
        return row

    def finding_states(connection, report, user):
        states = [{'finding_index': i, 'status': 'pending', 'revision': 0, 'history': []}
                  for i in range(len(report['assessment']['findings']))]
        table = db.financial_finding_events
        rows = connection.execute(select(table).where(
            table.c.report_id == report['id'], table.c.tenant_id == user['tenant_id']
        ).order_by(table.c.finding_index, table.c.revision)).mappings()
        for raw in rows:
            row = dict(raw)
            expected = digest(canonical({key: value for key, value in row.items() if key != 'evidence_sha256'}))
            if expected != row['evidence_sha256'] or not 0 <= row['finding_index'] < len(states):
                raise HTTPException(409, 'Falha de integridade do histórico do alerta financeiro.')
            entry = unpack(row)
            state = states[row['finding_index']]
            previous_hash = state['history'][-1]['evidence_sha256'] if state['history'] else None
            if (row['revision'] != state['revision'] + 1
                or entry['input']['report_sha256'] != report['evidence_sha256']
                or entry['input']['finding'] != report['assessment']['findings'][row['finding_index']]
                or entry['input']['previous_event_sha256'] != previous_hash):
                raise HTTPException(409, 'Sequência ou vínculo do histórico do alerta financeiro inválido.')
            state.update(status=entry['input']['review']['status'], revision=row['revision'])
            state['history'].append(entry)
        return states

    @app.post('/api/financial/{report_id}/findings/{finding_index}/reviews', status_code=201)
    def review_finding(report_id: str, finding_index: int, data: FinancialFindingReview,
                       user=Depends(current_user)):
        try:
            with engine.begin() as connection:
                report = checked(connection, report_id, user)
                if not 0 <= finding_index < len(report['assessment']['findings']):
                    raise HTTPException(422, 'Alerta não pertence a este relatório.')
                state = finding_states(connection, report, user)[finding_index]
                if state['revision'] != data.expected_revision:
                    raise HTTPException(409, 'Este alerta recebeu outra revisão. Reabra o relatório antes de registrar a sua.')
                document = None
                if data.evidence.document_id:
                    original = owned(connection, db.documents, data.evidence.document_id, user)
                    if original['company_id'] != report['company_id'] or data.evidence.page > original['pages']:
                        raise HTTPException(422, 'PDF e página devem pertencer à empresa e existir.')
                    if hashlib.sha256(original['content']).hexdigest() != original['sha256']:
                        raise HTTPException(409, 'Falha de integridade do PDF.')
                    document = document_metadata(original)
                inputs = {
                    'review': data.model_dump(mode='json'), 'document': document,
                    'report_sha256': report['evidence_sha256'],
                    'finding': report['assessment']['findings'][finding_index],
                    'previous_event_sha256': state['history'][-1]['evidence_sha256'] if state['history'] else None,
                }
                row = {
                    'id': uid(), 'tenant_id': user['tenant_id'], 'report_id': report_id,
                    'finding_index': finding_index, 'revision': state['revision'] + 1,
                    'user_id': user['id'], 'created_at': now(), 'input_json': canonical(inputs),
                }
                row['evidence_sha256'] = digest(canonical(row))
                connection.execute(db.financial_finding_events.insert().values(**row))
                event(connection, user, 'financial_finding_review_recorded', row['id'])
            return unpack(row)
        except IntegrityError as exc:
            raise HTTPException(409, 'Este alerta recebeu outra revisão. Reabra o relatório antes de registrar a sua.') from exc

    @app.post('/api/companies/{company_id}/financial/public/issuer',status_code=201)
    async def public_issuer(company_id:str,user=Depends(current_user)):
        return await public_lookup('issuer',company_id,None,user)

    @app.post('/api/companies/{company_id}/financial/public/fund',status_code=201)
    async def public_fund(company_id:str,data:dict,user=Depends(current_user)):
        from src.platform.domain import normalize_cnpj
        try: cnpj=normalize_cnpj(data.get('cnpj',''))
        except (ValueError,TypeError):raise HTTPException(422,'Informe CNPJ numérico válido do fundo.')
        return await public_lookup('backing',company_id,cnpj,user)

    async def public_lookup(kind,company_id,cnpj,user):
        if demo:raise HTTPException(403,'Demonstração fictícia: consultas públicas desativadas.')
        with engine.connect() as c:company=owned(c,db.companies,company_id,user)
        try: payload=await (fetch_issuer(company['cnpj']) if kind=='issuer' else fetch_fund(cnpj))
        except PublicSourceError as exc:raise HTTPException(502,str(exc)) from exc
        row={'id':uid(),'tenant_id':user['tenant_id'],'company_id':company_id,'kind':kind,
             'created_by':user['id'],'created_at':now(),'input_json':canonical(payload),'evidence_sha256':digest(canonical(payload))}
        with engine.begin() as c:
            c.execute(db.financial_public_sources.insert().values(**row));event(c,user,'financial_public_source_retrieved',row['id'])
        return unpack(row)

    def create(kind, company_id, data, user):
        with engine.begin() as c:
            company=owned(c,db.companies,company_id,user)
            documents={}
            for ref in evidence_refs(data):
                if not ref.document_id:continue
                doc=owned(c,db.documents,ref.document_id,user)
                if doc['company_id']!=company_id or ref.page>doc['pages']:
                    raise HTTPException(422,'PDF e página devem pertencer à empresa e existir.')
                if hashlib.sha256(doc['content']).hexdigest()!=doc['sha256']:
                    raise HTTPException(409,'Falha de integridade do PDF.')
                documents[doc['id']]=document_metadata(doc)
            today=datetime.now(timezone.utc).date()
            public_source=None
            if data.public_source_id:
                source=owned(c,db.financial_public_sources,data.public_source_id,user)
                if source['company_id']!=company_id or source['kind']!=kind:
                    raise HTTPException(422,'Fonte pública de outra empresa ou módulo.')
                if digest(source['input_json'])!=source['evidence_sha256']:
                    raise HTTPException(409,'Falha de integridade da fonte pública.')
                public_source=unpack(source)
                if kind=='backing' and public_source['input']['requested_cnpj']!=data.fund_cnpj:
                    raise HTTPException(422,'Fonte pública pertence a outro fundo.')
            inputs={'public_source':public_source,'company':company,'request':data.model_dump(mode='json'),'documents':documents,'demo':demo,'assessed_on':str(today)}
            assessment=(assess_backing if kind=='backing' else assess_issuer)(data,company,today)
            row={'id':uid(),'tenant_id':user['tenant_id'],'company_id':company_id,'kind':kind,
                 'created_by':user['id'],'created_at':now(),'input_json':canonical(inputs),'assessment_json':canonical(assessment),
                 'evidence_sha256':digest(canonical({'input':inputs,'assessment':assessment}))}
            c.execute(db.financial_reports.insert().values(**row));event(c,user,kind+'_report_created',row['id'])
        return unpack(row)

    @app.get('/api/financial/backing-template.csv')
    def backing_template(user=Depends(current_user)):
        return Response(CSV_TEMPLATE,media_type='text/csv; charset=utf-8',headers={'Content-Disposition':'attachment; filename="recebiveis.csv"'})

    @app.post('/api/companies/{company_id}/financial/backing/import')
    def import_backing(company_id:str,data:dict,user=Depends(current_user)):
        with engine.connect() as c:owned(c,db.companies,company_id,user)
        content=data.get('csv')
        if not isinstance(content,str):raise HTTPException(422,'Informe CSV como texto.')
        try:return {'receivables':parse_backing_csv(content),'original_csv':content}
        except ValueError as exc:raise HTTPException(422,str(exc)) from exc

    @app.post('/api/companies/{company_id}/financial/backing',status_code=201)
    def backing(company_id:str,data:BackingInput,user=Depends(current_user)):return create('backing',company_id,data,user)

    @app.post('/api/companies/{company_id}/financial/issuer',status_code=201)
    def issuer(company_id:str,data:IssuerInput,user=Depends(current_user)):return create('issuer',company_id,data,user)

    @app.get('/api/companies/{company_id}/financial/{kind}')
    def history(company_id:str,kind:Literal['backing','issuer'],offset:int=Query(0,ge=0),limit:int=Query(10,ge=1,le=100),user=Depends(current_user)):
        t=db.financial_reports
        with engine.connect() as c:
            owned(c,db.companies,company_id,user)
            return [{'id':r['id'],'created_at':r['created_at'],'kind':r['kind']} for r in c.execute(select(t).where(
                t.c.company_id==company_id,t.c.tenant_id==user['tenant_id'],t.c.kind==kind)
                .order_by(t.c.created_at.desc(),t.c.id.desc()).offset(offset).limit(limit)).mappings()]

    @app.get('/api/financial/{report_id}')
    def detail(report_id:str,user=Depends(current_user)):
        with engine.connect() as c:
            report=checked(c,report_id,user);report['reviews']=[]
            for raw in c.execute(select(db.financial_reviews).where(db.financial_reviews.c.report_id==report_id,
                db.financial_reviews.c.tenant_id==user['tenant_id']).order_by(db.financial_reviews.c.created_at,db.financial_reviews.c.id)).mappings():
                row=dict(raw)
                if digest(canonical({k:v for k,v in row.items() if k!='evidence_sha256'}))!=row['evidence_sha256']:
                    raise HTTPException(409,'Falha de integridade da revisão financeira.')
                report['reviews'].append(unpack(row))
            report['finding_states'] = finding_states(c, report, user)
            report['follow_up'] = {status: sum(state['status'] == status for state in report['finding_states'])
                                   for status in ('pending', 'explained', 'investigate')}
            return report

    @app.post('/api/financial/{report_id}/reviews',status_code=201)
    def review(report_id:str,data:FinancialReview,user=Depends(current_user)):
        with engine.begin() as c:
            report=checked(c,report_id,user)
            row={'id':uid(),'tenant_id':user['tenant_id'],'report_id':report_id,'user_id':user['id'],
                 'created_at':now(),'input_json':canonical({'review':data.model_dump(mode='json'),'report_sha256':report['evidence_sha256']})}
            row['evidence_sha256']=digest(canonical(row))
            c.execute(db.financial_reviews.insert().values(**row));event(c,user,'financial_review_recorded',report_id)
        return unpack(row)

    @app.get('/api/financial/{report_id}/export')
    def export(report_id:str,user=Depends(current_user)):
        report=detail(report_id,user)
        return Response(json.dumps(report,ensure_ascii=False,indent=2),media_type='application/json',
            headers={'Content-Disposition':f'attachment; filename="{report["kind"]}-{report["id"]}.json"'})
