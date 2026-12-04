"""API de direitos creditórios, consultas DataJud e reconsultas na plataforma integrada."""
import copy
import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from src.platform import storage as db
from src.platform.app import create_app
from src.platform.credit_routes import safe_cell
from src.platform.datajud import lookup_process
from src.platform.processes import run_due

EXAMPLE = Path(__file__).resolve().parents[2] / 'src' / 'platform' / 'credits-example.json'
PROCESS = '00008323520184013202'  # Exemplo da documentação oficial do CNJ; a rede é sempre simulada.
CNPJ, OTHER = '00000000000191', '27977293000118'


def datajud_response(movements=(('2026-10-20T09:00:00Z', 'Movimento de teste'),), total=None):
    hits = [{'_source': {'numeroProcesso': PROCESS, 'tribunal': 'TRF1', 'grau': 'G1', 'nivelSigilo': 0,
                         'classe': {'codigo': 1, 'nome': 'Classe de teste'}, 'orgaoJulgador': {'nome': 'Órgão de teste'},
                         'dataHoraUltimaAtualizacao': max(m[0] for m in movements),
                         'movimentos': [{'dataHora': when, 'nome': name} for when, name in movements]}}]
    return json.dumps({'timed_out': False, 'hits': {'total': {'value': total or 1, 'relation': 'eq'},
                                                    'hits': hits}}).encode()


class FakeSource:
    """Substitui a rede: cada chamada usa o cliente DataJud real com transporte simulado."""

    def __init__(self):
        self.calls = []
        self.movements = [('2026-10-20T09:00:00Z', 'Movimento de teste')]
        self.error = None

    def __call__(self, number):
        self.calls.append(number)

        def transport(url, body, key):
            if self.error:
                raise self.error
            return datajud_response(self.movements)
        return lookup_process(number, 'chave-ficticia', transport)


@pytest.fixture
def source():
    return FakeSource()


@pytest.fixture
def app(source):
    return create_app('sqlite://', process_source=source)


@pytest.fixture
def client(app):
    with TestClient(app) as test_client:
        yield test_client


def login(client, email):
    response = client.post('/api/auth/register', json={'organization': 'Organização ' + email, 'email': email,
                                                       'password': 'senha-ficticia-de-teste-longa'})
    assert response.status_code == 201, response.text
    return {'Authorization': 'Bearer ' + response.json()['access_token']}


def company(client, headers, cnpj=CNPJ):
    response = client.post('/api/companies', json={'name': 'Empresa fictícia', 'cnpj': cnpj}, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()['id']


@pytest.fixture
def user(client):
    headers = login(client, 'analista@exemplo.test')
    return headers, company(client, headers)


@pytest.fixture
def payload():
    data = json.loads(EXAMPLE.read_text())
    data['credits'][0]['process_number'] = PROCESS
    return data


def codes(report):
    return {alert['code'] for alert in report['assessment']['alerts']}


def test_roundtrip_review_chain_checklist_and_export(client, user, payload):
    headers, company_id = user
    created = client.post(f'/api/companies/{company_id}/credits', json=payload, headers=headers)
    assert created.status_code == 201, created.text
    report = created.json()
    assert report['revision'] == 0 and report['input']['company']['cnpj'] == CNPJ
    assert client.get(f'/api/companies/{company_id}/credits', headers=headers).json()[0]['id'] == report['id']
    alert = report['assessment']['alerts'][0]
    review = {'alert_id': alert['id'], 'status': 'in_review', 'reason': 'Examinar a certidão fictícia',
              'evidence_ref': 'Certidão fictícia', 'expected_revision': 0}
    reviewed = client.post(f'/api/credits/{report["id"]}/reviews', json=review, headers=headers)
    assert reviewed.status_code == 201, reviewed.text
    assert reviewed.json()['revision'] == 1
    assert reviewed.json()['reviews'][0]['event']['previous_sha256'] == report['evidence_sha256']
    stale = client.post(f'/api/credits/{report["id"]}/reviews', json=review, headers=headers)
    assert stale.status_code == 409
    same = client.post(f'/api/credits/{report["id"]}/reviews', json=review | {'expected_revision': 1}, headers=headers)
    assert same.status_code == 422
    unknown = client.post(f'/api/credits/{report["id"]}/reviews',
                          json=review | {'alert_id': 'A9999', 'expected_revision': 1}, headers=headers)
    assert unknown.status_code == 422
    resolved = client.post(f'/api/credits/{report["id"]}/reviews',
                           json=review | {'status': 'resolved', 'expected_revision': 1}, headers=headers).json()
    assert alert['id'] not in {task['alert_id'] for task in resolved['diligence_checklist']}
    checklist = client.get(f'/api/credits/{report["id"]}/checklist.csv', headers=headers)
    assert checklist.text.startswith('﻿Alerta;Status') and alert['id'] not in checklist.text
    exported = client.get(f'/api/credits/{report["id"]}/export', headers=headers)
    assert 'attachment' in exported.headers['content-disposition']
    assert exported.json()['revision'] == 2


@pytest.mark.parametrize('value', ['NaN', 'Infinity', '-1', '0', '1.001', True, {}])
def test_invalid_face_rejected_without_write(client, user, payload, value):
    headers, company_id = user
    payload['credits'][0]['face_amount'] = value
    assert client.post(f'/api/companies/{company_id}/credits', json=payload, headers=headers).status_code == 422
    assert client.get(f'/api/companies/{company_id}/credits', headers=headers).json() == []


def test_import_preserves_file_hash_and_rejects_bad_files(client, user, payload):
    headers, company_id = user
    content = json.dumps(payload)
    created = client.post(f'/api/companies/{company_id}/credits/import',
                          json={'filename': 'carteira.json', 'content': content}, headers=headers)
    assert created.status_code == 201, created.text
    assert created.json()['input']['import']['file_sha256'] == hashlib.sha256(content.encode()).hexdigest()
    bad = client.post(f'/api/companies/{company_id}/credits/import',
                      json={'filename': 'bad.json', 'content': '{bad'}, headers=headers)
    assert bad.status_code == 422
    large = client.post(f'/api/companies/{company_id}/credits/import',
                        json={'filename': 'large.json', 'content': 'x' * 2_000_001}, headers=headers)
    assert large.status_code == 422
    raw = client.post(f'/api/companies/{company_id}/credits', content=b'x' * 2_000_001,
                      headers=headers | {'Content-Type': 'application/json'})
    assert raw.status_code == 413


def test_lookup_cached_linked_and_court_divergence(client, user, payload, source):
    headers, company_id = user
    path = f'/api/companies/{company_id}/processes/lookups'
    first = client.post(path, json={'process_number': '0000832-35.2018.4.01.3202'}, headers=headers)
    assert first.status_code == 201, first.text
    lookup = first.json()
    assert lookup['status'] == 'found' and lookup['comparison']['result'] == 'first' and not lookup['cache_used']
    again = client.post(path, json={'process_number': PROCESS}, headers=headers).json()
    assert again['cache_used'] and again['id'] == lookup['id'] and len(source.calls) == 1
    assert client.get(f'/api/processes/lookups/{lookup["id"]}', headers=headers).json()['lookup']['records']
    payload['credits'][0]['court'] = 'TJSP'
    payload['process_lookup_ids'] = [lookup['id']]
    report = client.post(f'/api/companies/{company_id}/credits', json=payload, headers=headers).json()
    assert 'PROCESS_COURT_MISMATCH' in codes(report)
    assert 'PUBLIC_PROCESS_CHECK_PENDING' not in codes(report)
    assert report['assessment']['process_queries'][0]['id'] == lookup['id']
    assert report['assessment']['process_queries'][0]['evidence_sha256'] == lookup['evidence_sha256']


def test_unrelated_or_foreign_lookup_not_accepted(client, user, payload):
    headers, company_id = user
    lookup = client.post(f'/api/companies/{company_id}/processes/lookups', json={'process_number': PROCESS},
                         headers=headers).json()
    unrelated = copy.deepcopy(payload)
    unrelated['credits'][0]['process_number'] = '0000000-00.0000.0.00.0000'
    unrelated['process_lookup_ids'] = [lookup['id']]
    assert client.post(f'/api/companies/{company_id}/credits', json=unrelated, headers=headers).status_code == 422
    other_company = company(client, headers, OTHER)
    payload['process_lookup_ids'] = [lookup['id']]
    assert client.post(f'/api/companies/{other_company}/credits', json=payload, headers=headers).status_code == 422


def test_unavailable_source_keeps_check_pending(client, user, payload, source):
    headers, company_id = user
    source.error = TimeoutError()
    lookup = client.post(f'/api/companies/{company_id}/processes/lookups', json={'process_number': PROCESS},
                         headers=headers).json()
    assert lookup['status'] == 'unavailable' and lookup['lookup']['error_code'] == 'timeout'
    assert lookup['comparison'] == {'result': 'not_compared', 'reason': 'timeout'}
    payload['process_lookup_ids'] = [lookup['id']]
    report = client.post(f'/api/companies/{company_id}/credits', json=payload, headers=headers).json()
    assert 'PUBLIC_PROCESS_CHECK_PENDING' in codes(report)


def test_tenant_isolation(client, user, payload):
    headers, company_id = user
    report = client.post(f'/api/companies/{company_id}/credits', json=payload, headers=headers).json()
    lookup = client.post(f'/api/companies/{company_id}/processes/lookups', json={'process_number': PROCESS},
                         headers=headers).json()
    intruder = login(client, 'outra@exemplo.test')
    assert client.get(f'/api/credits/{report["id"]}', headers=intruder).status_code == 404
    assert client.get(f'/api/credits/{report["id"]}/export', headers=intruder).status_code == 404
    assert client.post(f'/api/credits/{report["id"]}/reviews', headers=intruder, json={
        'alert_id': 'A0001', 'status': 'in_review', 'reason': 'Tentativa indevida', 'evidence_ref': 'Nenhuma',
        'expected_revision': 0}).status_code == 404
    assert client.get(f'/api/processes/lookups/{lookup["id"]}', headers=intruder).status_code == 404
    for path in ('credits', 'processes/lookups', 'processes/monitors'):
        assert client.get(f'/api/companies/{company_id}/{path}', headers=intruder).status_code == 404
    assert client.post(f'/api/companies/{company_id}/processes/monitors', json={'process_number': PROCESS},
                       headers=intruder).status_code == 404
    own_company = company(client, intruder)
    payload['process_lookup_ids'] = [lookup['id']]
    assert client.post(f'/api/companies/{own_company}/credits', json=payload, headers=intruder).status_code == 404


def test_tampering_is_detected(client, app, user, payload):
    headers, company_id = user
    lookup = client.post(f'/api/companies/{company_id}/processes/lookups', json={'process_number': PROCESS},
                         headers=headers).json()
    report = client.post(f'/api/companies/{company_id}/credits', json=payload, headers=headers).json()
    client.post(f'/api/credits/{report["id"]}/reviews', headers=headers, json={
        'alert_id': report['assessment']['alerts'][0]['id'], 'status': 'in_review',
        'reason': 'Examinar a certidão fictícia', 'evidence_ref': 'Certidão fictícia', 'expected_revision': 0})
    engine = app.state.engine
    with engine.begin() as connection:
        connection.execute(update(db.process_lookups).values(
            input_json=db.process_lookups.c.input_json + ' '))
        event = connection.execute(select(db.credit_alert_events)).mappings().one()
        connection.execute(update(db.credit_alert_events).values(
            input_json=event['input_json'].replace('in_review', 'resolved')))
    assert client.get(f'/api/processes/lookups/{lookup["id"]}', headers=headers).status_code == 409
    payload['process_lookup_ids'] = [lookup['id']]
    assert client.post(f'/api/companies/{company_id}/credits', json=payload, headers=headers).status_code == 409
    assert client.get(f'/api/credits/{report["id"]}', headers=headers).status_code == 409
    with engine.begin() as connection:
        connection.execute(db.credit_alert_events.delete())
        connection.execute(update(db.credit_reports).values(name='Alterado'))
    # Sem a revisão adulterada, a análise volta a abrir; a coluna auxiliar não altera o que é exibido.
    reopened = client.get(f'/api/credits/{report["id"]}', headers=headers).json()
    assert reopened['name'] == payload['name']
    assert client.get(f'/api/companies/{company_id}/credits', headers=headers).json()[0]['name'] == payload['name']
    with engine.begin() as connection:
        row = connection.execute(select(db.credit_reports)).mappings().one()
        connection.execute(update(db.credit_reports).values(
            assessment_json=row['assessment_json'].replace('"precatorio"', '"contractual"')))
    assert client.get(f'/api/credits/{report["id"]}', headers=headers).status_code == 409


def test_linked_backing_report_must_exist_in_tenant(client, user, payload):
    headers, company_id = user
    payload['linked_fidc_analysis_id'] = 'inexistente'
    assert client.post(f'/api/companies/{company_id}/credits', json=payload, headers=headers).status_code == 404


def test_monitor_rechecks_detect_changes_and_failures(client, app, user, source):
    headers, company_id = user
    monitor_path = f'/api/companies/{company_id}/processes/monitors'
    enabled = client.post(monitor_path, json={'process_number': PROCESS}, headers=headers)
    assert enabled.status_code == 201 and enabled.json()['enabled']
    engine = app.state.engine
    start = datetime.now(timezone.utc)

    first = run_due(engine, source, clock=lambda: start)
    assert [item['comparison'] for item in first] == ['first']
    assert run_due(engine, source, clock=lambda: start) == []  # já reservado/agendado
    assert run_due(engine, source, clock=lambda: start + timedelta(hours=23)) == []

    later = start + timedelta(hours=25)
    assert [item['comparison'] for item in run_due(engine, source, clock=lambda: later)] == ['unchanged']

    source.error = TimeoutError()
    failed_at = later + timedelta(hours=25)
    assert [item['comparison'] for item in run_due(engine, source, clock=lambda: failed_at)] == ['not_compared']
    monitor = client.get(monitor_path, headers=headers).json()[0]
    assert monitor['last']['status'] == 'unavailable'
    assert datetime.fromisoformat(monitor['next_check']) == failed_at + timedelta(hours=1)

    source.error = None
    source.movements.append(('2026-11-02T10:00:00Z', 'Expedição de requisitório fictício'))
    changed_at = failed_at + timedelta(hours=2)
    assert [item['comparison'] for item in run_due(engine, source, clock=lambda: changed_at)] == ['changed']
    monitor = client.get(monitor_path, headers=headers).json()[0]
    comparison = monitor['last']['comparison']
    assert comparison['new_movement_count'] == 1
    assert comparison['new_movements'][0]['nome'] == 'Expedição de requisitório fictício'
    history = client.get(f'/api/companies/{company_id}/processes/lookups?process={PROCESS}', headers=headers).json()
    assert [item['comparison'] for item in history] == ['changed', 'not_compared', 'unchanged', 'first']
    assert {item['origin'] for item in history} == {'scheduled'}

    disabled = client.post(monitor_path, json={'process_number': PROCESS, 'enabled': False}, headers=headers)
    assert disabled.json()['enabled'] is False
    assert run_due(engine, source, clock=lambda: changed_at + timedelta(days=5)) == []


def test_demo_blocks_external_queries(source):
    with TestClient(create_app('sqlite://', demo=True, process_source=source)) as client:
        headers = login(client, 'demo@exemplo.test')
        company_id = company(client, headers)
        assert client.post(f'/api/companies/{company_id}/processes/lookups', json={'process_number': PROCESS},
                           headers=headers).status_code == 403
        assert client.post(f'/api/companies/{company_id}/processes/monitors', json={'process_number': PROCESS},
                           headers=headers).status_code == 403
    assert source.calls == []


def test_invalid_process_number_rejected(client, user):
    headers, company_id = user
    response = client.post(f'/api/companies/{company_id}/processes/lookups',
                           json={'process_number': '0' * 20}, headers=headers)
    assert response.status_code == 422


def test_checklist_cells_cannot_start_formulas():
    assert safe_cell('=HYPERLINK("x")') == "'=HYPERLINK(\"x\")"
    assert safe_cell('  +1') == "'  +1"
    assert safe_cell('Texto') == 'Texto'
