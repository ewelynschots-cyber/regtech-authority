import hashlib
import json
import unittest
from pydantic import ValidationError
from fastapi.testclient import TestClient
from src.platform.app import create_app
from src.platform.capital import CapitalInput, analyze_capital
from test_dre import period


def data():
    return {'title':'Capital — dados fictícios','records':[
        {'effective_date':'2025-01-01','capital':'10000','reference':'Ato inicial, p. 1','excerpt':'Capital social de dez mil reais.'},
        {'effective_date':'2025-02-01','capital':'500000','reference':'Alteração 1, p. 2','excerpt':'Capital elevado para quinhentos mil reais.'}]}

class CapitalRulesTests(unittest.TestCase):
    def test_rapid_increase_and_missing_support(self):
        result=analyze_capital(CapitalInput(**data()))
        self.assertEqual(result['changes'][0]['growth_percent'],'4900.00')
        self.assertEqual(result['changes'][0]['difference'],'490000.00')
        self.assertEqual(result['changes'][0]['days'],31)
        self.assertEqual([a['code'] for a in result['alerts']],['rapid_increase','origin_not_supported'])
        self.assertEqual(result['changes'][0]['evidence_indices'],[0,1])
        self.assertIsNone(result['dre_context'])

    def test_thresholds_zero_reduction_and_profits(self):
        d=data();d['records'][0]['capital']='0'
        self.assertIsNone(analyze_capital(CapitalInput(**d))['changes'][0]['growth_percent'])
        d=data();d['maximum_days']=30;d['records'][1].update(origin='profits',origin_reference='DMPL e deliberação, páginas 2–3')
        self.assertEqual(analyze_capital(CapitalInput(**d))['alerts'],[])
        d['maximum_days']=31;d['minimum_increase']='490000';d['minimum_percent']='4900'
        self.assertEqual(analyze_capital(CapitalInput(**d))['alerts'][0]['code'],'rapid_increase')
        d['minimum_percent']='4900.01'
        self.assertEqual(analyze_capital(CapitalInput(**d))['alerts'],[])
        d['records'][1]['capital']='1000'
        self.assertEqual(analyze_capital(CapitalInput(**d))['alerts'],[])

    def test_invalid_and_order(self):
        d=data();d['records'].reverse()
        self.assertEqual(str(CapitalInput(**d).records[0].effective_date),'2025-01-01')
        for changes in [{'capital':'-1'},{'capital':'NaN'},{'reference':'   '},{'excerpt':'          '},{'effective_date':'2999-01-01'},{'effective_date':'2025-01-01'}]:
            d=data();d['records'][1].update(changes)
            with self.subTest(changes=changes),self.assertRaises(ValidationError): CapitalInput(**d)

class CapitalApiTests(unittest.TestCase):
    def setUp(self):
        self.client=TestClient(create_app('sqlite://'));self.client.__enter__()
        self.headers=self.register('one@example.test');self.other=self.register('two@example.test')
        self.company=self.company_for(self.headers,'00000000000191')
        self.path='/api/companies/'+self.company+'/capital'
    def tearDown(self): self.client.__exit__(None,None,None)
    def register(self,email):
        r=self.client.post('/api/auth/register',json={'email':email,'password':'senha-longa-teste-capital','organization':'Teste'})
        return {'Authorization':'Bearer '+r.json()['access_token']}
    def company_for(self,headers,cnpj):
        return self.client.post('/api/companies',headers=headers,json={'name':'Empresa teste','cnpj':cnpj}).json()['id']
    def dre(self,company,headers):
        return self.client.post('/api/companies/'+company+'/dre',headers=headers,json={'reference':'DRE fictícia','periods':[period()]}).json()
    def test_snapshot_reviews_isolation_and_pagination(self):
        dre=self.dre(self.company,self.headers);d=data();d['dre_id']=dre['id']
        r=self.client.post(self.path,headers=self.headers,json=d);self.assertEqual(r.status_code,201,r.text)
        report=r.json();path='/api/capital/'+report['id']
        canonical=json.dumps(report['input'],ensure_ascii=False,sort_keys=True,separators=(',',':'))
        self.assertEqual(report['evidence_sha256'],hashlib.sha256(canonical.encode()).hexdigest())
        self.assertEqual(report['input']['linked_dre']['evidence_sha256'],dre['evidence_sha256'])
        self.assertEqual(report['assessment']['dre_context']['net_revenue'],'900.00')
        for decision in ['request_documents','explained','investigate']:
            r=self.client.post(path+'/reviews',headers=self.headers,json={'decision':decision,'rationale':'Teste: documentos e justificativas examinados.'})
            self.assertEqual(r.status_code,201,r.text)
        result=self.client.get(path,headers=self.headers).json()
        self.assertEqual(len(result['reviews']),3)
        self.assertEqual(result['input'],report['input'])
        for method,url,body in [('GET',path,None),('GET',self.path,None),('POST',self.path,d),('POST',path+'/reviews',{'decision':'explained','rationale':'Acesso indevido à análise.'})]:
            self.assertEqual(self.client.request(method,url,headers=self.other,json=body).status_code,404)
        self.assertEqual(len(self.client.get(self.path,headers=self.headers).json()),1)
        self.assertEqual(self.client.get(self.path+'?offset=1',headers=self.headers).json(),[])
        self.assertEqual(self.client.delete(path,headers=self.headers).status_code,405)
        self.assertIn(self.client.get(path).status_code,[401,403])
        actions=[e['action'] for e in self.client.get('/api/audit',headers=self.headers).json()]
        self.assertEqual(actions.count('capital_created'),1)
        self.assertEqual(actions.count('capital_review_recorded'),3)

    def test_prevent_dre_from_another_company_or_tenant(self):
        other_company=self.company_for(self.headers,'27977293000118')
        d=data();d['dre_id']=self.dre(other_company,self.headers)['id']
        self.assertEqual(self.client.post(self.path,headers=self.headers,json=d).status_code,422)
        other_tenant=self.company_for(self.other,'00000000000191')
        d['dre_id']=self.dre(other_tenant,self.other)['id']
        self.assertEqual(self.client.post(self.path,headers=self.headers,json=d).status_code,404)
        self.assertEqual(self.client.get(self.path,headers=self.headers).json(),[])
