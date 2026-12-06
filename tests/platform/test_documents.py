import hashlib
from io import BytesIO
import unittest
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from sqlalchemy import update
from src.platform.app import create_app
from src.platform import storage as db
from test_capital import data


def pdf(encrypted=False):
    writer=PdfWriter();writer.add_blank_page(width=300,height=300)
    if encrypted: writer.encrypt('secret')
    out=BytesIO();writer.write(out);return out.getvalue()

class DocumentTests(unittest.TestCase):
    def setUp(self):
        self.app=create_app('sqlite://');self.client=TestClient(self.app);self.client.__enter__()
        self.headers=self.register('one@example.test');self.other=self.register('two@example.test')
        self.company=self.company_for(self.headers,'00000000000191');self.othercompany=self.company_for(self.headers,'27977293000118')
        self.path='/api/companies/'+self.company+'/documents'
    def tearDown(self): self.client.__exit__(None,None,None)
    def register(self,email):
        r=self.client.post('/api/auth/register',json={'email':email,'password':'senha-longa-de-teste','organization':'Teste PDFs'})
        return {'Authorization':'Bearer '+r.json()['access_token']}
    def company_for(self,headers,cnpj):
        return self.client.post('/api/companies',headers=headers,json={'name':'Empresa teste','cnpj':cnpj}).json()['id']
    def upload(self):
        r=self.client.post(self.path,params={'filename':'ato.pdf'},headers=self.headers,content=pdf())
        self.assertEqual(r.status_code,201,r.text);return r.json()
    def test_preserve_exact_bytes_review_and_access(self):
        d=self.upload();path='/api/documents/'+d['id']
        self.assertEqual(d['pages'],1);self.assertEqual(d['sha256'],hashlib.sha256(pdf()).hexdigest())
        self.assertNotIn('content',d)
        r=self.client.get(path+'/download',headers=self.headers)
        self.assertEqual(r.content,pdf());self.assertIn('attachment',r.headers['content-disposition'])
        self.assertEqual(r.headers['cache-control'],'no-store')
        for decision in ['request_information','examined']:
            r=self.client.post(path+'/reviews',headers=self.headers,json={'decision':decision,'rationale':'Conferência fictícia do documento.','page':1})
            self.assertEqual(r.status_code,201)
        self.assertEqual(len(self.client.get(path,headers=self.headers).json()['reviews']),2)
        self.assertEqual(self.client.post(path+'/reviews',headers=self.headers,json={'decision':'examined','rationale':'Página inexistente no arquivo.','page':2}).status_code,422)
        for url in [path,path+'/download',self.path]:
            self.assertEqual(self.client.get(url,headers=self.other).status_code,404)
            self.assertIn(self.client.get(url).status_code,[401,403])
        self.assertEqual(self.client.post(path+'/reviews',headers=self.other,json={'decision':'examined','rationale':'Conferência sem autorização.'}).status_code,404)
        self.assertEqual(self.client.delete(path,headers=self.headers).status_code,405)
        self.assertEqual(self.client.get(self.path+'?offset=1',headers=self.headers).json(),[])
    def test_reject_invalid_encrypted_large_and_names(self):
        for name,content,status in [('bad.pdf',b'not a pdf',422),('broken.pdf',b'%PDF-1.7\n%%EOF',422),('locked.pdf',pdf(True),422),('../bad.pdf',pdf(),422),('bad.txt',pdf(),422),('large.pdf',b'x'*(20*1024*1024+1),413)]:
            with self.subTest(name=name):
                r=self.client.post(self.path,params={'filename':name},headers=self.headers,content=content)
                self.assertEqual(r.status_code,status,r.text)
        self.assertEqual(self.client.get(self.path,headers=self.headers).json(),[])
    def test_links_pages_snapshot_and_integrity(self):
        d=self.upload();payload=data();payload['records'][1].update(document_id=d['id'],page=1);payload['missing_documents']='DMPL assinada'
        path='/api/companies/'+self.company+'/capital'
        r=self.client.post(path,headers=self.headers,json=payload);self.assertEqual(r.status_code,201,r.text)
        report=r.json();self.assertEqual(report['input']['documents'][d['id']]['sha256'],d['sha256'])
        self.assertEqual(report['input']['missing_documents'],'DMPL assinada')
        payload['records'][1]['page']=2
        self.assertEqual(self.client.post(path,headers=self.headers,json=payload).status_code,422)
        payload['records'][1]['page']=1
        self.assertEqual(self.client.post('/api/companies/'+self.othercompany+'/capital',headers=self.headers,json=payload).status_code,422)
        othercompany=self.company_for(self.other,'00000000000191')
        self.assertEqual(self.client.post('/api/companies/'+othercompany+'/capital',headers=self.other,json=payload).status_code,404)
        with self.app.state.engine.begin() as conn:
            conn.execute(update(db.documents).where(db.documents.c.id==d['id']).values(content=b'tampered'))
        self.assertEqual(self.client.get('/api/documents/'+d['id']+'/download',headers=self.headers).status_code,409)
        self.assertEqual(self.client.post(path,headers=self.headers,json=payload).status_code,409)


class DocumentPageLimits(unittest.TestCase):
    def test_page_boundary(self):
        from src.platform.documents import validate_pdf
        writer = PdfWriter()
        for _ in range(300):
            writer.add_blank_page(width=100, height=100)
        out = BytesIO(); writer.write(out)
        self.assertEqual(validate_pdf(out.getvalue()), 300)
        writer.add_blank_page(width=100, height=100)
        out = BytesIO(); writer.write(out)
        with self.assertRaises(ValueError):
            validate_pdf(out.getvalue())
