import copy
import hashlib
import json
import unittest
from datetime import date, timedelta
from pydantic import ValidationError
from sqlalchemy import update
from src.platform import storage as db
from src.platform.antifraud import AntifraudInput, Check, AntifraudReview, assess
from src.platform.diligence_routes import canonical
import test_documents
from test_dre import period
from test_capital import data as capital_data
from test_diligence import profile


def request_data():
    return {'contract': {'purpose':'Prestação fictícia de serviços', 'value':'2000', 'advance':'1000',
                         'start':'2026-10-01', 'end':'2027-09-30', 'beneficiary_cnpj':'00000000000191'}}


def source_dre(scope='Individuais', start='2025-01-01', end='2025-12-31', revenue='1000', profit='100'):
    return {'id':'dre-fixture','created_at':'2026-09-29T12:00:00', 'input':{}, 'assessment':{
        'scope':scope, 'currency':'BRL', 'periods':[{'start':start,'end':end,
        'values':{'net_revenue':revenue,'net_profit':profit},'reconciliation':[]}]}}


class AntifraudRules(unittest.TestCase):
    def run_rule(self, data=None, sources=None):
        return assess(AntifraudInput.model_validate(data or request_data()), {'cnpj':'00000000000191'},
                      sources or {}, date(2026,9,29))

    def test_absence_is_gap_and_no_probability_or_clearance(self):
        result=self.run_rule()
        codes={f['code'] for f in result['findings']}
        self.assertTrue({'dre_missing','capital_missing','diligence_missing','operations_pending','advance_without_checks'}<=codes)
        self.assertNotIn('score',result)
        self.assertEqual(result['status'],'Divergências para esclarecer')
        self.assertIn('não detecta',result['limitations'][0])
        data=request_data();data['contract']['advance']='0'
        self.assertEqual(self.run_rule(data)['status'],'Informações a complementar')

    def test_payment_divergence_and_exposure(self):
        data=request_data();data['contract']['beneficiary_cnpj']='27.977.293/0001-18'
        self.assertIn('beneficiary_differs',[f['code'] for f in self.run_rule(data)['findings']])
        data['contract']['beneficiary_cnpj']=None
        self.assertIn('beneficiary_missing',[f['code'] for f in self.run_rule(data)['findings']])
        for patch in [{'value':'0'},{'advance':'2001'},{'value':'NaN'},{'value':'Infinity'},{'value':'1.001'},{'end':'2026-01-01'},{'beneficiary_cnpj':'123'}]:
            with self.subTest(patch=patch), self.assertRaises(ValidationError):
                AntifraudInput.model_validate(request_data()|{'contract':request_data()['contract']|patch})

    def test_conference_requires_real_support_and_date(self):
        for patch in [{'status':'reviewed'}, {'status':'inconsistent'}, {'independent':True},
                      {'checked_on':str(date.today()+timedelta(days=1))}]:
            with self.subTest(patch=patch), self.assertRaises(ValidationError):Check.model_validate(patch)
        data=request_data()
        checked={'status':'reviewed','independent':True,'checked_on':'2026-09-01',
                 'evidence':{'document_id':'doc','page':1,'reference':'Confirmação independente fictícia'}}
        for key in ('operations','ownership','representative','payment'):data[key]=copy.deepcopy(checked)
        self.assertNotIn('advance_without_checks',[f['code'] for f in self.run_rule(data)['findings']])
        data['payment']['checked_on']='2020-01-01'
        codes=[f['code'] for f in self.run_rule(data)['findings']]
        self.assertIn('payment_stale',codes);self.assertIn('advance_without_checks',codes)
        with self.assertRaises(ValidationError):AntifraudReview(decision='record_review',rationale='          ',evidence_reference='reference fictícia')

    def test_financial_comparison_conservative_and_no_division_by_zero(self):
        r=self.run_rule(sources={'dre':source_dre()})
        self.assertEqual(r['financial_context']['contract_to_revenue'],'2.00')
        for source in [source_dre(scope='Consolidadas'),source_dre(scope='Desconhecido'),source_dre(start='2025-07-01'),source_dre(end='2026-12-31'),source_dre(revenue='0'),source_dre(revenue='-10')]:
            with self.subTest(source=source):
                result=self.run_rule(sources={'dre':source})
                self.assertIsNone(result['financial_context']['contract_to_revenue'])
                self.assertNotIn('contract_above_revenue',[f['code'] for f in result['findings']])
        data=request_data();data['contract']['value']='1000';data['contract']['advance']='0'
        self.assertNotIn('contract_above_revenue',[f['code'] for f in self.run_rule(data,{'dre':source_dre()})['findings']])

    def test_old_period_is_not_refreshed_by_new_report_and_mismatch_preserved(self):
        dre=source_dre(start='2020-01-01',end='2020-12-31',profit='-10')
        dre['assessment']['periods'][0]['reconciliation']=[{'status':'mismatch','account':'3.03','difference':'100'}]
        result=self.run_rule(sources={'dre':dre});codes=[f['code'] for f in result['findings']]
        self.assertTrue({'dre_period_stale','loss','dre_mismatch'}<=set(codes))

    def test_capital_combination_must_refer_to_same_movement(self):
        capital={'id':'cap','created_at':'2026-09-29','assessment':{'alerts':[
            {'code':'rapid_increase','change_index':0},{'code':'origin_not_supported','change_index':1}]}}
        self.assertNotIn('rapid_capital_without_support',[f['code'] for f in self.run_rule(sources={'capital':capital})['findings']])
        capital['assessment']['alerts'][1]['change_index']=0
        self.assertIn('rapid_capital_without_support',[f['code'] for f in self.run_rule(sources={'capital':capital})['findings']])

    def test_shared_address_alone_and_pep_are_not_fraud_findings(self):
        p=profile()|{'ownership_status':'declared_complete','operations_status':'reviewed'}
        p['persons'][0]['identity_status']='pending'
        source={'id':'dd','created_at':'2026-09-29','input':{'profile_version':{'input':{'profile':p}}},
                'assessment':{'address_matches':[{'match_type':'same_unit'}],'kyb_findings':[],
                              'kyc':[{'pending':['Revisar candidato PEP']} ]}}
        codes=[f['code'] for f in self.run_rule(sources={'diligence':source})['findings']]
        self.assertNotIn('address_with_documentary_gaps',codes)
        self.assertIn('diligence_pending',codes)
        p['operations_status']='pending'
        self.assertIn('address_with_documentary_gaps',[f['code'] for f in self.run_rule(sources={'diligence':source})['findings']])


class AntifraudApi(unittest.TestCase):
    setUp=test_documents.DocumentTests.setUp
    tearDown=test_documents.DocumentTests.tearDown
    register=test_documents.DocumentTests.register
    company_for=test_documents.DocumentTests.company_for
    upload=test_documents.DocumentTests.upload

    def create(self,data=None,company=None,headers=None):
        return self.client.post('/api/companies/'+(company or self.company)+'/antifraud',
                                headers=headers or self.headers,json=data or request_data())

    def link_sources(self):
        def post(path,payload):
            r=self.client.post('/api/companies/'+self.company+path,headers=self.headers,json=payload)
            self.assertEqual(r.status_code,201,r.text);return r.json()
        dre=post('/dre',{'reference':'DRE fictícia','periods':[period()]})
        capital=post('/capital',capital_data())
        p=post('/diligence/profiles',profile())
        diligence=post('/diligence/reports',{'profile_id':p['id']})
        return request_data()|{'dre_id':dre['id'],'capital_id':capital['id'],'diligence_id':diligence['id']}

    def test_complete_flow_snapshots_export_reviews_and_audit(self):
        data=self.link_sources();r=self.create(data);self.assertEqual(r.status_code,201,r.text)
        report=r.json();path='/api/antifraud/'+report['id']
        self.assertEqual(report['evidence_sha256'],hashlib.sha256(canonical({'input':report['input'],'assessment':report['assessment']}).encode()).hexdigest())
        for decision in ('request_information','record_review'):
            r=self.client.post(path+'/reviews',headers=self.headers,json={'decision':decision,'rationale':'Revisão fictícia fundamentada.', 'evidence_reference':'Documento fictício de teste, página 1.'})
            self.assertEqual(r.status_code,201,r.text)
        exported=self.client.get(path+'/export',headers=self.headers)
        self.assertEqual(exported.status_code,200);self.assertIn('attachment',exported.headers['content-disposition'])
        self.assertEqual(len(exported.json()['reviews']),2)
        with self.app.state.engine.begin() as c:
            c.execute(update(db.dre_reports).where(db.dre_reports.c.id==data['dre_id']).values(input_json='{}'))
        self.assertEqual(self.client.get(path,headers=self.headers).json()['input'],report['input'])
        self.assertEqual(self.create(data).status_code,409)
        history='/api/companies/'+self.company+'/antifraud'
        self.assertEqual(len(self.client.get(history,headers=self.headers).json()),1)
        self.assertEqual(self.client.get(history+'?offset=1',headers=self.headers).json(),[])
        actions=[r['action'] for r in self.client.get('/api/audit',headers=self.headers).json()]
        self.assertIn('antifraud_report_created',actions);self.assertIn('antifraud_review_recorded',actions)

    def test_cross_tenant_company_and_source_access(self):
        data=self.link_sources();report=self.create(data).json();path='/api/antifraud/'+report['id']
        for url in [path,path+'/export','/api/companies/'+self.company+'/antifraud', '/api/companies/'+self.company+'/antifraud/sources/dre']:
            self.assertEqual(self.client.get(url,headers=self.other).status_code,404)
            self.assertIn(self.client.get(url).status_code,(401,403))
        self.assertEqual(self.create(data,company=self.othercompany).status_code,422)
        self.assertEqual(self.create(headers=self.other).status_code,404)
        foreign=self.company_for(self.other,'33000167000101')
        self.assertEqual(self.create(data,company=foreign,headers=self.other).status_code,404)
        body={'decision':'investigate','rationale':'Revisão de teste fictício','evidence_reference':'Referência de teste fictício'}
        self.assertEqual(self.client.post(path+'/reviews',headers=self.other,json=body).status_code,404)
        self.assertEqual(self.client.delete(path,headers=self.headers).status_code,405)

    def test_pdf_page_ownership_integrity_and_source_pagination(self):
        d=self.upload();data=request_data()|{'payment':{'status':'reviewed','checked_on':str(date.today()),'independent':True,
            'evidence':{'document_id':d['id'],'page':1,'reference':'Conferência fictícia do titular.'}}}
        r=self.create(data);self.assertEqual(r.status_code,201,r.text)
        self.assertEqual(r.json()['input']['documents'][d['id']]['sha256'],d['sha256'])
        self.assertEqual(self.create(data,company=self.othercompany).status_code,422)
        data['payment']['evidence']['page']=2;self.assertEqual(self.create(data).status_code,422)
        data['payment']['evidence']['page']=1
        with self.app.state.engine.begin() as c:c.execute(update(db.documents).where(db.documents.c.id==d['id']).values(content=b'tampered'))
        self.assertEqual(self.create(data).status_code,409)
        self.link_sources()
        path='/api/companies/'+self.company+'/antifraud/sources/dre'
        self.assertEqual(len(self.client.get(path,headers=self.headers).json()),1)
        self.assertEqual(self.client.get(path+'?offset=1',headers=self.headers).json(),[])
        self.assertEqual(self.client.get(path+'?limit=101',headers=self.headers).status_code,422)

    def test_tampered_result_cannot_be_read_exported_or_reviewed(self):
        report=self.create().json();path='/api/antifraud/'+report['id']
        with self.app.state.engine.begin() as c:c.execute(update(db.antifraud_reports).where(db.antifraud_reports.c.id==report['id']).values(assessment_json='{}'))
        for url in [path,path+'/export']:self.assertEqual(self.client.get(url,headers=self.headers).status_code,409)
        self.assertEqual(self.client.post(path+'/reviews',headers=self.headers,json={
            'decision':'record_review','rationale':'Tentativa de revisão fictícia','evidence_reference':'Referência de teste fictício'}).status_code,409)

    def test_orbe_plan_and_review(self):
        data = request_data()
        data['contract'].update(value='120000', advance='60000', beneficiary_cnpj='27977293000118')
        data.update(invoice_total='156000', benchmark_total='115000', comparison_reference='CT07 e cotação C07')
        original = self.create(data).json()
        path = '/api/antifraud/'+original['id']
        def read():
            return self.client.get(path+'/export', headers=self.headers).json()
        plan = read()['investigation_plan']
        self.assertEqual(plan['beneficiary']['company_id'], self.othercompany)
        self.assertEqual({i for step in plan['steps'] for i in step['finding_indexes']}, set(range(11)))
        review = dict(decision='investigate', rationale='Verificar os sinais em conjunto',
                      evidence_reference='Contrato e cotação fictícios')
        for _ in range(2):
            res = self.client.post(path+'/reviews', headers=self.headers, json=review)
            self.assertEqual(res.status_code,201,res.text)
        after = read()
        self.assertEqual(after['follow_up'], dict(pending=0, explained=0, investigate=11))
        self.assertEqual(after['evidence_sha256'], original['evidence_sha256'])
        for state in after['finding_states']:
            self.assertEqual(state['revision'],1)
            self.assertIn(state['history'][0]['input']['general_review_id'], {r['id'] for r in after['reviews']})

    def test_keep_explained(self):
        path = '/api/antifraud/'+self.create().json()['id']
        doc = self.upload()
        body = dict(expected_revision=0,status='explained',rationale='Conferência documentada',
                    evidence=dict(reference='Página do contrato fictício',document_id=doc['id'],page=1))
        res = self.client.post(path+'/findings/0/reviews',headers=self.headers,json=body)
        self.assertEqual(res.status_code,201,res.text)
        res = self.client.post(path+'/reviews',headers=self.headers,json=dict(decision='investigate',
                               rationale='Revisar pendências',evidence_reference='Revisão geral do contrato'))
        self.assertEqual(res.status_code,201)
        report = self.client.get(path,headers=self.headers).json()
        state = report['finding_states'][0]
        self.assertEqual((state['status'],state['revision']),('explained',1))
        self.assertEqual(state['history'][0]['input']['document']['id'],doc['id'])
        self.assertFalse(any(0 in s['finding_indexes'] for s in report['investigation_plan']['steps']))
    def test_relationships_profiles_and_network(self):
        from test_patrimonial import EXAMPLE
        def post(company, suffix, data, status=201, headers=None):
            res=self.client.post('/api/companies/'+company+suffix,headers=headers or self.headers,json=data)
            self.assertEqual(res.status_code,status,res.text)
            return res.json()
        data=request_data()
        data['contract']['beneficiary_cnpj']='27977293000118'
        report=self.create(data).json()
        path='/api/antifraud/'+report['id']+'/export'
        def links():
            return self.client.get(path,headers=self.headers).json()['investigation_plan']['beneficiary']['relationships']
        def codes():
            return {v['code'] for v in links()['matches']}
        self.assertFalse(codes())
        post(self.company,'/diligence/profiles',profile())
        other=profile()
        other['persons'][0]['cpf']=None
        post(self.othercompany,'/diligence/profiles',other)
        self.assertEqual(codes(),{'name_only','address'})
        other['persons'][0]['cpf']='11144477735'
        post(self.othercompany,'/diligence/profiles',other)
        self.assertEqual(codes(),{'address'})
        post(self.othercompany,'/diligence/profiles',profile())
        self.assertEqual(codes(),{'same_cpf','address'})
        self.assertNotIn('52998224725',json.dumps(links()))
        network=copy.deepcopy(EXAMPLE)
        network['nodes'][0]['cnpj']='00.000.000/0001-91'
        network['nodes'].extend([dict(id='E2',kind='company',label='Destino',source_ids=['F1'],cnpj='27977293000118'),
                                 dict(id='H1',kind='company',label='Holding',source_ids=['F1'])])
        for a,b,r in [('P1','H1','partner'),('H1','E2','partner'),('E2','B1','owns')]:
            network['edges'].append({'from':a,'to':b,'relation':r,'source_ids':['F1']})
        post(self.company,'/patrimonial',network)
        rows=links()['networks'][0]['links']
        self.assertEqual([v['code'] for v in rows],['shared_party','asset'])
        self.assertEqual(len(rows[0]['path']),3)
        network['nodes'][-1]['cnpj']='27977293000118'
        post(self.company,'/patrimonial',network,422)
        network['nodes'][-1].pop('cnpj')
        network['nodes'][1]['cnpj']='11222333000181'
        post(self.company,'/patrimonial',network,422)
        with self.app.state.engine.begin() as c:
            c.execute(update(db.diligence_profiles).where(db.diligence_profiles.c.company_id==self.othercompany)
                      .values(evidence_sha256='incorrect'))
        self.assertFalse(codes())
        self.assertIn('integridade',str(links()['warnings']))

    def test_target_in_another_organization_is_not_returned(self):
        self.company_for(self.other,'11222333000181')
        data=request_data()
        data['contract']['beneficiary_cnpj']='11222333000181'
        report=self.create(data).json()
        result=self.client.get('/api/antifraud/'+report['id'],headers=self.headers).json()
        target=result['investigation_plan']['beneficiary']
        self.assertIsNone(target['company_id'])
        self.assertIsNone(target['name'])
        self.assertFalse(target['relationships']['matches'])
