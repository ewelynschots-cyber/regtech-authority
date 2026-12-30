"""Relatórios antifraude versionados, isolados por organização, com snapshots."""
import hashlib
import csv
from src.platform import integrated
import json
from datetime import date
from pathlib import Path
from typing import Literal
from fastapi import Depends, HTTPException, Query
from fastapi.responses import FileResponse, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from src.platform import storage as db
from src.platform.relationships import relationship_check
from src.platform.antifraud import AntifraudInput, AntifraudReview, FindingReview, CHECKS, assess
from src.platform.diligence_routes import canonical, digest, unpack
from src.platform.documents import document_metadata

SOURCES = {'diligence': (db.diligence_reports, db.diligence_reviews),
           'dre': (db.dre_reports, db.dre_reviews), 'capital': (db.capital_reports, db.capital_reviews)}


def investigation_plan(c, report, states, tenant):
    """Visão atual da organização. Nunca altera o snapshot assinado pelo hash original."""
    data = report['input']
    cnpj = data['company']['cnpj']
    findings = report['assessment']['findings']
    active = {f['code']: i for i, f in enumerate(findings) if states[i]['status'] != 'explained'}
    steps = []

    def add(title, action, *codes):
        indexes = [active[k] for k in codes if k in active]
        if indexes:
            steps.append(dict(title=title, action=action, finding_indexes=indexes))

    beneficiary = None
    if 'beneficiary_differs' in active:
        target = data['request']['contract']['beneficiary_cnpj']
        company = c.execute(select(db.companies.c.id, db.companies.c.name).where(
            db.companies.c.tenant_id == tenant, db.companies.c.cnpj == target)).first()
        beneficiary = dict(cnpj=target, company_id=company.id if company else None,
                           name=company.name if company else None)
        beneficiary['relationships'] = relationship_check(c, tenant, report['company_id'], cnpj, beneficiary)
        add('Confirmar o destinatário antes do pagamento',
            'Conferir titularidade, poderes e eventual cessão. Confirmar a instrução por canal independente.',
            'beneficiary_differs', 'payment_pending', 'payment_inconsistent',
            'representative_pending', 'advance_without_checks')
    add('Conciliar os valores da operação',
        'Comparar contrato, nota, aditivos, quantidades, frete e cotação do mesmo período.',
        'invoice_contract', 'invoice_high', 'invoice_low', 'invoice_missing')
    add('Verificar a capacidade de entrega',
        'Validar estrutura, entregas e garantias antes do adiantamento.',
        'operations_pending', 'operations_inconsistent', 'operational_substance', 'advance_without_checks')
    add('Completar a diligência cadastral e financeira',
        'Identificar o beneficiário final e vincular as análises faltantes em nova triagem.',
        'ownership_pending', 'ownership_inconsistent', 'diligence_missing', 'dre_missing', 'capital_missing')
    covered = {i for step in steps for i in step['finding_indexes']}
    for i, finding in enumerate(findings):
        if i not in covered and states[i]['status'] != 'explained':
            steps.append(dict(title=finding['title'], action=finding['action'], finding_indexes=[i]))

    # Filtrar pelo documento preservado na data do alerta, sem presumir vínculo com o contrato.
    t = db.aml_alerts
    rows = c.execute(select(t).where(t.c.tenant_id == tenant, t.c.status.in_(['open', 'in_case']),
        t.c.evidence_json.contains('"document":"' + cnpj + '"'))
        .order_by(t.c.created_at.desc(), t.c.id).limit(101)).mappings().all()
    alerts, rejected = [], 0
    for row in rows[:100]:
        if digest(row['evidence_json']) != row['evidence_sha256']:
            rejected += 1
            continue
        evidence = json.loads(row['evidence_json'])
        if evidence['client']['document'] == cnpj:
            alerts.append(dict(id=row['id'], case_id=row['case_id'], status=row['status'],
                               label=evidence['rule_label'], created_at=row['created_at'],
                               sha256=row['evidence_sha256']))
    return dict(steps=steps, beneficiary=beneficiary, alerts=alerts,
                truncated=len(rows)>100, integrity_exclusions=rejected)


def register_antifraud_routes(app, engine, current_user, owned, event, uid, now, demo):
    @app.get('/antifraud.js', include_in_schema=False)
    def script():
        return FileResponse(Path(__file__).with_name('antifraud.js'), media_type='application/javascript')

    def checked_report(c, report_id, user):
        row = owned(c, db.antifraud_reports, report_id, user)
        r = unpack(row)
        if digest(canonical({'input': r['input'], 'assessment': r['assessment']})) != r['evidence_sha256']:
            raise HTTPException(409, 'Falha de integridade do relatório antifraude.')
        return r

    def finding_states(c, report, user):
        states = [{'finding_index': i, 'status': 'pending', 'revision': 0, 'history': []}
                  for i in range(len(report['assessment']['findings']))]
        table = db.antifraud_finding_events
        rows = c.execute(select(table).where(table.c.report_id == report['id'],
                         table.c.tenant_id == user['tenant_id']).order_by(table.c.finding_index, table.c.revision)).mappings()
        for raw in rows:
            row = dict(raw)
            expected_hash = digest(canonical({k:v for k,v in row.items() if k != 'evidence_sha256'}))
            if expected_hash != row['evidence_sha256'] or not 0 <= row['finding_index'] < len(states):
                raise HTTPException(409, 'Falha de integridade do histórico do sinal.')
            state = states[row['finding_index']]
            entry = unpack(row)
            if row['revision'] != state['revision']+1 or entry['input']['report_sha256'] != report['evidence_sha256']:
                raise HTTPException(409, 'Sequência ou vínculo do histórico do sinal inválido.')
            state.update(status=entry['input']['review']['status'], revision=row['revision'])
            state['history'].append(entry)
        return states

    def append_event(c, report, state, user, payload, document=None, review_id=None):
        report_id, finding_index = report['id'], state['finding_index']
        snapshot = {'review': payload, 'document': document,
                    'report_sha256': report['evidence_sha256'],
                    'finding': report['assessment']['findings'][finding_index]}
        if review_id:
            snapshot['general_review_id'] = review_id
        row = {'id': uid(), 'tenant_id': user['tenant_id'], 'report_id': report_id,
               'finding_index': finding_index, 'revision': state['revision']+1,
               'user_id': user['id'], 'created_at': now(), 'input_json': canonical(snapshot)}
        row['evidence_sha256'] = digest(canonical(row))
        c.execute(db.antifraud_finding_events.insert().values(**row))
        event(c, user, 'antifraud_finding_review_recorded', row['id'])
        return row

    @app.post('/api/antifraud/{report_id}/findings/{finding_index}/reviews', status_code=201)
    def review_finding(report_id: str, finding_index: int, data: FindingReview, user=Depends(current_user)):
        try:
            with engine.begin() as c:
                report = checked_report(c, report_id, user)
                if not 0 <= finding_index < len(report['assessment']['findings']):
                    raise HTTPException(422, 'Sinal não pertence a este relatório.')
                state = finding_states(c, report, user)[finding_index]
                if state['revision'] != data.expected_revision:
                    raise HTTPException(409, 'Este sinal recebeu outra revisão. Reabra o relatório antes de registrar a sua.')
                document = None
                ref = data.evidence
                if ref.document_id:
                    original = owned(c, db.documents, ref.document_id, user)
                    if original['company_id'] != report['company_id'] or ref.page > original['pages']:
                        raise HTTPException(422, 'PDF e página devem pertencer à empresa e existir.')
                    if hashlib.sha256(original['content']).hexdigest() != original['sha256']:
                        raise HTTPException(409, 'Falha de integridade do PDF.')
                    document = document_metadata(original)
                row = append_event(c, report, state, user, data.model_dump(mode='json'), document)
            return unpack(row)
        except IntegrityError as exc:
            # A restrição única também protege duas gravações concorrentes da mesma revisão.
            raise HTTPException(409, 'Este sinal recebeu outra revisão. Reabra o relatório antes de registrar a sua.') from exc

    @app.get('/api/companies/{company_id}/antifraud/sources/{kind}')
    def source_list(company_id: str, kind: Literal['diligence','dre','capital'],
                    offset: int = Query(0, ge=0), limit: int = Query(20, ge=1, le=100), user=Depends(current_user)):
        table = SOURCES[kind][0]
        with engine.connect() as c:
            owned(c, db.companies, company_id, user)
            rows = c.execute(select(table).where(table.c.company_id==company_id, table.c.tenant_id==user['tenant_id'])
                             .order_by(table.c.created_at.desc(), table.c.id.desc()).offset(offset).limit(limit)).mappings()
            result = []
            for row in rows:
                inputs, assessment = json.loads(row['input_json']), json.loads(row['assessment_json'])
                label = inputs.get('reference') or inputs.get('title') or assessment.get('status', 'Diligência')
                if kind=='dre':
                    period = max(assessment['periods'], key=lambda p:p['end'])
                    label += ' · '+assessment.get('scope', 'Gerencial')+' · '+period['start']+' a '+period['end']
                result.append({'id':row['id'], 'created_at':row['created_at'], 'label':label})
            return result

    @app.post('/api/companies/{company_id}/antifraud', status_code=201)
    def create(company_id: str, data: AntifraudInput, user=Depends(current_user)):
        with engine.connect() as conn:
            company = owned(conn,db.companies,company_id,user)
        external = []
        if data.external_check:
            if demo:
                raise HTTPException(403,'Consultas externas desativadas na demonstração.')
            targets = [company['cnpj']]
            if data.contract.beneficiary_cnpj and data.contract.beneficiary_cnpj not in targets:
                targets.append(data.contract.beneficiary_cnpj)
            external = [integrated.registry(t) for t in targets]
        try:
            result = integrated.reconcile(data, company, external)
        except (ValueError, csv.Error) as exc:
            raise HTTPException(422, str(exc)[:200]) from exc
        with engine.begin() as c:
            company = owned(c, db.companies, company_id, user)
            documents, sources = {}, {}
            for key in CHECKS:
                ref = getattr(data, key).evidence
                if not ref.document_id:
                    continue
                row = owned(c, db.documents, ref.document_id, user)
                if row['company_id'] != company_id or ref.page > row['pages']:
                    raise HTTPException(422, 'PDF e página devem pertencer à empresa e existir.')
                if hashlib.sha256(row['content']).hexdigest() != row['sha256']:
                    raise HTTPException(409, 'Falha de integridade do PDF.')
                documents[row['id']] = document_metadata(row)
            for key, (table, reviews) in SOURCES.items():
                report_id = getattr(data, key+'_id')
                if not report_id:
                    continue
                row = owned(c, table, report_id, user)
                if row['company_id'] != company_id:
                    raise HTTPException(422, 'Relatório vinculado pertence a outra empresa.')
                if digest(row['input_json']) != row['evidence_sha256']:
                    raise HTTPException(409, 'Falha de integridade da evidência vinculada.')
                snapshot = unpack(row)
                if key=='diligence' and snapshot['input']['demo'] != demo:
                    raise HTTPException(422, 'Diligência incompatível com este ambiente.')
                snapshot['reviews'] = [unpack(r) if 'input_json' in r else dict(r) for r in c.execute(
                    select(reviews).where(reviews.c.report_id==report_id, reviews.c.tenant_id==user['tenant_id'])
                    .order_by(reviews.c.created_at, reviews.c.id)).mappings()]
                sources[key] = snapshot
            if data.extraction_id:
                extraction = owned(c,db.document_extractions,data.extraction_id,user)
                doc = owned(c,db.documents,extraction['document_id'],user)
                if doc['company_id'] != company_id or hashlib.sha256(doc['content']).hexdigest()!=extraction['document_sha256']:
                    raise HTTPException(409,'Documento incompatível com a triagem.')
                documents[doc['id']] = document_metadata(doc)
                result['pdf'] = dict(id=data.extraction_id,document=doc['id'],sha256=doc['sha256'],
                    candidates=json.loads(extraction['result_json']).get('operation',{}),page=json.loads(extraction['result_json'])['page'])
            inputs = {'company':company, 'request':data.model_dump(mode='json',exclude={'ledger_csv','nfe_xml'}), 'documents':documents,
                      'sources':sources, 'assessed_on':date.today().isoformat(), 'demo':demo}
            assessment = assess(data, company, sources, date.today(), result)
            row = {'id':uid(), 'tenant_id':user['tenant_id'], 'company_id':company_id,
                   'created_by':user['id'], 'created_at':now(), 'input_json':canonical(inputs),
                   'assessment_json':canonical(assessment),
                   'evidence_sha256':digest(canonical({'input':inputs,'assessment':assessment}))}
            c.execute(db.antifraud_reports.insert().values(**row))
            event(c,user,'antifraud_report_created',row['id'])
        return unpack(row)

    @app.get('/api/companies/{company_id}/antifraud')
    def history(company_id: str, offset: int=Query(0,ge=0), limit: int=Query(10,ge=1,le=100), user=Depends(current_user)):
        with engine.connect() as c:
            owned(c,db.companies,company_id,user)
            rows = c.execute(select(db.antifraud_reports).where(db.antifraud_reports.c.company_id==company_id,
                db.antifraud_reports.c.tenant_id==user['tenant_id']).order_by(db.antifraud_reports.c.created_at.desc(),
                db.antifraud_reports.c.id.desc()).offset(offset).limit(limit)).mappings()
            return [{'id':r['id'],'created_at':r['created_at'],'status':json.loads(r['assessment_json'])['status']} for r in rows]

    @app.get('/api/antifraud/{report_id}')
    def detail(report_id: str, user=Depends(current_user)):
        with engine.connect() as c:
            report = checked_report(c,report_id,user)
            report['reviews'] = [unpack(r) for r in c.execute(select(db.antifraud_reviews).where(
                db.antifraud_reviews.c.report_id==report_id, db.antifraud_reviews.c.tenant_id==user['tenant_id'])
                .order_by(db.antifraud_reviews.c.created_at,db.antifraud_reviews.c.id)).mappings()]
            report['finding_states'] = finding_states(c, report, user)
            report['follow_up'] = {status: sum(state['status'] == status for state in report['finding_states'])
                                   for status in ('pending', 'explained', 'investigate')}
            report['investigation_plan'] = investigation_plan(c, report, report['finding_states'], user['tenant_id'])
            report['executive_opinion'] = integrated.opinion(report)
            return report

    @app.get('/api/antifraud/{report_id}/export')
    def export(report_id: str, user=Depends(current_user)):
        report = detail(report_id,user)
        return Response(json.dumps(report,ensure_ascii=False,indent=2),media_type='application/json',
                        headers={'Content-Disposition':f'attachment; filename="antifraude-{report["id"]}.json"'})

    @app.post('/api/antifraud/{report_id}/reviews', status_code=201)
    def review(report_id: str, data: AntifraudReview, user=Depends(current_user)):
        try:
            with engine.begin() as c:
                report = checked_report(c, report_id, user)
                states = finding_states(c, report, user)
                review_id = uid()
                row = {'id':review_id,'tenant_id':user['tenant_id'],'report_id':report_id,'user_id':user['id'],
                       'created_at':now(),'input_json':canonical(data.model_dump(mode='json'))}
                c.execute(db.antifraud_reviews.insert().values(**row))
                if data.decision == 'investigate':
                    for state in states:
                        if state['status'] != 'pending':
                            continue
                        payload = dict(status='investigate', rationale=data.rationale,
                                       expected_revision=state['revision'],
                                       evidence=dict(reference=data.evidence_reference, document_id=None, page=None))
                        append_event(c, report, state, user, payload, review_id=review_id)
                event(c,user,'antifraud_review_recorded',report_id)
            return unpack(row)
        except IntegrityError as exc:
            raise HTTPException(409, 'Revisão simultânea. Reabra o relatório antes de repetir.') from exc
