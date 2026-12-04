"""Rotas autenticadas: versões e relatórios KYC/KYB com evidências congeladas."""
import csv
import hashlib
import json
from datetime import date
from pathlib import Path
from fastapi import Depends, HTTPException, Query
from fastapi.responses import FileResponse, Response
from sqlalchemy import select, func
from src.platform import storage as db
from src.platform.documents import document_metadata
from src.platform.diligence import DiligenceProfile, PEPImport, DiligenceRequest, DiligenceReview, parse_pep, TEMPLATE, assess_diligence


def canonical(data):return json.dumps(data,ensure_ascii=False,sort_keys=True,separators=(',',':'))
def digest(text):return hashlib.sha256(text.encode()).hexdigest()
def unpack(row):
    result=dict(row);result['input']=json.loads(result.pop('input_json'))
    if 'assessment_json' in result:result['assessment']=json.loads(result.pop('assessment_json'))
    return result


def register_diligence_routes(app,engine,current_user,owned,event,uid,now,demo):
    @app.get('/diligence.js',include_in_schema=False)
    def script():return FileResponse(Path(__file__).with_name('diligence.js'),media_type='application/javascript')

    def documents_for(connection,profile,company_id,user):
        references=[profile.address.evidence,profile.operations_evidence,profile.ownership_evidence,*[p.evidence for p in profile.persons]]
        docs={}
        for ref in references:
            if not ref.document_id:continue
            row=owned(connection,db.documents,ref.document_id,user)
            if row['company_id']!=company_id or ref.page>row['pages']:raise HTTPException(422,'PDF e página devem pertencer à mesma empresa e existir.')
            if hashlib.sha256(row['content']).hexdigest()!=row['sha256']:raise HTTPException(409,'Falha de integridade do PDF.')
            docs[row['id']]=document_metadata(row)
        return docs

    @app.post('/api/companies/{company_id}/diligence/profiles',status_code=201)
    def profile_create(company_id:str,data:DiligenceProfile,user=Depends(current_user)):
        with engine.begin() as c:
            owned(c,db.companies,company_id,user)
            snapshot={'profile':data.model_dump(mode='json'),'documents':documents_for(c,data,company_id,user),'demo':demo}
            evidence=canonical(snapshot)
            row={'id':uid(),'tenant_id':user['tenant_id'],'company_id':company_id,'created_by':user['id'],'created_at':now(),'input_json':evidence,'evidence_sha256':digest(evidence)}
            c.execute(db.diligence_profiles.insert().values(**row));event(c,user,'diligence_profile_created',row['id'])
        return unpack(row)

    @app.get('/api/companies/{company_id}/diligence/profiles')
    def profiles(company_id:str,offset:int=Query(0,ge=0),limit:int=Query(10,ge=1,le=100),user=Depends(current_user)):
        with engine.connect() as c:
            owned(c,db.companies,company_id,user)
            rows=c.execute(select(db.diligence_profiles).where(db.diligence_profiles.c.company_id==company_id,db.diligence_profiles.c.tenant_id==user['tenant_id']).order_by(db.diligence_profiles.c.created_at.desc(),db.diligence_profiles.c.id.desc()).offset(offset).limit(limit)).mappings()
            return [unpack(r) for r in rows]

    @app.get('/api/pep/template')
    def template(user=Depends(current_user)):
        return Response(TEMPLATE,media_type='text/csv',headers={'Content-Disposition':'attachment; filename="modelo-pep.csv"'})

    @app.post('/api/pep/sources',status_code=201)
    def import_pep(data:PEPImport,user=Depends(current_user)):
        if demo!=(data.kind=='demo'):raise HTTPException(422,'Use base fictícia na demonstração e base fornecida pelo usuário no piloto normal.')
        try:rows=parse_pep(data.content)
        except (ValueError, csv.Error) as exc:
            # A API fornece erro legível sem expor dados pessoais da linha inválida.
            raise HTTPException(422,'CSV PEP inválido. Confira UTF-8, colunas, datas, CPF, limite de 5 MiB e 50 mil linhas.') from exc
        rows_json=canonical(rows)
        meta=data.model_dump(mode='json',exclude={'content'})|{'row_count':len(rows),'normalized_sha256':digest(rows_json),'format_version':'pep-csv-v1'}
        row={'id':uid(),'tenant_id':user['tenant_id'],'created_by':user['id'],'created_at':now(),'metadata_json':canonical(meta),'original_csv':data.content,'rows_json':rows_json,'sha256':digest(data.content)}
        with engine.begin() as c:c.execute(db.pep_sources.insert().values(**row));event(c,user,'pep_source_imported',row['id'])
        return source_meta(row)

    def source_meta(row):return {k:row[k] for k in ('id','created_by','created_at','sha256')}|json.loads(row['metadata_json'])

    @app.get('/api/pep/sources')
    def sources(offset:int=Query(0,ge=0),limit:int=Query(20,ge=1,le=100),user=Depends(current_user)):
        with engine.connect() as c:
            return [source_meta(r) for r in c.execute(select(db.pep_sources).where(db.pep_sources.c.tenant_id==user['tenant_id']).order_by(db.pep_sources.c.created_at.desc(),db.pep_sources.c.id.desc()).offset(offset).limit(limit)).mappings()]

    @app.post('/api/companies/{company_id}/diligence/reports',status_code=201)
    def run_diligence(company_id:str,data:DiligenceRequest,user=Depends(current_user)):
        with engine.begin() as c:
            company=owned(c,db.companies,company_id,user)
            version=owned(c,db.diligence_profiles,data.profile_id,user)
            if version['company_id']!=company_id:raise HTTPException(422,'Perfil pertence a outra empresa.')
            if digest(version['input_json'])!=version['evidence_sha256']:raise HTTPException(409,'Falha de integridade do perfil.')
            snapshot=json.loads(version['input_json']);profile=snapshot['profile']
            if snapshot['demo']!=demo:raise HTTPException(422,'Perfil incompatível com o ambiente atual.')
            documents_for(c,DiligenceProfile.model_validate(profile),company_id,user)
            source=None;rows=[]
            if data.pep_source_id:
                batch=owned(c,db.pep_sources,data.pep_source_id,user);source=source_meta(batch)
                if demo!=(source['kind']=='demo'):raise HTTPException(422,'Base PEP incompatível com o ambiente atual.')
                if digest(batch['original_csv'])!=batch['sha256'] or digest(batch['rows_json'])!=source['normalized_sha256']:raise HTTPException(409,'Falha de integridade da base PEP.')
                rows=json.loads(batch['rows_json'])
            # Ranking por empresa evita comparar com versões históricas já substituídas.
            ranked=select(db.diligence_profiles.c.id,func.row_number().over(partition_by=db.diligence_profiles.c.company_id,order_by=[db.diligence_profiles.c.created_at.desc(),db.diligence_profiles.c.id.desc()]).label('rank')).where(db.diligence_profiles.c.tenant_id==user['tenant_id']).subquery()
            latest=c.execute(select(db.diligence_profiles,db.companies.c.name.label('company_name'),db.companies.c.cnpj).join(ranked,db.diligence_profiles.c.id==ranked.c.id).join(db.companies,db.companies.c.id==db.diligence_profiles.c.company_id).where(ranked.c.rank==1,db.companies.c.tenant_id==user['tenant_id']).limit(5001)).mappings().all()
            if len(latest)>5000:raise HTTPException(422,'Carteira excede o limite de 5 mil perfis por análise desta versão.')
            others=[]
            for row in latest:
                if row['company_id']==company_id:continue
                if digest(row['input_json'])!=row['evidence_sha256']:raise HTTPException(409,'Falha de integridade de perfil da carteira.')
                p=json.loads(row['input_json'])
                if p['demo']!=demo:continue
                others.append({'company_id':row['company_id'],'company_name':row['company_name'],'cnpj':row['cnpj'],'profile_id':row['id'],'created_at':row['created_at'],'profile_sha256':row['evidence_sha256'],'address':p['profile']['address']})
            registry=c.execute(select(db.reports).where(db.reports.c.company_id==company_id,db.reports.c.tenant_id==user['tenant_id']).order_by(db.reports.c.created_at.desc(),db.reports.c.id.desc()).limit(1)).mappings().first()
            registry_snapshot=None
            if registry:
                if digest(registry['evidence_json'])!=registry['evidence_sha256']:raise HTTPException(409,'Falha de integridade da consulta cadastral.')
                registry_snapshot={k:registry[k] for k in ('id','created_at','source','source_url','evidence_sha256')}|{'evidence':json.loads(registry['evidence_json'])}
            assessment=assess_diligence(profile,others,source,rows,date.today(),data.source_max_age_days,registry_snapshot)
            # Congela só as coincidências, sem copiar todas as pessoas e endereços da carteira.
            evidence=canonical({'company':company,'profile_version':unpack(version),'pep_source':source,'registry':registry_snapshot,'compared_profiles':len(others),'address_matches':assessment['address_matches'],'source_max_age_days':data.source_max_age_days,'demo':demo,'assessed_on':date.today().isoformat()})
            report={'id':uid(),'tenant_id':user['tenant_id'],'company_id':company_id,'created_by':user['id'],'created_at':now(),'input_json':evidence,'evidence_sha256':digest(evidence),'assessment_json':canonical(assessment)}
            c.execute(db.diligence_reports.insert().values(**report));event(c,user,'diligence_report_created',report['id'])
        return unpack(report)

    @app.get('/api/companies/{company_id}/diligence/reports')
    def reports(company_id:str,offset:int=Query(0,ge=0),limit:int=Query(10,ge=1,le=100),user=Depends(current_user)):
        with engine.connect() as c:
            owned(c,db.companies,company_id,user)
            rows=c.execute(select(db.diligence_reports).where(db.diligence_reports.c.company_id==company_id,db.diligence_reports.c.tenant_id==user['tenant_id']).order_by(db.diligence_reports.c.created_at.desc(),db.diligence_reports.c.id.desc()).offset(offset).limit(limit)).mappings()
            return [{'id':r['id'],'created_at':r['created_at'],'status':json.loads(r['assessment_json'])['status']} for r in rows]

    @app.get('/api/diligence/reports/{report_id}')
    def report_detail(report_id:str,user=Depends(current_user)):
        with engine.connect() as c:
            report=unpack(owned(c,db.diligence_reports,report_id,user))
            report['reviews']=[unpack(r) for r in c.execute(select(db.diligence_reviews).where(db.diligence_reviews.c.report_id==report_id,db.diligence_reviews.c.tenant_id==user['tenant_id']).order_by(db.diligence_reviews.c.created_at,db.diligence_reviews.c.id)).mappings()]
            return report

    @app.post('/api/diligence/reports/{report_id}/reviews',status_code=201)
    def review(report_id:str,data:DiligenceReview,user=Depends(current_user)):
        with engine.begin() as c:
            report=owned(c,db.diligence_reports,report_id,user)
            if data.person_index is not None:
                people=json.loads(report['assessment_json'])['kyc']
                if data.person_index>=len(people) or data.candidate_index>=len(people[data.person_index]['pep']['candidates']):raise HTTPException(422,'Correspondência PEP não pertence a este relatório.')
            row={'id':uid(),'tenant_id':user['tenant_id'],'report_id':report_id,'user_id':user['id'],'created_at':now(),'input_json':canonical(data.model_dump(mode='json'))}
            c.execute(db.diligence_reviews.insert().values(**row));event(c,user,'diligence_review_recorded',report_id)
        return unpack(row)
