import copy
import hashlib
import json
import unittest
from decimal import Decimal
from io import BytesIO

from pypdf import PdfWriter
from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject
from sqlalchemy import update, select
from src.platform import storage as db
from src.platform.dfp_dre import parse_dfp_dre, analyze_dfp, extract_dre_page
import test_documents

ROWS = [('3.01','Receita de Venda de Bens e/ou Serviços','1.000','900'),
        ('3.02','Custo dos Bens e/ou Serviços Vendidos','-400','-300'),
        ('3.03','Resultado Bruto','600','600'),
        ('3.04','Despesas/Receitas Operacionais','-100','-200'),
        ('3.04.01','Despesas com Vendas','-100','-200'),
        ('3.05','Resultado Antes do Resultado Financeiro e dos Tributos','500','400'),
        ('3.06','Resultado Financeiro','-20','-10'),
        ('3.06.01','Receitas Financeiras','10','20'),
        ('3.06.02','Despesas Financeiras','-30','-30'),
        ('3.07','Resultado Antes dos Tributos sobre o Lucro','480','390'),
        ('3.08','Imposto de Renda e Contribuição Social sobre o Lucro','-80','10'),
        ('3.08.01','Corrente','-100','-10'),('3.08.02','Diferido','20','20'),
        ('3.09','Resultado Líquido das Operações Continuadas','400','400'),
        ('3.11','Lucro/Prejuízo do Período','400','400')]
TEXT = 'DFs Individuais / Demonstração do Resultado\n(Reais Mil)\nÚltimo Exercício\n01/01/2025\n à \n31/12/2025\nPenúltimo Exercício\n01/01/2024\n à \n31/12/2024\n'+'\n'.join('\n'.join(row) for row in ROWS)+'\nPÁGINA: 4 de 244'


def text_pdf(text=TEXT):
    writer = PdfWriter(); page = writer.add_blank_page(width=600, height=800)
    font = DictionaryObject({NameObject('/Type'):NameObject('/Font'), NameObject('/Subtype'):NameObject('/Type1'), NameObject('/BaseFont'):NameObject('/Helvetica'), NameObject('/Encoding'):NameObject('/WinAnsiEncoding')})
    page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'):DictionaryObject({NameObject('/F1'):writer._add_object(font)})})
    stream = DecodedStreamObject()
    escaped = [line.replace('\\','\\\\').replace('(','\\(').replace(')','\\)') for line in text.splitlines()]
    stream.set_data(('BT /F1 8 Tf 10 TL 30 780 Td '+ ' T* '.join('('+line+') Tj' for line in escaped)+' ET').encode('cp1252'))
    page[NameObject('/Contents')] = writer._add_object(stream)
    out=BytesIO();writer.write(out);return out.getvalue()


def values(source):
    return [{row['account']:Decimal(row['values'][i]) for row in source['rows']} for i in range(2)]


class DfpDreRules(unittest.TestCase):
    def test_real_pdf_text_scale_signs_periods_and_no_double_count(self):
        source = extract_dre_page(text_pdf(),1)
        self.assertEqual(source['status'],'ready')
        self.assertEqual(source['scope'],'Individuais')
        self.assertEqual(source['periods'][0]['start'],'2025-01-01')
        v=values(source)
        self.assertEqual(v[0]['3.02'],Decimal('-400000'))
        self.assertEqual(v[1]['3.08'],Decimal('10000'))
        self.assertNotIn('3.04.01',v[0])
        report=analyze_dfp(source,v)
        current=report['periods'][-1]
        self.assertEqual(current['values']['net_profit'],'400000.00')
        self.assertEqual(current['values']['operating_profit'],'500000.00')
        self.assertEqual(current['margins']['net'],'40.00')
        self.assertTrue(all(c['status']=='match' for c in current['reconciliation'][:-1]))
        self.assertEqual(current['reconciliation'][-1]['missing'],['3.10'])
        self.assertIsNone(current['reconciliation'][-1]['calculated'])

    def test_reject_ambiguous_or_incomplete_formats(self):
        samples=[TEXT.replace('(Reais Mil)','(Reais)'), TEXT.replace('Demonstração do Resultado','Demonstração do Resultado Abrangente'),
                 TEXT.replace('01/01/2025','31/02/2025'), TEXT.replace('01/01/2025','01/01/2024'), TEXT+TEXT,
                 TEXT.replace('1.000\n900','1.000\n900\n800'), TEXT.replace('1.000\n900','1.000,50\n900'),
                 TEXT.replace('3.02\nCusto dos Bens e/ou Serviços Vendidos\n-400\n-300\n',''),
                 TEXT.replace('1.000\n900','1.000.000.000\n900'),TEXT.replace('3.02\n','3.01\n'),
                 TEXT.replace('3.01\nReceita','3.01 Receita')]
        for text in samples:
            with self.subTest(text=text[:90]):
                with self.assertRaises(ValueError):parse_dfp_dre(text)
        self.assertEqual(extract_dre_page(text_pdf('Sem DRE'),1)['status'],'no_match')
        self.assertEqual(extract_dre_page(text_pdf(''),1)['status'],'no_text')

    def test_discontinued_consolidated_attribution_and_mismatch(self):
        source=parse_dfp_dre(TEXT.replace('Individuais','Consolidadas').replace('3.11\n','3.10\nResultado descontinuado\n0\n0\n3.11\n').replace('PÁGINA:', '3.11.01\nControladores\n390\n390\n3.11.02\nNão controladores\n10\n10\nPÁGINA:'))
        v=values(source);v[0]['3.02']=Decimal('-450000')
        report=analyze_dfp(source,v);checks=report['periods'][-1]['reconciliation']
        self.assertEqual(checks[0]['status'],'mismatch')
        self.assertEqual(checks[0]['difference'],'50000.00')
        self.assertEqual(checks[-1]['status'],'match')
        self.assertEqual(checks[-2]['status'],'match')
        v[0]['3.01']=Decimal(0);v[1]['3.01']=Decimal(-1)
        report=analyze_dfp(source,v)
        self.assertIsNone(report['periods'][-1]['margins']['net'])
        self.assertIsNone(report['comparison']['net_revenue']['change_percent'])


class DfpDreApi(unittest.TestCase):
    setUp=test_documents.DocumentTests.setUp
    tearDown=test_documents.DocumentTests.tearDown
    register=test_documents.DocumentTests.register
    company_for=test_documents.DocumentTests.company_for

    def prepare(self):
        r=self.client.post(self.path,params={'filename':'dre.pdf'},headers=self.headers,content=text_pdf())
        self.assertEqual(r.status_code,201,r.text);doc=r.json()
        r=self.client.post('/api/documents/'+doc['id']+'/extract-dre?page=1',headers=self.headers)
        self.assertEqual(r.status_code,201,r.text);extraction=r.json()
        self.assertEqual(extraction['result']['status'],'ready',extraction)
        payload={'extraction_id':extraction['id'],'reference':'DRE de teste','notes':'','confirmed':True,
                 'values':[{k:str(v) for k,v in col.items()} for col in values(extraction['result'])]}
        return doc,extraction,payload

    def test_confirmation_snapshot_adjustments_history_review_and_isolation(self):
        doc,extraction,payload=self.prepare();path='/api/companies/'+self.company+'/dre/dfp'
        self.assertEqual(self.client.get('/api/companies/'+self.company+'/dre',headers=self.headers).json(),[])
        for patch in [{'confirmed':False},{'confirmed':'true'},{'extraction_id':'absent'},{'reference':'   '}]:
            r=self.client.post(path,json=payload|patch,headers=self.headers);self.assertIn(r.status_code,[404,422])
        bad=copy.deepcopy(payload);bad['values'][0].pop('3.02')
        self.assertEqual(self.client.post(path,json=bad,headers=self.headers).status_code,422)
        bad=copy.deepcopy(payload);bad['values'][0]['3.02']='NaN'
        self.assertEqual(self.client.post(path,json=bad,headers=self.headers).status_code,422)
        self.assertEqual(self.client.post(path,json=payload,headers=self.other).status_code,404)
        self.assertEqual(self.client.post('/api/companies/'+self.othercompany+'/dre/dfp',json=payload,headers=self.headers).status_code,422)
        self.assertEqual(self.client.post('/api/documents/'+doc['id']+'/extract-dre?page=1',headers=self.other).status_code,404)
        self.assertEqual(self.client.post('/api/documents/'+doc['id']+'/extract-dre?page=2',headers=self.headers).status_code,422)
        payload['values'][0]['3.02']='-450000'
        self.assertEqual(self.client.post(path,json=payload,headers=self.headers).status_code,422)
        payload['notes']='Ajuste fictício para testar divergência.'
        r=self.client.post(path,json=payload,headers=self.headers);self.assertEqual(r.status_code,201,r.text);report=r.json()
        self.assertEqual(report['input']['extraction']['result']['rows'][1]['values'][0],'-400000.00')
        self.assertEqual(report['input']['adjustments'][0]['confirmed'],'-450000')
        self.assertEqual(report['input']['document']['sha256'],doc['sha256'])
        raw=json.dumps(report['input'],ensure_ascii=False,sort_keys=True,separators=(',',':'))
        self.assertEqual(report['evidence_sha256'],hashlib.sha256(raw.encode()).hexdigest())
        reportpath='/api/dre/'+report['id']
        self.assertEqual(self.client.get(reportpath,headers=self.other).status_code,404)
        for decision in ['request_information','approve']:
            r=self.client.post(reportpath+'/reviews',headers=self.headers,json={'decision':decision,'rationale':'Conferência fictícia da análise de teste.'})
            self.assertEqual(r.status_code,201,r.text)
        detail=self.client.get(reportpath,headers=self.headers).json()
        self.assertEqual(len(detail['reviews']),2)
        self.assertEqual(detail['input'],report['input'])
        with self.app.state.engine.connect() as c:
            self.assertTrue(c.execute(select(db.events).where(db.events.c.action=='dfp_dre_created')).first())
        self.assertEqual(len(self.client.get('/api/companies/'+self.company+'/dre',headers=self.headers).json()),1)

    def test_wrong_extraction_and_document_tampering(self):
        doc,extraction,payload=self.prepare();path='/api/companies/'+self.company+'/dre/dfp'
        capital=self.client.post('/api/documents/'+doc['id']+'/extract?page=1',headers=self.headers).json()
        self.assertEqual(self.client.post(path,json=payload|{'extraction_id':capital['id']},headers=self.headers).status_code,422)
        with self.app.state.engine.begin() as c:c.execute(update(db.documents).where(db.documents.c.id==doc['id']).values(content=b'changed'))
        self.assertEqual(self.client.post(path,json=payload,headers=self.headers).status_code,409)
        self.assertEqual(self.client.post('/api/documents/'+doc['id']+'/extract-dre?page=1',headers=self.headers).status_code,409)
