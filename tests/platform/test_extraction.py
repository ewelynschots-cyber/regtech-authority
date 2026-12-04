import unittest
from io import BytesIO
from pypdf import PdfWriter
from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject
from src.platform.extraction import extract_page, suggestions_from_text, dfp_balances
import test_documents
from test_capital import data


def text_pdf():
    writer=PdfWriter();page=writer.add_blank_page(width=600,height=800)
    font=DictionaryObject({NameObject('/Type'):NameObject('/Font'),NameObject('/Subtype'):NameObject('/Type1'),NameObject('/BaseFont'):NameObject('/Helvetica')})
    page[NameObject('/Resources')]=DictionaryObject({NameObject('/Font'):DictionaryObject({NameObject('/F1'):writer._add_object(font)})})
    stream=DecodedStreamObject();stream.set_data(b'BT /F1 12 Tf 30 700 Td (Capital social de R$ 10.000,00 em 01/01/2025.) Tj ET')
    page[NameObject('/Contents')]=writer._add_object(stream)
    buffer=BytesIO();writer.write(buffer);return buffer.getvalue()

class ExtractionRules(unittest.TestCase):
    def test_actual_pdf_and_dates(self):
        r=extract_page(text_pdf(),1)
        self.assertEqual(r['status'],'suggestions')
        self.assertEqual(r['suggestions'][0]['capital'],'10000.00')
        self.assertEqual(r['suggestions'][0]['date_candidates'],['2025-01-01'])
    def test_multiple_values_no_inference(self):
        r=suggestions_from_text('Capital social passa de R$ 1.000,00 para R$ 10.000,00 em 31/02/2025.')
        self.assertEqual([s['capital'] for s in r],['1000.00','10000.00'])
        self.assertEqual(r[0]['date_candidates'],[])
        self.assertEqual(suggestions_from_text('Receita de R$ 100.000,00'),[])
        self.assertEqual(suggestions_from_text('Capital social de dez mil reais.'),[])

class ExtractionApi(unittest.TestCase):
    setUp = test_documents.DocumentTests.setUp
    tearDown = test_documents.DocumentTests.tearDown
    register = test_documents.DocumentTests.register
    company_for = test_documents.DocumentTests.company_for
    upload = test_documents.DocumentTests.upload
    def test_extraction_draft_snapshot_and_isolation(self):
        doc=self.client.post(self.path,params={'filename':'texto.pdf'},headers=self.headers,content=text_pdf()).json()
        path='/api/documents/'+doc['id']+'/extract?page=1'
        self.assertEqual(self.client.post(path,headers=self.other).status_code,404)
        r=self.client.post(path,headers=self.headers);self.assertEqual(r.status_code,201,r.text)
        extraction=r.json()
        payload=data();payload['records'][0].update(document_id=doc['id'],page=1,extraction_id=extraction['id'],suggestion_index=0)
        capital='/api/companies/'+self.company+'/capital'
        self.assertEqual(self.client.get(capital,headers=self.headers).json(),[])
        r=self.client.post(capital,headers=self.headers,json=payload);self.assertEqual(r.status_code,201,r.text)
        self.assertEqual(r.json()['input']['extractions'][extraction['id']]['result']['rule_version'],'capital-text-v2')
        payload['records'][0]['suggestion_index']=1
        self.assertEqual(self.client.post(capital,headers=self.headers,json=payload).status_code,422)
        self.assertEqual(self.client.post('/api/documents/'+doc['id']+'/extract?page=2',headers=self.headers).status_code,422)
    def test_empty_pdf_is_not_successful_evidence(self):
        doc=self.upload()
        r=self.client.post('/api/documents/'+doc['id']+'/extract?page=1',headers=self.headers)
        self.assertEqual(r.json()['result']['status'],'no_text')
        self.assertEqual(r.json()['result']['suggestions'],[])


DFP = """DFs Individuais / Balanço Patrimonial Passivo
(Reais Mil)
Último Exercício 31/12/2025 Penúltimo Exercício 31/12/2024
2.03.01 Capital Social Realizado 205.432.000 200.000.000
2.03.02 Reservas de Capital 3.322.000 -2.241.000"""

class DfpRules(unittest.TestCase):
    def test_scale_periods_and_scope(self):
        rows = dfp_balances(DFP)
        self.assertEqual([r['capital'] for r in rows], ['205432000000.00', '200000000000.00'])
        self.assertEqual([r['reporting_date'] for r in rows], ['2025-12-31', '2024-12-31'])
        self.assertEqual(rows[0]['date_kind'], 'accounting_balance')
        self.assertEqual(dfp_balances(DFP.replace('Individuais','Consolidadas'))[0]['scope'], 'Consolidadas')

    def test_ambiguous_or_unsupported_tables_are_not_guessed(self):
        for text in [DFP.replace('(Reais Mil)','(Reais milhões)'),
                     DFP.replace('31/12/2025','31/02/2025'),
                     DFP.replace('31/12/2025','31/12/2023'),
                     DFP.replace('205.432.000','205,43'),
                     DFP.replace('205.432.000','1.000.000.000'),
                     DFP.replace('2.03.02','2.03.03'),
                     DFP + DFP]:
            with self.subTest(text=text):
                self.assertEqual(dfp_balances(text), [])
