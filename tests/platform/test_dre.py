import hashlib
import json
import unittest

from fastapi.testclient import TestClient
from src.platform.app import create_app
from src.platform.dre import DREInput, analyze, parse_csv, template_csv
from pydantic import ValidationError


def period(year=2025, **changes):
    return dict(start=f'{year}-01-01', end=f'{year}-12-31', gross_revenue='1000.00',
                deductions='100', costs='400', operating_expenses='200', other_income='10',
                other_expenses='20', financial_income='5', financial_expenses='15', income_taxes='30') | changes


class CalculationTests(unittest.TestCase):
    def test_calculation_and_comparison(self):
        data = DREInput(reference='DRE contábil', periods=[period(2025, gross_revenue='1200'), period(2024)])
        result = analyze(data)
        self.assertEqual(result['periods'][0]['values'], {'net_revenue': '900.00', 'gross_profit': '500.00',
            'operating_profit': '290.00', 'financial_result': '-10.00', 'pretax_profit': '280.00', 'net_profit': '250.00'})
        self.assertEqual(result['periods'][0]['margins']['net'], '27.78')
        self.assertEqual(result['comparison']['net_revenue'], {'difference': '200.00', 'change_percent': '22.22'})
        self.assertTrue(any('durações diferentes' in f for f in result['findings']))

    def test_zero_revenue_and_loss_base(self):
        result = analyze(DREInput(reference='teste', periods=[period(2024, gross_revenue='100'), period(2025)]))
        self.assertIsNone(result['periods'][0]['margins']['net'])
        self.assertIsNone(result['comparison']['net_profit']['change_percent'])
        self.assertIsNone(result['comparison']['net_revenue']['change_percent'])
        self.assertTrue(any('prejuízo' in f for f in result['findings']))

    def test_invalid_values_and_periods(self):
        for changes in [{'costs': '-1'}, {'costs': 'NaN'}, {'costs': 'Infinity'}, {'costs': '1.001'},
                        {'costs': '1000000000000'}, {'end': '2024-01-01'}, {'end': '2027-01-01'}]:
            with self.subTest(changes=changes), self.assertRaises(ValidationError):
                DREInput(reference='teste', periods=[period(**changes)])
        for periods in [[], [period(), period()], [period(), period(2024), period(2023)]]:
            with self.assertRaises(ValidationError):
                DREInput(reference='teste', periods=periods)
        p = period(); del p['costs']
        with self.assertRaises(ValidationError):
            DREInput(reference='teste', periods=[p])

    def test_csv(self):
        source = template_csv().replace(';0;', ';10,50;', 1)
        self.assertEqual(str(parse_csv('\ufeff'+source)[0].gross_revenue), '10.50')
        for source in ['wrong;header\n1;2', template_csv().replace(';0;', ';;', 1),
                       template_csv().replace(';0;', ';=1+1;', 1), template_csv().replace(';0;', ';1.000,00;', 1),
                       template_csv()+'2026-01-01;2026-12-31;0\n']:
            with self.assertRaises(ValueError): parse_csv(source)


class DREApiTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(create_app('sqlite://'))
        self.client.__enter__()
        self.headers = self.register('first@example.test')
        self.other = self.register('second@example.test')
        r = self.client.post('/api/companies', headers=self.headers, json={'name': 'Empresa', 'cnpj': '00000000000191'})
        self.company = r.json()['id']
        self.path = '/api/companies/'+self.company+'/dre'

    def tearDown(self): self.client.__exit__(None, None, None)

    def register(self, email):
        r = self.client.post('/api/auth/register', json={'email':email,'password':'senha-longa-de-teste','organization':'Teste DRE'})
        return {'Authorization':'Bearer '+r.json()['access_token']}

    def test_persist_review_history_isolation(self):
        data = {'reference':'DRE fornecida', 'periods':[period()], 'source_csv':template_csv()}
        r = self.client.post(self.path, headers=self.headers, json=data)
        self.assertEqual(r.status_code, 201, r.text)
        report = r.json(); path = '/api/dre/'+report['id']
        evidence = json.dumps(report['input'], ensure_ascii=False, sort_keys=True, separators=(',', ':'))
        self.assertEqual(report['evidence_sha256'], hashlib.sha256(evidence.encode()).hexdigest())
        self.assertEqual(report['input']['source_csv'], template_csv())
        for decision in ['request_information', 'approve']:
            r = self.client.post(path+'/reviews', headers=self.headers, json={'decision':decision,'rationale':'Revisão dos dados informados.'})
            self.assertEqual(r.status_code, 201, r.text)
        result = self.client.get(path, headers=self.headers).json()
        self.assertEqual(len(result['reviews']), 2)
        self.assertEqual(result['input'], report['input'])
        for method, url, body in [('GET',path,None),('GET',self.path,None),('POST',self.path,data),
                                 ('POST',path+'/reviews',{'decision':'approve','rationale':'Revisão indevida de outra organização.'})]:
            self.assertEqual(self.client.request(method,url,headers=self.other,json=body).status_code,404)
        self.assertEqual(len(self.client.get(self.path,headers=self.headers).json()),1)
        self.assertEqual(self.client.get(self.path+'?offset=1',headers=self.headers).json(),[])
        self.assertEqual(self.client.delete(path, headers=self.headers).status_code,405)
        actions = [e['action'] for e in self.client.get('/api/audit',headers=self.headers).json()]
        self.assertEqual(actions.count('dre_created'),1)
        self.assertEqual(actions.count('dre_review_recorded'),2)
        self.assertIn(self.client.get(path).status_code, [401,403])

    def test_import_preview_and_invalid_input_no_report(self):
        r = self.client.get('/api/dre/template',headers=self.headers)
        self.assertEqual(r.status_code,200)
        r = self.client.post('/api/dre/import',headers=self.headers,json={'content':r.text})
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(len(r.json()['periods']),1)
        for content in ['bad', 'a'*20001, template_csv().replace(';0;', ';-1;',1)]:
            self.assertEqual(self.client.post('/api/dre/import',headers=self.headers,json={'content':content}).status_code,422)
        self.assertEqual(self.client.post(self.path,headers=self.headers,json={'reference':'Teste','periods':[period(),period()]}).status_code,422)
        self.assertEqual(self.client.get(self.path,headers=self.headers).json(),[])
        self.assertEqual(self.client.get('/dre.js').status_code,200)
