"""Perfis (administrador, analista, leitura), equipe da organização, sessões e migração de bancos antigos."""
import sqlite3

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from src.platform.app import create_app
from src.platform.users import VIEWER_WRITES

PASSWORD = 'senha-longa-de-teste'
CNPJ = '00000000000191'


async def provider(cnpj):
    return {'cnpj': cnpj, 'razao_social': 'Empresa de teste', 'situacao_cadastral': 2}


def bearer(token):
    return {'Authorization': 'Bearer ' + token}


def login(client, email, password=PASSWORD):
    r = client.post('/api/auth/login', json={'email': email, 'password': password})
    assert r.status_code == 200, r.text
    return bearer(r.json()['access_token'])


@pytest.fixture
def org(monkeypatch):
    monkeypatch.setenv('PLATFORM_ALLOW_PUBLIC_REGISTRATION', '1')
    with TestClient(create_app('sqlite://', provider=provider)) as client:
        r = client.post('/api/auth/register', json={'email': 'admin@exemplo.test', 'password': PASSWORD,
                                                    'organization': 'Org A'})
        admin = bearer(r.json()['access_token'])
        for email, role in (('analista@exemplo.test', 'analyst'), ('leitor@exemplo.test', 'viewer')):
            r = client.post('/api/users', headers=admin, json={'email': email, 'password': PASSWORD, 'role': role})
            assert r.status_code == 201, r.text
            assert r.json()['role'] == role and 'password_hash' not in r.json() and 'salt' not in r.json()
        yield client, admin, login(client, 'analista@exemplo.test'), login(client, 'leitor@exemplo.test')


def test_registration_makes_admin_and_team_is_listed(org):
    client, admin, analyst, viewer = org
    assert client.get('/api/auth/me', headers=admin).json()['role'] == 'admin'
    assert client.get('/api/auth/me', headers=viewer).json() | {'id': None} == {
        'id': None, 'email': 'leitor@exemplo.test', 'role': 'viewer', 'role_label': 'Leitura', 'active': True,
        'organization': 'Org A'}
    team = client.get('/api/users', headers=admin).json()
    assert [(u['email'], u['role']) for u in team] == [
        ('admin@exemplo.test', 'admin'), ('analista@exemplo.test', 'analyst'), ('leitor@exemplo.test', 'viewer')]
    assert client.post('/api/users', headers=admin, json={'email': 'leitor@exemplo.test', 'password': PASSWORD,
                                                          'role': 'viewer'}).status_code == 409
    assert client.post('/api/users', headers=admin, json={'email': 'x@exemplo.test', 'password': PASSWORD,
                                                          'role': 'superuser'}).status_code == 422


def test_only_admin_manages_team(org):
    client, admin, analyst, viewer = org
    for headers in (analyst, viewer):
        assert client.get('/api/users', headers=headers).status_code == 403
        assert client.post('/api/users', headers=headers, json={'email': 'novo@exemplo.test', 'password': PASSWORD,
                                                                'role': 'admin'}).status_code == 403
    user_id = client.get('/api/auth/me', headers=viewer).json()['id']
    assert client.patch(f'/api/users/{user_id}', headers=analyst, json={'role': 'admin'}).status_code == 403
    assert client.patch(f'/api/users/{user_id}', headers=viewer, json={'role': 'admin'}).status_code == 403


def test_analyst_works_but_does_not_manage_integration_keys(org):
    client, admin, analyst, viewer = org
    company = client.post('/api/companies', headers=analyst, json={'name': 'Empresa', 'cnpj': CNPJ})
    assert company.status_code == 201
    assert client.post(f'/api/companies/{company.json()["id"]}/reports', headers=analyst).status_code == 201
    assert client.post('/api/aml/api-keys', headers=analyst, json={'name': 'Sistema'}).status_code == 403
    key = client.post('/api/aml/api-keys', headers=admin, json={'name': 'Sistema'}).json()
    assert client.get('/api/aml/api-keys', headers=analyst).status_code == 200
    assert client.post(f'/api/aml/api-keys/{key["id"]}/revoke', headers=analyst).status_code == 403


def test_viewer_reads_exports_and_dossier_but_cannot_write(org):
    client, admin, analyst, viewer = org
    company_id = client.post('/api/companies', headers=analyst, json={'name': 'Empresa', 'cnpj': CNPJ}).json()['id']
    report = client.post(f'/api/companies/{company_id}/reports', headers=analyst).json()
    assert client.get('/api/companies', headers=viewer).json()[0]['id'] == company_id
    assert client.get(f'/api/reports/{report["id"]}', headers=viewer).status_code == 200
    assert client.post('/api/companies', headers=viewer, json={'name': 'Outra', 'cnpj': '27977293000118'}).status_code == 403
    assert client.post(f'/api/companies/{company_id}/reports', headers=viewer).status_code == 403
    assert client.post(f'/api/reports/{report["id"]}/reviews', headers=viewer,
                       json={'decision': 'approve', 'rationale': 'Tentativa do perfil de leitura.'}).status_code == 403
    dossier = client.post(f'/api/companies/{company_id}/dossier', headers=viewer)
    assert dossier.status_code == 201
    assert client.post('/api/dossiers/verify', headers=viewer, json=dossier.json()['dossier']).json()['match']
    assert client.post('/api/auth/logout', headers=viewer).status_code == 204


def test_every_write_route_is_closed_to_viewer(org):
    """Varre as rotas registradas: nenhuma escrita nova escapa da regra por esquecimento."""
    client, admin, analyst, viewer = org
    open_routes = VIEWER_WRITES | {'/api/auth/login', '/api/auth/register'}
    checked = 0
    for route in client.app.routes:
        if not isinstance(route, APIRoute) or route.path.startswith('/api/integration/'):
            continue  # integração usa chave de API própria, não sessão de usuário
        for method in route.methods - {'GET', 'HEAD', 'OPTIONS'}:
            if route.path in open_routes:
                continue
            path = route.path
            for param in route.param_convertors:
                path = path.replace('{' + param + '}', 'inexistente')
            r = client.request(method, path, headers=viewer, json={})
            assert r.status_code == 403, (method, route.path, r.status_code)
            checked += 1
    assert checked > 40


def test_deactivation_and_role_change_take_effect_immediately(org):
    client, admin, analyst, viewer = org
    analyst_id = client.get('/api/auth/me', headers=analyst).json()['id']
    r = client.patch(f'/api/users/{analyst_id}', headers=admin, json={'role': 'viewer'})
    assert r.status_code == 200 and r.json()['role'] == 'viewer'
    assert client.get('/api/auth/me', headers=analyst).status_code == 401  # sessão revogada
    analyst = login(client, 'analista@exemplo.test')
    assert client.post('/api/companies', headers=analyst, json={'name': 'E', 'cnpj': CNPJ}).status_code == 403

    assert client.patch(f'/api/users/{analyst_id}', headers=admin, json={'active': False}).json()['active'] is False
    assert client.get('/api/auth/me', headers=analyst).status_code == 401
    r = client.post('/api/auth/login', json={'email': 'analista@exemplo.test', 'password': PASSWORD})
    assert r.status_code == 403 and 'desativada' in r.json()['detail']
    client.patch(f'/api/users/{analyst_id}', headers=admin, json={'active': True})
    login(client, 'analista@exemplo.test')
    events = [e['action'] for e in client.get('/api/audit', headers=admin).json()]
    assert 'user_role_changed:viewer' in events and 'user_active_changed:0' in events


def test_organization_keeps_one_active_admin(org):
    client, admin, analyst, viewer = org
    admin_id = client.get('/api/auth/me', headers=admin).json()['id']
    assert client.patch(f'/api/users/{admin_id}', headers=admin, json={'role': 'analyst'}).status_code == 409
    assert client.patch(f'/api/users/{admin_id}', headers=admin, json={'active': False}).status_code == 409
    analyst_id = client.get('/api/auth/me', headers=analyst).json()['id']
    client.patch(f'/api/users/{analyst_id}', headers=admin, json={'role': 'admin'})
    assert client.patch(f'/api/users/{admin_id}', headers=admin, json={'role': 'analyst'}).status_code == 200


def test_other_organization_cannot_see_or_change_team(org, monkeypatch):
    client, admin, analyst, viewer = org
    other = bearer(client.post('/api/auth/register', json={'email': 'b@exemplo.test', 'password': PASSWORD,
                                                           'organization': 'Org B'}).json()['access_token'])
    assert [u['email'] for u in client.get('/api/users', headers=other).json()] == ['b@exemplo.test']
    analyst_id = client.get('/api/auth/me', headers=analyst).json()['id']
    assert client.patch(f'/api/users/{analyst_id}', headers=other, json={'active': False}).status_code == 404
    assert client.get('/api/auth/me', headers=analyst).status_code == 200


def test_password_change_revokes_other_sessions(org):
    client, admin, analyst, viewer = org
    second = login(client, 'leitor@exemplo.test')
    assert client.post('/api/auth/password', headers=viewer, json={
        'current_password': 'errada-errada', 'new_password': 'nova-senha-longa-1'}).status_code == 403
    assert client.post('/api/auth/password', headers=viewer, json={
        'current_password': PASSWORD, 'new_password': 'nova-senha-longa-1'}).status_code == 204
    assert client.get('/api/auth/me', headers=viewer).status_code == 200
    assert client.get('/api/auth/me', headers=second).status_code == 401
    assert client.post('/api/auth/login', json={'email': 'leitor@exemplo.test', 'password': PASSWORD}).status_code == 401
    login(client, 'leitor@exemplo.test', 'nova-senha-longa-1')


def test_database_from_before_roles_is_upgraded(tmp_path):
    path = tmp_path / 'antigo.db'
    from src.platform.domain import password_hash
    with sqlite3.connect(path) as c:
        c.execute('CREATE TABLE pilot_users (id VARCHAR PRIMARY KEY, tenant_id VARCHAR NOT NULL, '
                  'organization VARCHAR NOT NULL, email VARCHAR UNIQUE NOT NULL, salt VARCHAR NOT NULL, '
                  'password_hash VARCHAR NOT NULL)')
        c.execute('INSERT INTO pilot_users VALUES (?,?,?,?,?,?)', ('u1', 't1', 'Org antiga', 'antigo@exemplo.test',
                                                                   'a' * 32, password_hash(PASSWORD, 'a' * 32)))
    with TestClient(create_app('sqlite:///' + str(path))) as client:
        headers = login(client, 'antigo@exemplo.test')
        me = client.get('/api/auth/me', headers=headers).json()
        assert me['role'] == 'admin' and me['active'] is True and me['organization'] == 'Org antiga'
    with TestClient(create_app('sqlite:///' + str(path))) as client:  # segunda inicialização não repete a migração
        login(client, 'antigo@exemplo.test')


class Clock:
    def __init__(self):
        self.now = 1_800_000_000

    def __call__(self):
        return self.now


def test_login_failures_lock_account_then_expire(org):
    client, admin, analyst, viewer = org
    clock = client.app.state.login_limiter.clock = Clock()
    wrong = {'email': 'analista@exemplo.test', 'password': 'senha-errada-123'}
    for _ in range(5):
        assert client.post('/api/auth/login', json=wrong).status_code == 401
    blocked = client.post('/api/auth/login', json={'email': 'analista@exemplo.test', 'password': PASSWORD})
    assert blocked.status_code == 429 and blocked.headers['retry-after'] == '900'
    # Outra conta do mesmo endereço continua entrando.
    login(client, 'leitor@exemplo.test')
    clock.now += 600
    assert client.post('/api/auth/login', json=wrong).headers['retry-after'] == '300'
    clock.now += 301
    login(client, 'analista@exemplo.test')


def test_unknown_account_and_case_variants_count_together(org):
    client, *_ = org
    client.app.state.login_limiter.clock = Clock()
    for email in ('ninguem@exemplo.test', 'NINGUEM@exemplo.test', ' ninguem@exemplo.test '):
        client.post('/api/auth/login', json={'email': email, 'password': 'senha-errada-123'})
    client.post('/api/auth/login', json={'email': 'ninguem@exemplo.test', 'password': 'senha-errada-123'})
    client.post('/api/auth/login', json={'email': 'ninguem@exemplo.test', 'password': 'senha-errada-123'})
    assert client.post('/api/auth/login', json={'email': 'ninguem@exemplo.test',
                                                'password': 'senha-errada-123'}).status_code == 429


def test_success_resets_account_failures(org):
    client, *_ = org
    client.app.state.login_limiter.clock = Clock()
    wrong = {'email': 'analista@exemplo.test', 'password': 'senha-errada-123'}
    for _ in range(4):
        client.post('/api/auth/login', json=wrong)
    login(client, 'analista@exemplo.test')
    for _ in range(4):
        assert client.post('/api/auth/login', json=wrong).status_code == 401


def test_address_limit_across_accounts(org, monkeypatch):
    client, *_ = org
    limiter = client.app.state.login_limiter
    limiter.clock = Clock()
    monkeypatch.setattr(limiter, 'per_address', 3)
    for i in range(3):
        client.post('/api/auth/login', json={'email': f'x{i}@exemplo.test', 'password': 'senha-errada-123'})
    assert client.post('/api/auth/login', json={'email': 'leitor@exemplo.test', 'password': PASSWORD}).status_code == 429


def test_wrong_current_password_counts_toward_limit(org):
    client, admin, analyst, viewer = org
    client.app.state.login_limiter.clock = Clock()
    for _ in range(5):
        assert client.post('/api/auth/password', headers=viewer, json={
            'current_password': 'senha-errada-123', 'new_password': 'nova-senha-longa-1'}).status_code == 403
    assert client.post('/api/auth/password', headers=viewer, json={
        'current_password': PASSWORD, 'new_password': 'nova-senha-longa-1'}).status_code == 429
    assert client.post('/api/auth/login', json={'email': 'leitor@exemplo.test', 'password': PASSWORD}).status_code == 429
