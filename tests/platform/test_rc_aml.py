from datetime import date
from fastapi.testclient import TestClient
from src.platform.app import create_app


def test_monitoring_key_isolation_and_draft():
    with TestClient(create_app('sqlite://')) as client:
        def register(name):
            response = client.post('/api/auth/register', json={
                'organization': name, 'email': name+'@example.test', 'password': 'isolated-test-only-1'})
            assert response.status_code == 201
            return {'Authorization': 'Bearer '+response.json()['access_token']}

        admin, other = register('orgone'), register('orgtwo')
        key = client.post('/api/aml/api-keys', headers=admin, json={'name': 'Teste local'}).json()
        auth = {'X-API-Key': key['api_key']}
        customers = {'clients': [dict(external_id='C1', name='Teste local', kind='company',
                                      document='00000000000191')]}
        url = '/api/integration/v1/'
        assert client.post(url+'clients', headers=auth, json=customers).status_code == 201
        operation = dict(external_id='T1', client_external_id='C1', kind='deposit',
                         amount='950000', occurred_on=date.today().isoformat(), channel='cash')
        res = client.post(url+'operations', headers=auth, json={'operations': [operation]})
        assert res.status_code == 201, res.text
        assert client.post('/api/aml/monitoring/run', headers=admin).status_code == 200
        alerts = client.get('/api/aml/alerts', headers=admin).json()
        assert alerts and not client.get('/api/aml/alerts', headers=other).json()
        case = client.post('/api/aml/cases', headers=admin, json={'alert_ids': [alerts[0]['id']]})
        assert case.status_code == 201, case.text
        draft = '/api/aml/cases/'+case.json()['id']+'/communication.txt'
        assert client.get(draft, headers=other).status_code == 404
        response = client.get(draft, headers=admin)
        assert response.status_code == 200 and 'Teste local' in response.text
        assert client.post('/api/aml/api-keys/'+key['id']+'/revoke', headers=admin).is_success
        assert client.post(url+'clients', headers=auth, json=customers).status_code == 401

        def triage(headers):
            company = client.post('/api/companies',headers=headers,json=dict(
                name='Teste local',cnpj='00000000000191')).json()
            report = client.post('/api/companies/'+company['id']+'/antifraud',headers=headers,json={
                'contract':dict(purpose='Fornecimento fictício',value='120000',start='2026-01-01',end='2026-12-31')}).json()
            return client.get('/api/antifraud/'+report['id'],headers=headers).json()['investigation_plan']
        assert not triage(other)['alerts']
        linked = triage(admin)['alerts']
        assert any(a['case_id']==case.json()['id'] for a in linked)
