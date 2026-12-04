"""API de direitos creditórios e consultas processuais públicas, por empresa."""
import csv
import io
import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal
from fastapi import Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from src.platform import storage as db
from src.platform.credit_rights import InputError, analyze_credits, flag
from src.platform.datajud import identify_process
from src.platform.processes import canonical, default_source, digest, store_lookup, verified

MAX_BODY = 2_000_000
ALERT_STATUSES = ('open', 'in_review', 'resolved', 'dismissed')


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid')


class ProcessRequest(Strict):
    process_number: str = Field(min_length=1, max_length=50)


class MonitorRequest(ProcessRequest):
    enabled: bool = True


class CreditImport(Strict):
    filename: str = Field(min_length=1, max_length=255)
    content: str = Field(min_length=1, max_length=MAX_BODY)


class AlertReview(Strict):
    alert_id: str = Field(min_length=1, max_length=20)
    status: Literal[ALERT_STATUSES]
    reason: str = Field(min_length=10, max_length=4000)
    evidence_ref: str = Field(min_length=3, max_length=1000)
    expected_revision: int = Field(ge=0, strict=True)

    @field_validator('reason', 'evidence_ref')
    @classmethod
    def not_blank(cls, value):
        if not value.strip():
            raise ValueError('Informe texto não vazio.')
        return value.strip()


def process_number(value):
    try:
        return identify_process(value)['number']
    except InputError as exc:
        raise HTTPException(422, str(exc)) from exc


def safe_cell(value):
    value = str(value if value is not None else '')
    return "'" + value if value.lstrip().startswith(('=', '+', '-', '@')) else value


def register_credit_routes(app, engine, current_user, owned, event, uid, now, demo, process_source=None):
    source = process_source or default_source

    @app.get('/credits.js', include_in_schema=False)
    def script():
        return FileResponse(Path(__file__).with_name('credits.js'), media_type='application/javascript')

    @app.get('/credits-example.json', include_in_schema=False)
    def example():
        return FileResponse(Path(__file__).with_name('credits-example.json'), media_type='application/json')

    # ---- Consultas processuais públicas -------------------------------------------------

    def checked_lookup(connection, lookup_id, user):
        row = owned(connection, db.process_lookups, lookup_id, user)
        entry = verified(row)
        if entry is None:
            raise HTTPException(409, 'Falha de integridade da consulta processual.')
        return entry

    @app.get('/api/processes/status')
    def process_status(user=Depends(current_user)):
        return {'datajud': {'configured': bool(os.getenv('DATAJUD_API_KEY')) and not demo, 'demo': demo,
                            'scope': 'Metadados públicos de TJs estaduais, TRFs e TRTs',
                            'documentation': 'https://datajud-wiki.cnj.jus.br/api-publica/'}}

    @app.post('/api/companies/{company_id}/processes/lookups', status_code=201)
    def lookup(company_id: str, data: ProcessRequest, user=Depends(current_user)):
        if demo:
            raise HTTPException(403, 'Demonstração fictícia: consultas processuais desativadas.')
        number = process_number(data.process_number)
        table = db.process_lookups
        with engine.connect() as connection:
            owned(connection, db.companies, company_id, user)
            latest = connection.execute(select(table).where(
                table.c.tenant_id == user['tenant_id'], table.c.company_id == company_id,
                table.c.process_number == number, table.c.origin == 'manual',
            ).order_by(table.c.created_at.desc(), table.c.id.desc()).limit(1)).mappings().first()
            if latest:
                entry = verified(latest)
                if entry:
                    age = datetime.now(timezone.utc) - datetime.fromisoformat(entry['lookup']['checked_at'])
                    ttl = timedelta(minutes=15) if entry['status'] in ('found', 'not_found') else timedelta(seconds=60)
                    if age < ttl:
                        return entry | {'cache_used': True}
        payload = source(number)
        with engine.begin() as connection:
            owned(connection, db.companies, company_id, user)
            entry = store_lookup(connection, tenant_id=user['tenant_id'], company_id=company_id, number=number,
                                 origin='manual', created_by=user['id'], payload=payload)
        return entry | {'cache_used': False}

    @app.get('/api/companies/{company_id}/processes/lookups')
    def lookup_history(company_id: str, process: str | None = None, offset: int = Query(0, ge=0),
                       limit: int = Query(20, ge=1, le=100), user=Depends(current_user)):
        table = db.process_lookups
        query = select(table).where(table.c.tenant_id == user['tenant_id'], table.c.company_id == company_id)
        if process:
            query = query.where(table.c.process_number == process_number(process))
        with engine.connect() as connection:
            owned(connection, db.companies, company_id, user)
            rows = connection.execute(query.order_by(table.c.created_at.desc(), table.c.id.desc())
                                      .offset(offset).limit(limit)).mappings()
            result = []
            for row in rows:
                entry = verified(row)
                if entry is None:
                    result.append({'id': row['id'], 'process_number': row['process_number'],
                                   'created_at': row['created_at'], 'integrity': False})
                    continue
                result.append({'id': entry['id'], 'process_number': entry['process_number'],
                               'origin': entry['origin'], 'created_at': entry['created_at'],
                               'status': entry['status'], 'error_code': entry['lookup'].get('error_code'),
                               'comparison': entry['comparison']['result'], 'integrity': True})
            return result

    @app.get('/api/processes/lookups/{lookup_id}')
    def lookup_detail(lookup_id: str, user=Depends(current_user)):
        with engine.connect() as connection:
            return checked_lookup(connection, lookup_id, user)

    @app.post('/api/companies/{company_id}/processes/monitors', status_code=201)
    def set_monitor(company_id: str, data: MonitorRequest, user=Depends(current_user)):
        if demo:
            raise HTTPException(403, 'Demonstração fictícia: reconsultas processuais desativadas.')
        number = process_number(data.process_number)
        table = db.process_monitors
        try:
            with engine.begin() as connection:
                owned(connection, db.companies, company_id, user)
                row = connection.execute(select(table).where(
                    table.c.tenant_id == user['tenant_id'], table.c.company_id == company_id,
                    table.c.process_number == number)).mappings().first()
                if row is None:
                    row = {'id': uid(), 'tenant_id': user['tenant_id'], 'company_id': company_id,
                           'process_number': number, 'enabled': int(data.enabled), 'next_check': now(),
                           'last_lookup_id': None, 'created_by': user['id'], 'created_at': now()}
                    connection.execute(table.insert().values(**row))
                else:
                    values = {'enabled': int(data.enabled)}
                    if data.enabled and not row['enabled']:
                        values['next_check'] = now()
                    connection.execute(update(table).where(table.c.id == row['id']).values(**values))
                    row = dict(row) | values
                event(connection, user, 'process_monitor_' + ('enabled' if data.enabled else 'disabled'), row['id'])
        except IntegrityError as exc:
            raise HTTPException(409, 'Monitoramento alterado em outra sessão. Recarregue a lista.') from exc
        return {key: row[key] for key in ('id', 'process_number', 'next_check', 'last_lookup_id')} | {
            'enabled': bool(row['enabled'])}

    @app.get('/api/companies/{company_id}/processes/monitors')
    def monitors(company_id: str, user=Depends(current_user)):
        table = db.process_monitors
        with engine.connect() as connection:
            owned(connection, db.companies, company_id, user)
            result = []
            for row in connection.execute(select(table).where(
                    table.c.tenant_id == user['tenant_id'], table.c.company_id == company_id
            ).order_by(table.c.process_number).limit(100)).mappings():
                item = {key: row[key] for key in ('id', 'process_number', 'next_check', 'last_lookup_id')}
                item['enabled'] = bool(row['enabled'])
                item['last'] = None
                if row['last_lookup_id']:
                    last = connection.execute(select(db.process_lookups).where(
                        db.process_lookups.c.id == row['last_lookup_id'],
                        db.process_lookups.c.tenant_id == user['tenant_id'])).mappings().first()
                    entry = verified(last) if last else None
                    item['last'] = ({'id': entry['id'], 'checked_at': entry['lookup']['checked_at'],
                                     'status': entry['status'], 'error_code': entry['lookup'].get('error_code'),
                                     'comparison': entry['comparison']} if entry else {'integrity': False})
                result.append(item)
            return result

    # ---- Análises de direitos creditórios ------------------------------------------------

    def save_analysis(company_id, payload, artifact, user):
        try:
            result = analyze_credits(payload)
        except InputError as exc:
            raise HTTPException(422, str(exc)) from exc
        with engine.begin() as connection:
            company = owned(connection, db.companies, company_id, user)
            linked = None
            if result['linked_fidc_analysis_id']:
                report = owned(connection, db.financial_reports, result['linked_fidc_analysis_id'], user)
                if report['kind'] != 'backing' or report['company_id'] != company_id:
                    raise HTTPException(422, 'A análise vinculada deve ser de lastro/FIDC desta empresa.')
                linked = {'id': report['id'], 'evidence_sha256': report['evidence_sha256']}
            result['process_queries'] = []
            for lookup_id in result['process_lookup_ids']:
                entry = checked_lookup(connection, lookup_id, user)
                if entry['company_id'] != company_id:
                    raise HTTPException(422, 'Consulta processual de outra empresa.')
                lookup = entry['lookup']
                matching = []
                for credit in result['credits']:
                    try:
                        number = identify_process(credit.get('process_number'))['number']
                    except InputError:
                        continue
                    if number == lookup['process']['number']:
                        matching.append(credit)
                if not matching:
                    raise HTTPException(422, 'Consulta vinculada não corresponde aos processos da carteira.')
                result['process_queries'].append({'id': entry['id'], 'payload': lookup,
                                                  'evidence_sha256': entry['evidence_sha256']})
                if lookup.get('source_url'):
                    result['sources'].append(lookup['source_url'])
                for credit in matching:
                    evidence = {'lookup_id': entry['id'], 'process_number': lookup['process']['number'],
                                'checked_at': lookup['checked_at']}
                    if lookup['status'] != 'found' or not lookup['complete']:
                        flag(result['alerts'], 'PUBLIC_PROCESS_CHECK_PENDING',
                             'Consulta pública indisponível, incompleta ou sem correspondência; conferir a fonte',
                             row=credit['row'], evidence={**evidence, 'status': lookup['status'],
                                                          'error_code': lookup.get('error_code')})
                    court = (credit.get('court') or '').upper().strip()
                    if re.fullmatch(r'(TJ[A-Z]{2,3}|TRF[1-6]|TRT[0-9]{1,2})', court) and court != lookup['process']['court']:
                        flag(result['alerts'], 'PROCESS_COURT_MISMATCH', 'Tribunal declarado diverge da numeração CNJ',
                             row=credit['row'], evidence={**evidence, 'declared_court': court,
                                                          'inferred_court': lookup['process']['court']})
            result['sources'] = sorted(set(result['sources']))
            result['summary']['alert_count'] = len(result['alerts'])
            inputs = {'request': payload, 'import': artifact, 'linked_backing_report': linked,
                      'company': {key: company[key] for key in ('id', 'cnpj', 'name')}, 'demo': demo}
            try:
                content = canonical({'input': inputs, 'assessment': result})
            except (TypeError, ValueError) as exc:
                raise HTTPException(422, 'A entrada deve conter somente valores JSON finitos.') from exc
            row = {'id': uid(), 'tenant_id': user['tenant_id'], 'company_id': company_id,
                   'created_by': user['id'], 'created_at': now(), 'name': result['name'],
                   'input_json': canonical(inputs), 'assessment_json': canonical(result),
                   'evidence_sha256': digest(content)}
            connection.execute(db.credit_reports.insert().values(**row))
            event(connection, user, 'credit_report_created', row['id'])
        with engine.connect() as connection:
            return detail_for(connection, row['id'], user)

    @app.post('/api/companies/{company_id}/credits', status_code=201)
    async def create_credit(company_id: str, request: Request, user=Depends(current_user)):
        raw = await request.body()
        if len(raw) > MAX_BODY:
            raise HTTPException(413, 'Análise excede 2 MB.')
        try:
            payload = json.loads(raw.decode('utf-8'))
        except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
            raise HTTPException(422, 'Envie JSON válido em UTF-8.') from exc
        return save_analysis(company_id, payload, None, user)

    @app.post('/api/companies/{company_id}/credits/import', status_code=201)
    def import_credit(company_id: str, data: CreditImport, user=Depends(current_user)):
        raw = data.content.encode('utf-8')
        if len(raw) > MAX_BODY:
            raise HTTPException(413, 'Arquivo excede 2 MB.')
        try:
            payload = json.loads(data.content.lstrip('﻿'))
        except (json.JSONDecodeError, RecursionError) as exc:
            raise HTTPException(422, 'Arquivo JSON inválido; utilize UTF-8.') from exc
        artifact = {'filename': data.filename, 'file_sha256': digest(data.content)}
        return save_analysis(company_id, payload, artifact, user)

    @app.get('/api/companies/{company_id}/credits')
    def credit_history(company_id: str, offset: int = Query(0, ge=0), limit: int = Query(10, ge=1, le=100),
                       user=Depends(current_user)):
        table = db.credit_reports
        with engine.connect() as connection:
            owned(connection, db.companies, company_id, user)
            # Nome e resumo vêm do conteúdo coberto pelo hash, não da coluna auxiliar.
            return [{'id': r['id'], 'created_at': r['created_at'], 'name': json.loads(r['assessment_json'])['name'],
                     'summary': json.loads(r['assessment_json'])['summary']}
                    for r in connection.execute(select(table).where(
                        table.c.tenant_id == user['tenant_id'], table.c.company_id == company_id
                    ).order_by(table.c.created_at.desc(), table.c.id.desc()).offset(offset).limit(limit)).mappings()]

    def detail_for(connection, report_id, user):
        row = owned(connection, db.credit_reports, report_id, user)
        inputs, result = json.loads(row['input_json']), json.loads(row['assessment_json'])
        if digest(canonical({'input': inputs, 'assessment': result})) != row['evidence_sha256']:
            raise HTTPException(409, 'Falha de integridade da análise de créditos.')
        alerts = {alert['id']: alert for alert in result['alerts']}
        table = db.credit_alert_events
        reviews, previous = [], row['evidence_sha256']
        for position, raw in enumerate(connection.execute(select(table).where(
                table.c.report_id == report_id, table.c.tenant_id == user['tenant_id']
        ).order_by(table.c.revision)).mappings(), 1):
            entry = json.loads(raw['input_json'])
            if (digest(raw['input_json']) != raw['evidence_sha256'] or raw['revision'] != position
                    or entry['previous_sha256'] != previous or entry['alert_id'] not in alerts
                    or entry['previous_status'] != alerts[entry['alert_id']]['status']):
                raise HTTPException(409, 'Sequência ou integridade das revisões de alertas inválida.')
            alerts[entry['alert_id']]['status'] = entry['status']
            previous = raw['evidence_sha256']
            reviews.append({'id': raw['id'], 'revision': raw['revision'], 'created_at': raw['created_at'],
                            'user_id': raw['user_id'], 'event': entry, 'evidence_sha256': raw['evidence_sha256']})
        checklist = [{'alert_id': a['id'], 'status': a['status'], 'task': a['message'], 'code': a['code'],
                      'row': a.get('row'), 'evidence': a.get('evidence', {})}
                     for a in result['alerts'] if a['status'] in ('open', 'in_review')]
        return {'id': row['id'], 'company_id': row['company_id'], 'created_at': row['created_at'],
                'created_by': row['created_by'], 'name': result['name'], 'input': inputs, 'assessment': result,
                'evidence_sha256': row['evidence_sha256'], 'revision': len(reviews),
                'last_event_sha256': previous, 'diligence_checklist': checklist, 'reviews': reviews}

    @app.get('/api/credits/{report_id}')
    def credit_detail(report_id: str, user=Depends(current_user)):
        with engine.connect() as connection:
            return detail_for(connection, report_id, user)

    @app.post('/api/credits/{report_id}/reviews', status_code=201)
    def review_alert(report_id: str, data: AlertReview, user=Depends(current_user)):
        try:
            with engine.begin() as connection:
                current = detail_for(connection, report_id, user)
                if data.expected_revision != current['revision']:
                    raise HTTPException(409, 'Análise revisada em outra sessão. Recarregue antes de continuar.')
                alert = next((a for a in current['assessment']['alerts'] if a['id'] == data.alert_id), None)
                if alert is None:
                    raise HTTPException(422, 'Alerta inexistente nesta análise.')
                if alert['status'] == data.status:
                    raise HTTPException(422, 'O alerta já está nesse status.')
                entry = {'report_id': report_id, 'revision': current['revision'] + 1, 'alert_id': data.alert_id,
                         'previous_status': alert['status'], 'status': data.status, 'reviewer_id': user['id'],
                         'reason': data.reason, 'evidence_ref': data.evidence_ref, 'created_at': now(),
                         'previous_sha256': current['last_event_sha256']}
                content = canonical(entry)
                connection.execute(db.credit_alert_events.insert().values(
                    id=uid(), tenant_id=user['tenant_id'], report_id=report_id, revision=entry['revision'],
                    user_id=user['id'], created_at=entry['created_at'], input_json=content,
                    evidence_sha256=digest(content)))
                event(connection, user, 'credit_alert_review_recorded', report_id)
        except IntegrityError as exc:
            raise HTTPException(409, 'Conflito de revisão; recarregue a análise.') from exc
        with engine.connect() as connection:
            return detail_for(connection, report_id, user)

    @app.get('/api/credits/{report_id}/export')
    def credit_export(report_id: str, user=Depends(current_user)):
        report = credit_detail(report_id, user)
        return Response(json.dumps(report, ensure_ascii=False, indent=2), media_type='application/json',
                        headers={'Content-Disposition': f'attachment; filename="creditos-{report_id}.json"'})

    @app.get('/api/credits/{report_id}/checklist.csv')
    def credit_checklist(report_id: str, user=Depends(current_user)):
        report = credit_detail(report_id, user)
        stream = io.StringIO()
        writer = csv.writer(stream, delimiter=';')
        writer.writerow(['Alerta', 'Status', 'Tarefa de diligência', 'Linha', 'Evidência'])
        for task in report['diligence_checklist']:
            writer.writerow([safe_cell(task['alert_id']), safe_cell(task['status']), safe_cell(task['task']),
                             safe_cell(task['row']), safe_cell(json.dumps(task['evidence'], ensure_ascii=False))])
        return Response('﻿' + stream.getvalue(), media_type='text/csv; charset=utf-8',
                        headers={'Content-Disposition': f'attachment; filename="pendencias-{report_id}.csv"'})
