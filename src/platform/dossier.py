"""Dossiê consolidado por empresa.

Reúne o que cada módulo já gravou (não faz novas consultas), recalcula o SHA-256 de cada registro,
informa o status de cada fonte e grava a exportação com o próprio hash para conferência posterior.
"""
import hashlib
import json
from collections import defaultdict

from fastapi import Depends, HTTPException, Query
from pathlib import Path

from fastapi.responses import FileResponse, Response
from sqlalchemy import Column, String, Table, Text, select

from src.platform import storage as db
from src.platform.provider import SOURCE as CADASTRAL_SOURCE
from src.platform import patrimonial as patrimonial_module
from src.platform import pgfn as pgfn_module
from src.platform.source_checks import SOURCES as ASSISTED_SOURCES, source_checks

dossier_exports = Table('pilot_dossier_exports', db.metadata,
    Column('id', String, primary_key=True), Column('tenant_id', String, nullable=False, index=True),
    Column('company_id', String, nullable=False, index=True), Column('created_by', String, nullable=False),
    Column('created_at', String, nullable=False), Column('content_json', Text, nullable=False),
    Column('sha256', String, nullable=False))

SECTION_LIMIT = 200

GENERAL_LIMITATIONS = [
    'O dossiê reúne apenas registros já gravados na plataforma; não executa novas consultas.',
    'Cada seção mostra no máximo %d registros, do mais recente ao mais antigo.' % SECTION_LIMIT,
    'A integridade é conferida recalculando o SHA-256 de cada registro no momento da exportação.',
    'Achados automáticos exigem revisão humana; o dossiê não substitui a análise do responsável.',
]


def canonical(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def sha256_text(text):
    return hashlib.sha256(text.encode()).hexdigest()


def _hash_stored_text(column):
    return lambda row: sha256_text(row[column])


def _hash_input_and_assessment(row):
    return sha256_text(canonical({'input': json.loads(row['input_json']),
                                  'assessment': json.loads(row['assessment_json'])}))


def _hash_content(row):
    return hashlib.sha256(row['content']).hexdigest()


# (chave, rótulo, tabela, coluna do hash gravado, como recalcular)
SECTIONS = (
    ('cadastral', 'Consulta cadastral (KYB)', db.reports, 'evidence_sha256', _hash_stored_text('evidence_json')),
    ('diligence', 'Diligência e PEP', db.diligence_reports, 'evidence_sha256', _hash_stored_text('input_json')),
    ('antifraud', 'Antifraude', db.antifraud_reports, 'evidence_sha256', _hash_input_and_assessment),
    ('financial', 'FIDC, CDB e risco financeiro', db.financial_reports, 'evidence_sha256', _hash_input_and_assessment),
    ('credit', 'Direitos creditórios e precatórios', db.credit_reports, 'evidence_sha256', _hash_input_and_assessment),
    ('dre', 'DRE e DFP', db.dre_reports, 'evidence_sha256', _hash_stored_text('input_json')),
    ('capital', 'Capital e endividamento', db.capital_reports, 'evidence_sha256', _hash_stored_text('input_json')),
    ('processes', 'Consultas processuais (DataJud)', db.process_lookups, 'evidence_sha256', _hash_stored_text('input_json')),
    ('pgfn', 'PGFN — dívida ativa da União (dados abertos)', pgfn_module.pgfn_lookups, 'evidence_sha256',
     _hash_stored_text('input_json')),
    ('source_checks', 'Consultas assistidas a fontes oficiais', source_checks, 'evidence_sha256',
     _hash_stored_text('input_json')),
    ('patrimonial', 'Inteligência patrimonial', patrimonial_module.investigations, 'evidence_sha256',
     _hash_input_and_assessment),
    ('documents', 'Documentos', db.documents, 'sha256', _hash_content),
)


def _assessment(row):
    raw = row.get('assessment_json')
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _summary(key, row, assessment):
    if key == 'documents':
        return {'filename': row['filename'], 'size': row['size'], 'pages': row['pages']}
    if key == 'pgfn':
        data = json.loads(row['input_json'])
        return {'status': data['status'], 'records': len(data['records']),
                'bases': [b['system'] + ' ' + b['quarter'] for b in data['bases']],
                'totals_by_situation_type': data['totals_by_situation_type']}
    if key == 'source_checks':
        data = json.loads(row['input_json'])
        return {k: data[k] for k in ('source', 'source_name', 'result', 'consulted_at', 'query', 'reference')} | {
            'document_sha256': data['document'] and data['document']['sha256']}
    if key == 'processes':
        lookup = json.loads(row['input_json']).get('lookup', {})
        return {'process_number': row['process_number'], 'origin': row['origin'], 'status': row['status'],
                'error': lookup.get('error_code') or lookup.get('error')}
    summary = {k: assessment[k] for k in ('level', 'status', 'summary') if k in assessment}
    if key == 'cadastral':
        summary['source'] = row['source']
        summary['source_url'] = row['source_url']
    if key == 'financial':
        summary['kind'] = row['kind']
    if key in ('credit', 'patrimonial'):
        summary['name'] = row['name']
    return summary


def _item(key, row, stored_column, recompute, emails):
    assessment = _assessment(row)
    stored = row[stored_column]
    try:
        ok = recompute(row) == stored
    except (ValueError, TypeError, KeyError):
        ok = False
    findings = assessment.get('findings')
    if findings is None:
        findings = assessment.get('alerts')
    limitations = assessment.get('limitations') or []
    try:
        summary = _summary(key, row, assessment)
        if key == 'pgfn':
            data = json.loads(row['input_json'])
            findings, limitations = data['records'], data['limitations']
        elif key == 'source_checks':
            data = json.loads(row['input_json'])
            findings = [data['summary']] if data['result'] in ('encontrado', 'parcial') else []
    except (ValueError, TypeError, KeyError):
        # Registro adulterado ou corrompido: aparece como falha de integridade, sem derrubar o dossiê.
        ok, summary, findings, limitations = False, {}, [], []
    return {'id': row['id'], 'created_at': row['created_at'],
            'created_by': emails.get(row['created_by'], row['created_by']),
            'sha256': stored, 'integrity': 'ok' if ok else 'falhou', 'summary': summary,
            'findings': findings if isinstance(findings, list) else [],
            'limitations': limitations}


def _latest_by(rows, field):
    latest = {}
    for row in rows:  # já ordenados do mais recente ao mais antigo
        latest.setdefault(row[field], row)
    return latest


def _source_status(c, tenant, company_id, sections):
    sources = []
    cadastral = sections['cadastral']['items']
    failure = c.execute(select(db.events.c.created_at).where(
        db.events.c.tenant_id == tenant, db.events.c.subject_id == company_id,
        db.events.c.action == 'consultation_failed').order_by(db.events.c.created_at.desc()).limit(1)).scalar()
    last = cadastral[0]['created_at'] if cadastral else None
    if failure and (not last or failure > last):
        status, note = 'indisponivel', 'A última tentativa de consulta falhou em %s.' % failure
    elif last:
        status, note = 'consultada', None
    else:
        status, note = 'nao_consultada', 'Nenhuma consulta registrada para esta empresa.'
    sources.append({'key': 'cadastral', 'name': CADASTRAL_SOURCE, 'status': status, 'last_checked_at': last,
                    'note': note})

    lookups = c.execute(select(db.process_lookups).where(
        db.process_lookups.c.tenant_id == tenant, db.process_lookups.c.company_id == company_id)
        .order_by(db.process_lookups.c.created_at.desc())).mappings().all()
    if lookups:
        latest = _latest_by(lookups, 'process_number')
        failed = sorted(n for n, r in latest.items() if r['status'] not in ('found', 'not_found'))
        status = 'parcial' if failed else 'consultada'
        note = ('Última consulta sem resultado conclusivo para: %s.' % ', '.join(failed)) if failed else None
        sources.append({'key': 'datajud', 'name': 'DataJud — CNJ', 'status': status,
                        'last_checked_at': lookups[0]['created_at'], 'note': note,
                        'processes': len(latest)})
    else:
        sources.append({'key': 'datajud', 'name': 'DataJud — CNJ', 'status': 'nao_consultada',
                        'last_checked_at': None, 'note': 'Nenhum processo consultado para esta empresa.'})

    public = c.execute(select(db.financial_public_sources).where(
        db.financial_public_sources.c.tenant_id == tenant, db.financial_public_sources.c.company_id == company_id)
        .order_by(db.financial_public_sources.c.created_at.desc())).mappings().all()
    names = {'issuer': 'Banco Central do Brasil — IFData', 'backing': 'CVM — Cadastro de fundos e classes'}
    for kind, row in sorted(_latest_by(public, 'kind').items()):
        ok = sha256_text(row['input_json']) == row['evidence_sha256']
        sources.append({'key': 'public_' + kind, 'name': names.get(kind, kind), 'status': 'consultada',
                        'last_checked_at': row['created_at'], 'sha256': row['evidence_sha256'],
                        'integrity': 'ok' if ok else 'falhou', 'note': None})

    pgfn_items = [i for i in sections['pgfn']['items'] if i['integrity'] == 'ok']
    if pgfn_items:
        latest = pgfn_items[0]
        sources.append({'key': 'pgfn', 'name': 'PGFN — dívida ativa da União (dados abertos)',
                        'status': latest['summary']['status'], 'last_checked_at': latest['created_at'],
                        'method': 'base_oficial_importada', 'sha256': latest['sha256'],
                        'note': 'Bases: ' + (', '.join(latest['summary']['bases']) or 'nenhuma') + '.'})
    else:
        loaded = pgfn_module.active_imports(c)
        sources.append({'key': 'pgfn', 'name': 'PGFN — dívida ativa da União (dados abertos)',
                        'status': 'nao_consultada' if loaded else 'indisponivel', 'last_checked_at': None,
                        'method': 'base_oficial_importada',
                        'note': 'Nenhuma consulta registrada para esta empresa.' if loaded else
                                'Base de dados abertos da PGFN não carregada nesta instalação.'})

    checks = [i for i in sections['source_checks']['items'] if i['integrity'] == 'ok']  # mais recente primeiro
    latest_check = {}
    for item in checks:
        latest_check.setdefault(item['summary']['source'], item)
    for key, info in ASSISTED_SOURCES.items():
        item = latest_check.get(key)
        if item:
            sources.append({'key': key, 'name': info['name'], 'status': item['summary']['result'],
                            'last_checked_at': item['summary']['consulted_at'], 'method': 'consulta_assistida',
                            'url': info['url'], 'sha256': item['sha256'],
                            'evidence_document_sha256': item['summary']['document_sha256'],
                            'note': 'Consulta registrada por %s: %s' % (item['created_by'], item['summary']['query'])})
        else:
            sources.append({'key': key, 'name': info['name'], 'status': 'requer_acesso_autorizado',
                            'last_checked_at': None, 'method': 'consulta_assistida', 'url': info['url'],
                            'note': info['access'] + ' Nenhuma consulta assistida registrada; '
                                    'a ausência de registro não indica ausência de apontamentos.'})
    return sources


def _aml(c, tenant, cnpj):
    """PLD/FT é por cliente da organização; vincula quando o documento do cliente é o CNPJ da empresa."""
    needle = '"document":"%s"' % cnpj
    versions = c.execute(select(db.aml_client_versions.c.external_id, db.aml_client_versions.c.input_json).where(
        db.aml_client_versions.c.tenant_id == tenant,
        db.aml_client_versions.c.input_json.contains(needle))).all()
    clients = sorted({ext for ext, raw in versions if json.loads(raw).get('document') == cnpj})
    if not clients:
        return {'linked_clients': [], 'alerts': [], 'cases': []}
    alerts = c.execute(select(db.aml_alerts).where(
        db.aml_alerts.c.tenant_id == tenant, db.aml_alerts.c.client_external_id.in_(clients))
        .order_by(db.aml_alerts.c.created_at.desc()).limit(SECTION_LIMIT)).mappings().all()
    cases = c.execute(select(db.aml_cases).where(
        db.aml_cases.c.tenant_id == tenant, db.aml_cases.c.client_external_id.in_(clients))
        .order_by(db.aml_cases.c.created_at.desc()).limit(SECTION_LIMIT)).mappings().all()
    return {'linked_clients': clients,
            'alerts': [{'id': a['id'], 'rule': a['rule'], 'status': a['status'], 'created_at': a['created_at'],
                        'client_external_id': a['client_external_id'], 'case_id': a['case_id'],
                        'sha256': a['evidence_sha256'],
                        'integrity': 'ok' if sha256_text(a['evidence_json']) == a['evidence_sha256'] else 'falhou'}
                       for a in alerts],
            'cases': [{'id': k['id'], 'title': k['title'], 'status': k['status'], 'created_at': k['created_at'],
                       'client_external_id': k['client_external_id']} for k in cases]}


def build_dossier(c, company, user, generated_at, dossier_id):
    tenant = user['tenant_id']
    emails = dict(c.execute(select(db.users.c.id, db.users.c.email).where(db.users.c.tenant_id == tenant)).all())
    sections = {}
    for key, label, table, stored_column, recompute in SECTIONS:
        query = select(table).where(table.c.tenant_id == tenant, table.c.company_id == company['id'])
        rows = c.execute(query.order_by(table.c.created_at.desc(), table.c.id).limit(SECTION_LIMIT + 1)).mappings().all()
        items = [_item(key, dict(r), stored_column, recompute, emails) for r in rows[:SECTION_LIMIT]]
        sections[key] = {'label': label, 'count': len(items), 'truncated': len(rows) > SECTION_LIMIT, 'items': items}
    aml = _aml(c, tenant, company['cnpj'])
    failures = [{'section': k, 'id': i['id']} for k, s in sections.items() for i in s['items'] if i['integrity'] != 'ok']
    failures += [{'section': 'pld_ft', 'id': a['id']} for a in aml['alerts'] if a['integrity'] != 'ok']
    dossier = {
        'id': dossier_id, 'version': 1, 'generated_at': generated_at,
        'generated_by': user['email'], 'organization': user['organization'],
        'company': {k: company[k] for k in ('id', 'cnpj', 'name', 'created_at')},
        'integrity': {'status': 'ok' if not failures else 'falhou', 'failures': failures,
                      'method': 'SHA-256 recalculado a partir do conteúdo gravado de cada registro'},
        'sources': _source_status(c, tenant, company['id'], sections),
        'sections': sections, 'pld_ft': aml,
        'totals': {'records': sum(s['count'] for s in sections.values()),
                   'findings': sum(len(i['findings']) for s in sections.values() for i in s['items']),
                   'aml_alerts': len(aml['alerts'])},
        'limitations': GENERAL_LIMITATIONS,
    }
    return dossier


def register_dossier_routes(app, engine, current_user, owned, event, uid, now):
    def stored(c, dossier_id, user):
        row = owned(c, dossier_exports, dossier_id, user)
        if sha256_text(row['content_json']) != row['sha256']:
            raise HTTPException(409, 'Falha de integridade do dossiê gravado.')
        return row

    @app.get('/dossier.js', include_in_schema=False)
    def dossier_script():
        return FileResponse(Path(__file__).with_name('dossier.js'), media_type='application/javascript')

    @app.post('/api/companies/{company_id}/dossier', status_code=201)
    def create_dossier(company_id: str, user=Depends(current_user)):
        with engine.begin() as c:
            company = owned(c, db.companies, company_id, user)
            dossier = build_dossier(c, company, user, now(), uid())
            content = canonical(dossier)
            row = {'id': dossier['id'], 'tenant_id': user['tenant_id'], 'company_id': company_id,
                   'created_by': user['id'], 'created_at': dossier['generated_at'], 'content_json': content,
                   'sha256': sha256_text(content)}
            c.execute(dossier_exports.insert().values(**row))
            event(c, user, 'dossier_exported', row['id'])
        return {'sha256': row['sha256'], 'dossier': dossier}

    @app.get('/api/companies/{company_id}/dossiers')
    def list_dossiers(company_id: str, offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100),
                      user=Depends(current_user)):
        with engine.connect() as c:
            owned(c, db.companies, company_id, user)
            emails = dict(c.execute(select(db.users.c.id, db.users.c.email)
                                    .where(db.users.c.tenant_id == user['tenant_id'])).all())
            rows = c.execute(select(dossier_exports.c.id, dossier_exports.c.created_at, dossier_exports.c.created_by,
                                    dossier_exports.c.sha256).where(
                dossier_exports.c.tenant_id == user['tenant_id'], dossier_exports.c.company_id == company_id)
                .order_by(dossier_exports.c.created_at.desc(), dossier_exports.c.id).offset(offset).limit(limit)).mappings()
            return [dict(r) | {'created_by': emails.get(r['created_by'], r['created_by'])} for r in rows]

    @app.get('/api/dossiers/{dossier_id}')
    def get_dossier(dossier_id: str, download: bool = False, user=Depends(current_user)):
        with engine.connect() as c:
            row = stored(c, dossier_id, user)
        if download:
            return Response(row['content_json'], media_type='application/json', headers={
                'Content-Disposition': 'attachment; filename="dossie-%s.json"' % dossier_id,
                'X-Content-SHA256': row['sha256']})
        return {'sha256': row['sha256'], 'dossier': json.loads(row['content_json'])}

    @app.post('/api/dossiers/verify')
    def verify_dossier(payload: dict, user=Depends(current_user)):
        """Confere se um arquivo exportado é idêntico ao registrado pela organização."""
        dossier_id = payload.get('id') if isinstance(payload, dict) else None
        if not isinstance(dossier_id, str):
            raise HTTPException(422, 'Envie o conteúdo do dossiê exportado.')
        with engine.connect() as c:
            row = stored(c, dossier_id, user)
        computed = sha256_text(canonical(payload))
        return {'id': dossier_id, 'match': computed == row['sha256'], 'sha256': computed,
                'registered_sha256': row['sha256'], 'registered_at': row['created_at']}
