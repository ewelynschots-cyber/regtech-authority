"""Inteligência patrimonial: validação, alerta cronológico, fontes com documento, revisões, integridade e isolamento."""
import copy
import hashlib
import json
from io import BytesIO
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from sqlalchemy import update

from src.platform.app import create_app
from src.platform.patrimonial import alert_reviews, investigations

EXAMPLE = json.loads((Path(__file__).parents[2] / 'src/platform/patrimonial-example.json').read_text(encoding='utf-8'))


def register(client, email):
    r = client.post('/api/auth/register', json={'email': email, 'password': 'senha-longa-de-teste',
                                                'organization': 'Organização ' + email})
    assert r.status_code == 201, r.text
    return {'Authorization': 'Bearer ' + r.json()['access_token']}


def company(client, headers, cnpj='00000000000191'):
    r = client.post('/api/companies', headers=headers, json={'name': 'Empresa teste', 'cnpj': cnpj})
    assert r.status_code == 201, r.text
    return r.json()['id']


def pdf():
    writer, out = PdfWriter(), BytesIO()
    writer.add_blank_page(width=300, height=300)
    writer.write(out)
    return out.getvalue()


def upload(client, headers, company_id):
    r = client.post(f'/api/companies/{company_id}/documents', params={'filename': 'escritura.pdf'},
                    headers=headers, content=pdf())
    assert r.status_code == 201, r.text
    return r.json()['id']


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv('PLATFORM_ALLOW_PUBLIC_REGISTRATION', '1')
    app = create_app('sqlite://')
    with TestClient(app) as client:
        headers = register(client, 'patrimonial@exemplo.test')
        yield app, client, headers, company(client, headers)


def test_example_generates_alert_and_document_source(env):
    app, client, headers, company_id = env
    document_id = upload(client, headers, company_id)
    payload = copy.deepcopy(EXAMPLE)
    payload['sources'][1]['document_id'] = document_id

    assert client.post(f'/api/companies/{company_id}/patrimonial', json=payload).status_code in (401, 403)
    r = client.post(f'/api/companies/{company_id}/patrimonial', headers=headers, json=payload)
    assert r.status_code == 201, r.text
    body = r.json()
    a = body['assessment']
    assert [e['kind'] for e in a['events']] == ['tax_assessment', 'asset_transfer']
    assert a['summary'] == {'node_count': 3, 'edge_count': 2, 'source_count': 2, 'documented_sources': 1,
                            'event_count': 2, 'alert_count': 1}
    assert a['alerts'][0]['code'] == 'transfer_after_assessment'
    assert a['alerts'][0]['evidence']['transfer']['source_ids'] == ['F2']
    assert [s['status'] for s in a['sources']] == ['declared', 'document']
    assert a['sources'][1]['document']['sha256'] == hashlib.sha256(pdf()).hexdigest()
    assert any('SNIPER' in limit for limit in a['limitations'])
    assert body['input']['edges'][0]['from'] == 'P1'  # alias preservado na evidência
    assert body['alert_states'] == [{'alert_index': 0, 'status': 'pending', 'revision': 0, 'history': []}]

    assert client.get(f'/api/patrimonial/{body["id"]}', headers=headers).json() == body
    history = client.get(f'/api/companies/{company_id}/patrimonial', headers=headers).json()
    assert [h['id'] for h in history] == [body['id']]
    assert any(e['action'] == 'patrimonial_investigation' for e in client.get('/api/audit', headers=headers).json())

    dossier = client.post(f'/api/companies/{company_id}/dossier', headers=headers).json()['dossier']
    item = dossier['sections']['patrimonial']['items'][0]
    assert item['integrity'] == 'ok' and item['summary']['name'] == EXAMPLE['name']
    assert item['findings'][0]['code'] == 'transfer_after_assessment'


def test_same_day_or_earlier_transfer_has_no_alert(env):
    _, client, headers, company_id = env
    payload = copy.deepcopy(EXAMPLE)
    payload['events'][0]['date'] = payload['events'][1]['date']
    r = client.post(f'/api/companies/{company_id}/patrimonial', headers=headers, json=payload)
    assert r.status_code == 201 and r.json()['assessment']['alerts'] == []
    payload['events'][0]['date'] = '2026-01-01'
    r = client.post(f'/api/companies/{company_id}/patrimonial', headers=headers, json=payload)
    assert r.json()['assessment']['alerts'] == []


@pytest.mark.parametrize('change', [
    lambda p: p.update(legal_basis='  '),
    lambda p: p.update(purpose='curiosidade'),
    lambda p: p.update(sources=[]),
    lambda p: p.update(nodes=[]),
    lambda p: p['sources'][0].update(accessed_at='2026-11-17T10:00:00'),  # sem fuso
    lambda p: p['sources'].append(dict(p['sources'][0])),  # ID de fonte duplicado
    lambda p: p['nodes'].append(dict(p['nodes'][0])),  # ID de entidade duplicado
    lambda p: p['nodes'][0].update(source_ids=['ausente']),
    lambda p: p['nodes'][0].update(source_ids=[]),
    lambda p: p['edges'][0].update(to='X9'),
    lambda p: p['edges'][0].update(relation='amigo'),
    lambda p: p['events'][0].update(source_ids=['ausente']),
    lambda p: p['events'][0].update(entity_id='X9'),
    lambda p: p['events'][0].update(date='22/10/2026'),
    lambda p: p.update(sniper=True),  # campo não previsto
    lambda p: p['sources'][0].update(document_id='documento-inexistente'),
])
def test_invalid_payloads_are_rejected_and_not_saved(env, change):
    _, client, headers, company_id = env
    payload = copy.deepcopy(EXAMPLE)
    change(payload)
    assert client.post(f'/api/companies/{company_id}/patrimonial', headers=headers, json=payload).status_code == 422
    assert client.get(f'/api/companies/{company_id}/patrimonial', headers=headers).json() == []


def test_document_of_other_company_is_refused(env):
    _, client, headers, company_id = env
    other_company = company(client, headers, '11222333000181')
    payload = copy.deepcopy(EXAMPLE)
    payload['sources'][0]['document_id'] = upload(client, headers, other_company)
    r = client.post(f'/api/companies/{company_id}/patrimonial', headers=headers, json=payload)
    assert r.status_code == 422 and 'documento' in r.json()['detail']


def test_alert_reviews_are_chained_and_concurrency_safe(env):
    app, client, headers, company_id = env
    body = client.post(f'/api/companies/{company_id}/patrimonial', headers=headers, json=EXAMPLE).json()
    route = f'/api/patrimonial/{body["id"]}/alerts/0/reviews'
    review = {'status': 'in_review', 'reason': 'Conferir matrícula e data do registro.', 'evidence_ref': 'F2',
              'expected_revision': 0}
    r = client.post(route, headers=headers, json=review)
    assert r.status_code == 201, r.text
    state = r.json()['alert_states'][0]
    assert state['status'] == 'in_review' and state['revision'] == 1
    assert state['history'][0]['previous_sha256'] == body['evidence_sha256']
    assert state['history'][0]['created_by'] == 'patrimonial@exemplo.test'
    assert client.post(route, headers=headers, json=review).status_code == 409  # revisão desatualizada
    r = client.post(route, headers=headers, json=review | {'status': 'explained', 'expected_revision': 1})
    second = r.json()['alert_states'][0]['history'][1]
    assert second['previous_sha256'] == state['history'][0]['evidence_sha256']
    assert client.post(f'/api/patrimonial/{body["id"]}/alerts/5/reviews', headers=headers,
                       json=review | {'expected_revision': 2}).status_code == 422
    assert client.post(route, headers=headers, json=review | {'reason': 'curta', 'expected_revision': 2}).status_code == 422

    with app.state.engine.begin() as c:
        c.execute(update(alert_reviews).where(alert_reviews.c.revision == 1).values(
            content_json=json.dumps({'status': 'explained'})))
    assert client.get(f'/api/patrimonial/{body["id"]}', headers=headers).status_code == 409


def test_tampered_investigation_is_detected(env):
    app, client, headers, company_id = env
    body = client.post(f'/api/companies/{company_id}/patrimonial', headers=headers, json=EXAMPLE).json()
    with app.state.engine.begin() as c:
        c.execute(update(investigations).values(assessment_json='{"alerts":[]}'))
    assert client.get(f'/api/patrimonial/{body["id"]}', headers=headers).status_code == 409
    assert client.post(f'/api/patrimonial/{body["id"]}/alerts/0/reviews', headers=headers, json={
        'status': 'in_review', 'reason': 'Conferir matrícula e data.', 'expected_revision': 0}).status_code == 409
    dossier = client.post(f'/api/companies/{company_id}/dossier', headers=headers).json()['dossier']
    assert [f['section'] for f in dossier['integrity']['failures']] == ['patrimonial']


def test_other_organization_cannot_see_or_review(env):
    _, client, headers, company_id = env
    body = client.post(f'/api/companies/{company_id}/patrimonial', headers=headers, json=EXAMPLE).json()
    other = register(client, 'outra@exemplo.test')
    assert client.post(f'/api/companies/{company_id}/patrimonial', headers=other, json=EXAMPLE).status_code == 404
    assert client.get(f'/api/companies/{company_id}/patrimonial', headers=other).status_code == 404
    assert client.get(f'/api/patrimonial/{body["id"]}', headers=other).status_code == 404
    assert client.post(f'/api/patrimonial/{body["id"]}/alerts/0/reviews', headers=other, json={
        'status': 'in_review', 'reason': 'Tentativa de outra organização.', 'expected_revision': 0}).status_code == 404
    other_company = company(client, other)
    payload = copy.deepcopy(EXAMPLE)
    payload['sources'][0]['document_id'] = upload(client, headers, company_id)  # documento da 1ª organização
    assert client.post(f'/api/companies/{other_company}/patrimonial', headers=other, json=payload).status_code == 422


def test_catalog_offers_fictitious_example(env):
    _, client, headers, _ = env
    data = client.get('/api/patrimonial/catalog', headers=headers).json()
    assert data['example'] == EXAMPLE and 'fiscal_diligence' in data['purposes']
    assert 'fictíci' in data['example']['legal_basis']
