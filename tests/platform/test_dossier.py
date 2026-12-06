"""Dossiê consolidado: proveniência, SHA-256, achados, limites, status de fontes, exportação e isolamento."""
import hashlib
import json
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from sqlalchemy import update

from src.platform import aml
from src.platform import storage as db
from src.platform.app import create_app
from src.platform.dossier import canonical, dossier_exports
from src.platform.provider import ProviderError
from test_credit_api import PROCESS, FakeSource
from test_dre import period

CNPJ = '00000000000191'


async def provider(cnpj):
    return {'cnpj': cnpj, 'razao_social': 'Empresa de teste', 'situacao_cadastral': 2}


async def failing_provider(cnpj):
    raise ProviderError('Fonte indisponível no teste.', 502)


def pdf():
    writer = PdfWriter()
    writer.add_blank_page(width=300, height=300)
    out = BytesIO()
    writer.write(out)
    return out.getvalue()


def register(client, email):
    r = client.post('/api/auth/register', json={'email': email, 'password': 'senha-longa-de-teste',
                                                'organization': 'Organização ' + email})
    assert r.status_code == 201, r.text
    return {'Authorization': 'Bearer ' + r.json()['access_token']}


def company(client, headers):
    r = client.post('/api/companies', headers=headers, json={'name': 'Empresa teste', 'cnpj': CNPJ})
    assert r.status_code == 201, r.text
    return r.json()['id']


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv('PLATFORM_ALLOW_PUBLIC_REGISTRATION', '1')
    source = FakeSource()
    app = create_app('sqlite://', provider=provider, process_source=source)
    with TestClient(app) as client:
        headers = register(client, 'dossie@exemplo.test')
        yield app, client, headers, company(client, headers), source


def populate(client, headers, company_id):
    assert client.post(f'/api/companies/{company_id}/reports', headers=headers).status_code == 201
    r = client.post(f'/api/companies/{company_id}/dre', headers=headers,
                    json={'reference': 'DRE contábil', 'periods': [period(2025), period(2024)]})
    assert r.status_code == 201, r.text
    r = client.post(f'/api/companies/{company_id}/documents', params={'filename': 'ato.pdf'}, headers=headers,
                    content=pdf())
    assert r.status_code == 201, r.text
    r = client.post(f'/api/companies/{company_id}/processes/lookups', headers=headers,
                    json={'process_number': PROCESS})
    assert r.status_code in (200, 201), r.text
    csv = aml.CLIENT_TEMPLATE + f'C9;PJ;Empresa teste;{CNPJ};50000,00;medio;nao;;\n'
    assert client.post('/api/aml/import/clients', headers=headers, json={'csv': csv}).status_code == 201


def test_consolidated_dossier_integrity_sources_and_export(env):
    app, client, headers, company_id, _ = env
    populate(client, headers, company_id)

    r = client.post(f'/api/companies/{company_id}/dossier', headers=headers)
    assert r.status_code == 201, r.text
    body = r.json()
    dossier = body['dossier']
    assert body['sha256'] == hashlib.sha256(canonical(dossier).encode()).hexdigest()

    assert dossier['company']['cnpj'] == CNPJ and dossier['generated_by'] == 'dossie@exemplo.test'
    assert dossier['integrity']['status'] == 'ok' and dossier['integrity']['failures'] == []
    sections = dossier['sections']
    for key in ('cadastral', 'dre', 'documents', 'processes'):
        assert sections[key]['count'] == 1, key
        item = sections[key]['items'][0]
        assert item['integrity'] == 'ok' and len(item['sha256']) == 64 and item['created_at']
        assert item['created_by'] == 'dossie@exemplo.test'
    assert sections['documents']['items'][0]['sha256'] == hashlib.sha256(pdf()).hexdigest()
    assert sections['dre']['items'][0]['findings'] or sections['dre']['items'][0]['limitations']
    assert sections['cadastral']['items'][0]['summary']['source_url'].endswith(CNPJ)
    assert dossier['limitations'] and dossier['totals']['records'] == 4

    sources = {s['key']: s for s in dossier['sources']}
    assert sources['cadastral']['status'] == 'consultada'
    assert sources['datajud']['status'] == 'consultada' and sources['datajud']['processes'] == 1
    assert sources['pgfn']['status'] == 'indisponivel'  # base de dados abertos não carregada
    for key in ('mediador', 'cjpg', 'jusbr', 'censec'):
        assert sources[key]['status'] == 'requer_acesso_autorizado' and sources[key]['last_checked_at'] is None
        assert sources[key]['url'].startswith('https://')
    assert dossier['pld_ft']['linked_clients'] == ['C9']

    # Reabertura, download e conferência do arquivo exportado.
    again = client.get(f'/api/dossiers/{dossier["id"]}', headers=headers).json()
    assert again == body
    download = client.get(f'/api/dossiers/{dossier["id"]}?download=1', headers=headers)
    assert 'attachment' in download.headers['content-disposition']
    assert hashlib.sha256(download.content).hexdigest() == body['sha256'] == download.headers['x-content-sha256']
    check = client.post('/api/dossiers/verify', headers=headers, json=json.loads(download.content)).json()
    assert check['match'] is True
    altered = json.loads(download.content) | {'organization': 'Alterada'}
    assert client.post('/api/dossiers/verify', headers=headers, json=altered).json()['match'] is False

    history = client.get(f'/api/companies/{company_id}/dossiers', headers=headers).json()
    assert [h['sha256'] for h in history] == [body['sha256']]
    assert any(e['action'] == 'dossier_exported' for e in client.get('/api/audit', headers=headers).json())


def test_tampered_record_and_tampered_export_are_reported(env):
    app, client, headers, company_id, _ = env
    populate(client, headers, company_id)
    with app.state.engine.begin() as c:
        c.execute(update(db.dre_reports).values(input_json='{"adulterado":true}'))
    dossier = client.post(f'/api/companies/{company_id}/dossier', headers=headers).json()['dossier']
    assert dossier['integrity']['status'] == 'falhou'
    assert [f['section'] for f in dossier['integrity']['failures']] == ['dre']
    assert dossier['sections']['dre']['items'][0]['integrity'] == 'falhou'

    with app.state.engine.begin() as c:
        c.execute(update(dossier_exports).values(content_json='{}'))
    assert client.get(f'/api/dossiers/{dossier["id"]}', headers=headers).status_code == 409


def test_other_organization_cannot_generate_read_or_verify(env):
    app, client, headers, company_id, _ = env
    body = client.post(f'/api/companies/{company_id}/dossier', headers=headers).json()
    other = register(client, 'outra@exemplo.test')
    assert client.post(f'/api/companies/{company_id}/dossier', headers=other).status_code == 404
    assert client.get(f'/api/companies/{company_id}/dossiers', headers=other).status_code == 404
    assert client.get(f'/api/dossiers/{body["dossier"]["id"]}', headers=other).status_code == 404
    assert client.post('/api/dossiers/verify', headers=other, json=body['dossier']).status_code == 404
    assert client.post(f'/api/companies/{company_id}/dossier').status_code in (401, 403)

    # Cliente PLD/FT de outra organização com o mesmo CNPJ não aparece no dossiê.
    csv = aml.CLIENT_TEMPLATE + f'X1;PJ;Empresa teste;{CNPJ};1000,00;baixo;nao;;\n'
    client.post('/api/aml/import/clients', headers=other, json={'csv': csv})
    dossier = client.post(f'/api/companies/{company_id}/dossier', headers=headers).json()['dossier']
    assert dossier['pld_ft']['linked_clients'] == []


def test_unavailable_sources_are_explicit(monkeypatch):
    monkeypatch.setenv('PLATFORM_ALLOW_PUBLIC_REGISTRATION', '1')
    source = FakeSource()
    source.error = TimeoutError('sem resposta')
    with TestClient(create_app('sqlite://', provider=failing_provider, process_source=source)) as client:
        headers = register(client, 'falha@exemplo.test')
        company_id = company(client, headers)
        empty = client.post(f'/api/companies/{company_id}/dossier', headers=headers).json()['dossier']
        statuses = {s['key']: s['status'] for s in empty['sources']}
        assert statuses['cadastral'] == 'nao_consultada' and statuses['datajud'] == 'nao_consultada'
        assert empty['totals']['records'] == 0 and empty['integrity']['status'] == 'ok'

        assert client.post(f'/api/companies/{company_id}/reports', headers=headers).status_code == 502
        client.post(f'/api/companies/{company_id}/processes/lookups', headers=headers,
                    json={'process_number': PROCESS})
        dossier = client.post(f'/api/companies/{company_id}/dossier', headers=headers).json()['dossier']
        sources = {s['key']: s for s in dossier['sources']}
        assert sources['cadastral']['status'] == 'indisponivel'
        assert sources['datajud']['status'] == 'parcial' and PROCESS in sources['datajud']['note']
