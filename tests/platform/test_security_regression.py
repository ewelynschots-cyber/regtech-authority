"""Regressão de segurança da 1.0 na plataforma integrada (equivalente ao teste da candidata Flask).

Varre as rotas registradas para que rotas novas não escapem por esquecimento. A adulteração de
registros gravados é coberta nos testes de cada módulo e do dossiê.
"""
import uuid

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from src.platform.app import create_app
from src.platform.limits import RequestSizeLimit

PUBLIC = {'/api/auth/login', '/api/auth/register', '/health'}
PASSWORD = 'senha-longa-de-teste'


@pytest.fixture
def client():
    with TestClient(create_app('sqlite://')) as test_client:
        yield test_client


def session(client, email):
    r = client.post('/api/auth/register', json={'email': email, 'password': PASSWORD, 'organization': email})
    assert r.status_code == 201, r.text
    return {'Authorization': 'Bearer ' + r.json()['access_token']}


def api_routes(app):
    for route in app.routes:
        if isinstance(route, APIRoute) and route.path.startswith('/api/'):
            path = route.path
            for param in route.param_convertors:
                path = path.replace('{' + param + '}', str(uuid.uuid4()))
            for method in sorted(route.methods - {'HEAD', 'OPTIONS'}):
                yield method, route.path, path


def test_no_scheduler_endpoint_over_http(client):
    """Reconsultas rodam por cron no servidor (scripts/run_process_rechecks.py), não por HTTP."""
    assert not [r.path for r in client.app.routes if 'run-due' in getattr(r, 'path', '') or 'automation' in getattr(r, 'path', '')]
    assert client.post('/api/automation/run-due').status_code in (404, 405)


def test_every_api_route_requires_credentials(client):
    checked = 0
    for method, template, path in api_routes(client.app):
        if template in PUBLIC:
            continue
        for headers in ({}, {'Authorization': 'Bearer token-invalido'}, {'X-API-Key': 'chave-invalida'}):
            r = client.request(method, path, headers=headers, json={})
            assert r.status_code in (401, 403), (method, template, headers, r.status_code)
        checked += 1
    assert checked > 90


def test_unknown_or_foreign_ids_never_succeed_or_crash(client):
    headers = session(client, 'a@exemplo.test')
    checked = 0
    for method, template, path in api_routes(client.app):
        if method != 'GET' or '{' not in template:
            continue
        r = client.get(path, headers=headers)
        assert r.status_code in (404, 422), (template, r.status_code, r.text[:200])
        checked += 1
    assert checked > 25


def test_security_headers_on_success_and_error(client):
    headers = session(client, 'b@exemplo.test')
    for r in (client.get('/api/companies', headers=headers), client.get('/api/companies'),
              client.get(f'/api/reports/{uuid.uuid4()}', headers=headers), client.get('/')):
        assert r.headers['cache-control'] == 'no-store'
        assert r.headers['x-content-type-options'] == 'nosniff'
        assert r.headers['x-frame-options'] == 'DENY'
        assert r.headers['referrer-policy'] == 'no-referrer'


def test_request_body_limit_declared_and_streamed(client, monkeypatch):
    headers = session(client, 'c@exemplo.test')
    big = b'{"id":"' + b'x' * (21 * 1024 * 1024) + b'"}'
    r = client.post('/api/dossiers/verify', headers=headers | {'Content-Type': 'application/json'}, content=big)
    assert r.status_code == 413 and r.headers['cache-control'] == 'no-store'

    def chunks():
        for _ in range(22):
            yield b'x' * (1024 * 1024)
    r = client.post('/api/dossiers/verify', headers=headers | {'Content-Type': 'application/json'}, content=chunks())
    assert r.status_code == 413
    # Abaixo do limite, a rota responde normalmente.
    assert client.post('/api/dossiers/verify', headers=headers, json={'id': 'inexistente'}).status_code == 404


def test_body_limit_is_configurable(monkeypatch):
    monkeypatch.setenv('PLATFORM_MAX_REQUEST_BYTES', '2048')
    with TestClient(create_app('sqlite://')) as client:
        r = client.post('/api/auth/login', json={'email': 'a@exemplo.test', 'password': 'x' * 4000})
        assert r.status_code == 413
    monkeypatch.setenv('PLATFORM_MAX_REQUEST_BYTES', '10')
    with pytest.raises(RuntimeError):
        RequestSizeLimit(None)


def test_public_registration_is_off_by_default(monkeypatch):
    monkeypatch.delenv('PLATFORM_ALLOW_PUBLIC_REGISTRATION', raising=False)
    with TestClient(create_app('sqlite://')) as client:
        r = client.post('/api/auth/register', json={'email': 'z@exemplo.test', 'password': PASSWORD,
                                                    'organization': 'Org Z'})
        assert r.status_code == 403
