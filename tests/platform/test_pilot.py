import hashlib
import json
import time
import unittest
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import select

from src.platform.app import create_app
from src.platform import storage as db
from src.platform.domain import assess, normalize_cnpj
from src.platform.provider import ProviderError, query_company

CNPJ = '00000000000191'


async def source(cnpj):
    return {'cnpj': cnpj, 'razao_social': 'Empresa de teste', 'situacao_cadastral': 2}


class PilotTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app('sqlite://', provider=source)
        self.client = TestClient(self.app)
        self.client.__enter__()
        self.headers = self.register('analista@example.test')

    def tearDown(self):
        self.client.__exit__(None, None, None)

    def register(self, email):
        r = self.client.post('/api/auth/register', json={
            'email': email, 'password': 'senha-longa-de-teste', 'organization': 'Organização teste'})
        self.assertEqual(r.status_code, 201, r.text)
        return {'Authorization': 'Bearer ' + r.json()['access_token']}

    def company(self, headers=None):
        r = self.client.post('/api/companies', headers=headers or self.headers,
                             json={'name': 'Empresa teste', 'cnpj': CNPJ})
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()['id']

    def test_complete_flow_and_append_only_review(self):
        company = self.company()
        r = self.client.post(f'/api/companies/{company}/reports', headers=self.headers)
        self.assertEqual(r.status_code, 201, r.text)
        report = r.json()
        evidence = json.dumps(report['evidence'], ensure_ascii=False, sort_keys=True, separators=(',', ':'))
        self.assertEqual(report['evidence_sha256'], hashlib.sha256(evidence.encode()).hexdigest())
        path = '/api/reports/' + report['id']
        for decision in ['request_information', 'approve']:
            r = self.client.post(path + '/reviews', headers=self.headers,
                json={'decision': decision, 'rationale': 'Documentação examinada pelo analista.'})
            self.assertEqual(r.status_code, 201, r.text)
        result = self.client.get(path, headers=self.headers).json()
        self.assertEqual(len(result['reviews']), 2)
        self.assertEqual(result['evidence'], report['evidence'])
        events = self.client.get('/api/audit', headers=self.headers).json()
        self.assertEqual(sum(e['action'] == 'review_recorded' for e in events), 2)
        self.assertEqual(self.client.delete(path, headers=self.headers).status_code, 405)

    def test_other_organization_cannot_read_consult_or_review(self):
        company = self.company()
        report = self.client.post(f'/api/companies/{company}/reports', headers=self.headers).json()
        other = self.register('outro@example.test')
        self.assertEqual(self.client.get('/api/companies', headers=other).json(), [])
        for method, path, body in [
            ('GET', f'/api/companies/{company}/reports', None),
            ('POST', f'/api/companies/{company}/reports', None),
            ('GET', '/api/reports/' + report['id'], None),
            ('POST', '/api/reports/' + report['id'] + '/reviews',
             {'decision': 'approve', 'rationale': 'Tentativa de acesso indevido.'}),
        ]:
            r = self.client.request(method, path, headers=other, json=body)
            self.assertEqual(r.status_code, 404, r.text)
        self.company(other)  # O mesmo CNPJ pode pertencer a carteiras distintas.
        self.assertTrue(all(e['tenant_id'] != report['tenant_id'] for e in
                            self.client.get('/api/audit', headers=other).json()))

    def test_validation_authentication_and_logout(self):
        self.assertIn(self.client.get('/api/companies').status_code, (401, 403))
        self.assertEqual(self.client.post('/api/companies', headers=self.headers,
            json={'name': 'Inválida', 'cnpj': '11111111111111'}).status_code, 422)
        self.company()
        self.assertEqual(self.client.post('/api/companies', headers=self.headers,
            json={'name': 'Duplicada', 'cnpj': CNPJ}).status_code, 409)
        self.assertEqual(self.client.post('/api/auth/login', json={
            'email': 'analista@example.test', 'password': 'senha-incorreta-longa'}).status_code, 401)
        self.assertEqual(self.client.post('/api/auth/login', json={
            'email': 'analista@example.test', 'password': 'senha-longa-de-teste'}).status_code, 200)
        self.assertEqual(self.client.post('/api/auth/logout', headers=self.headers).status_code, 204)
        self.assertEqual(self.client.get('/api/companies', headers=self.headers).status_code, 401)

    def test_expired_token(self):
        with self.app.state.engine.begin() as connection:
            connection.execute(db.sessions.update().values(expires_at=int(time.time()) - 1))
        self.assertEqual(self.client.get('/api/companies', headers=self.headers).status_code, 401)

    def test_registration_cannot_choose_another_tenant(self):
        with self.app.state.engine.connect() as connection:
            tenant = connection.execute(select(db.users.c.tenant_id)).scalar_one()
        r = self.client.post('/api/auth/register', json={
            'email': 'ataque@example.test', 'password': 'senha-longa-de-teste',
            'organization': 'Outra organização', 'tenant_id': tenant, 'is_superuser': True})
        self.assertEqual(r.status_code, 201)
        with self.app.state.engine.connect() as connection:
            actual = connection.execute(select(db.users.c.tenant_id).where(
                db.users.c.email == 'ataque@example.test')).scalar_one()
        self.assertNotEqual(actual, tenant)

    def test_provider_failure_does_not_create_report(self):
        async def unavailable(cnpj):
            raise ProviderError('Fonte indisponível', 503)
        app = create_app('sqlite://', provider=unavailable)
        with TestClient(app) as client:
            token = client.post('/api/auth/register', json={
                'email': 'test@example.test', 'password': 'senha-longa-de-teste',
                'organization': 'Teste'}).json()['access_token']
            headers = {'Authorization': 'Bearer ' + token}
            company = client.post('/api/companies', headers=headers,
                json={'name': 'Empresa', 'cnpj': CNPJ}).json()['id']
            self.assertEqual(client.post(f'/api/companies/{company}/reports', headers=headers).status_code, 503)
            self.assertEqual(client.get(f'/api/companies/{company}/reports', headers=headers).json(), [])
            self.assertEqual(client.get('/api/audit', headers=headers).json()[0]['action'], 'consultation_failed')

    def test_ui_and_scope(self):
        r = self.client.get('/')
        self.assertEqual(r.status_code, 200)
        self.assertIn('Cadastrar empresa', r.text)
        paths = self.client.get('/openapi.json').json()['paths']
        self.assertFalse(any('/screening' in p or '/forensic' in p for p in paths))
        self.assertEqual(r.headers['cache-control'], 'no-store')


class DomainTests(unittest.TestCase):
    def test_risk_is_explicit_and_incomplete_is_not_safe(self):
        self.assertEqual(assess({})['level'], 'inconclusivo')
        self.assertEqual(assess({'situacao_cadastral': 8})['level'], 'atenção')
        self.assertEqual(assess({'situacao_cadastral': 2})['level'], 'sem alerta cadastral')
        self.assertEqual(normalize_cnpj('00.000.000/0001-91'), CNPJ)
        with self.assertRaises(ValueError):
            normalize_cnpj('00000000000190')


class ProviderTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_adapter_validates_payload_and_handles_failure(self):
        real_client = httpx.AsyncClient
        for status, payload, expected in [
            (200, {'cnpj': CNPJ, 'razao_social': 'Teste'}, None),
            (200, {'cnpj': '11111111111111', 'razao_social': 'Teste'}, 502),
            (200, {'cnpj': CNPJ}, 502), (404, {}, 404), (429, {}, 503), (500, {}, 502),
        ]:
            transport = httpx.MockTransport(lambda request: httpx.Response(status, json=payload))
            with patch('src.platform.provider.httpx.AsyncClient',
                       side_effect=lambda **kw: real_client(transport=transport, **kw)):
                if expected:
                    with self.assertRaises(ProviderError) as caught:
                        await query_company(CNPJ)
                    self.assertEqual(caught.exception.status, expected)
                else:
                    self.assertEqual((await query_company(CNPJ))['cnpj'], CNPJ)


if __name__ == '__main__':
    unittest.main()
