import copy
import hashlib
import json
import unittest
from datetime import date, timedelta
from unittest.mock import AsyncMock
from pydantic import ValidationError
from sqlalchemy import update
from src.platform import storage as db
from src.platform.app import create_app
from src.platform.diligence import DiligenceProfile, Person, parse_pep, pep_candidates, address_matches, assess_diligence, DiligenceReview
import test_documents

CPF='52998224725'
CSV='nome;cpf;cargo;orgao;inicio;fim_exposicao\nPessoa Fictícia Teste;52998224725;Cargo fictício;Órgão fictício;2025-01-01;2030-01-01\n'


def profile():
 return {'activity':'Atividade fictícia','address':{'street':'Av. das Flores','number':'100','complement':'Sala 1','city':'Cidade fictícia','state':'SP','postal_code':'01001000'},'persons':[{'name':'Pessoa Fictícia Teste','cpf':CPF,'birth_date':'1980-01-01','roles':['owner','ubo'],'ownership_percent':'100','pep_declaration':'no'}]}


class DiligenceRules(unittest.TestCase):
 def test_person_validation_and_documentary_not_automatic(self):
  p=Person.model_validate(profile()['persons'][0]);self.assertEqual(p.cpf,CPF);self.assertEqual(p.identity_status,'pending')
  for patch in [{'cpf':'12345678900'},{'cpf':'11111111111'},{'birth_date':'2999-01-01'},{'roles':[]},{'roles':['owner','owner']},{'identity_status':'reviewed'},{'pep_declaration':'yes'},{'ownership_percent':'101'}]:
   with self.subTest(patch=patch),self.assertRaises(ValidationError):Person.model_validate(profile()['persons'][0]|patch)
  p=profile();p['persons']*=2
  with self.assertRaises(ValidationError):DiligenceProfile.model_validate(p)
  p=profile();p['ownership_status']='declared_complete'
  with self.assertRaises(ValidationError):DiligenceProfile.model_validate(p)

 def test_source_formats_mask_dates_and_limits(self):
  r=parse_pep(CSV);self.assertEqual(r[0]['cpf'],CPF)
  header='CPF;Nome_PEP;Sigla_Função;Descrição_Função;Nível_Função;Nome_Órgão;Data_Início_Exercício;Data_Fim_Exercício;Data_Fim_Carência\n'
  parsed=parse_pep(header+'***.982.247-**;Pessoa Fictícia Teste;ABC;Cargo;1;Órgão;01/01/2025;;01/01/2030\n')
  self.assertEqual(parsed[0]['cpf'],'***982247**');self.assertEqual(parsed[0]['start'],'2025-01-01')
  for text in [CSV.replace('fim_exposicao','x'),CSV.replace('2030-01-01','2020-01-01'),CSV.replace(CPF,'11111111111'),CSV.replace(CPF,'***.***.247-**'),CSV.replace('2025-01-01','2025-02-31'),'nome;nome\na;b',CSV.splitlines()[0]+'\n']:
   with self.subTest(text=text),self.assertRaises(ValueError):parse_pep(text)

 def test_pep_names_masked_conflicting_cpf_and_dates(self):
  p=profile()['persons'][0];today=date(2026,9,28)
  self.assertEqual(pep_candidates(p,parse_pep(CSV),today)[0]['basis'],'cpf_exact')
  masked=CSV.replace(CPF,'***982247**');self.assertEqual(pep_candidates(p,parse_pep(masked),today)[0]['basis'],'name_masked_cpf')
  other=CSV.replace(CPF,'11144477735');self.assertEqual(pep_candidates(p,parse_pep(other),today)[0]['basis'],'name_cpf_conflict')
  self.assertEqual(pep_candidates(p,parse_pep(CSV.replace(CPF,'')),today)[0]['basis'],'name_only')
  self.assertEqual(pep_candidates(p,parse_pep(CSV.replace('Pessoa Fictícia Teste','Outro nome')),today)[0]['name_agrees'],False)
  self.assertEqual(pep_candidates(p,parse_pep(masked.replace('Pessoa Fictícia Teste','Outro nome')),today),[])
  self.assertEqual(pep_candidates(p,parse_pep(CSV.replace('2030-01-01','2025-05-01')),today)[0]['period_status'],'past_exposure')
  self.assertEqual(pep_candidates(p,parse_pep(CSV.replace('2025-01-01','2027-01-01')),today)[0]['period_status'],'future_start')
  self.assertEqual(pep_candidates(p,parse_pep(CSV.replace('2030-01-01','')),today)[0]['period_status'],'unknown_dates')

 def test_address_normalization_and_units(self):
  p=DiligenceProfile.model_validate(profile()).model_dump(mode='json');a=p['address'];other={'company_id':'other','address':a|{'street':'Avenida das Flores'}}
  self.assertEqual(address_matches(p,[other])[0]['match_type'],'same_unit')
  for patch,result in [({'complement':'Sala 2'},'different_units'),({'complement':''},'unit_unknown'),({'postal_code':'02002000'},'postal_conflict')]:
   self.assertEqual(address_matches(p,[other|{'address':other['address']|patch}])[0]['match_type'],result)
  for patch in [{'number':'200'},{'city':'Outra Cidade'},{'number':'S/N'}]:self.assertEqual(address_matches(p,[other|{'address':a|patch}]),[])
  self.assertEqual(address_matches(p|{'address':a|{'number':''}},[other]),[])

 def test_missing_source_stale_and_no_match_not_clearance(self):
  p=DiligenceProfile.model_validate(profile()).model_dump(mode='json');today=date(2026,9,28)
  r=assess_diligence(p,[],None,[],today,90);self.assertEqual(r['kyc'][0]['pep']['status'],'not_checked')
  source={'data_date':'2020-01-01','kind':'user_provided'}
  r=assess_diligence(p,[],source,parse_pep(CSV.replace('Pessoa Fictícia Teste','Outra Pessoa').replace(CPF,'11144477735')),today,90)
  self.assertEqual(r['kyc'][0]['pep']['status'],'no_match_in_source')
  self.assertTrue(any('excede' in x for x in r['kyb_findings']))
  self.assertTrue(r['kyc'][0]['pending'])


class DiligenceApi(unittest.TestCase):
 setUp=test_documents.DocumentTests.setUp
 tearDown=test_documents.DocumentTests.tearDown
 register=test_documents.DocumentTests.register
 company_for=test_documents.DocumentTests.company_for
 upload=test_documents.DocumentTests.upload
 def post(self,path,data,headers=None):return self.client.post(path,headers=headers or self.headers,json=data)
 def source(self):
  r=self.post('/api/pep/sources',{'label':'Base de teste','reference':'Fixture controlada','data_date':date.today().isoformat(),'kind':'user_provided','content':CSV});self.assertEqual(r.status_code,201,r.text);return r.json()
 def save(self,company=None,data=None):
  r=self.post('/api/companies/'+(company or self.company)+'/diligence/profiles',data or profile());self.assertEqual(r.status_code,201,r.text);return r.json()
 def run_report(self,p,source=None,company=None):return self.post('/api/companies/'+(company or self.company)+'/diligence/reports',{'profile_id':p['id'],'pep_source_id':source['id'] if source else None})
 def test_full_flow_snapshots_reviews_and_isolation(self):
  s=self.source();p=self.save();other=self.save(self.othercompany)
  r=self.run_report(p,s);self.assertEqual(r.status_code,201,r.text);report=r.json();self.assertEqual(len(report['assessment']['address_matches']),1)
  self.assertEqual(report['assessment']['kyc'][0]['pep']['candidates'][0]['basis'],'cpf_exact')
  self.assertEqual(report['evidence_sha256'],hashlib.sha256(json.dumps(report['input'],ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest())
  base='/api/diligence/reports/'+report['id']
  for resolution in ('unresolved','false_positive'):
   r=self.post(base+'/reviews',{'decision':'record_review','rationale':'Conferência simulada da correspondência.','person_index':0,'candidate_index':0,'pep_resolution':resolution,'evidence_reference':'Documento de teste, p. 1'});self.assertEqual(r.status_code,201,r.text)
  detail=self.client.get(base,headers=self.headers).json();self.assertEqual(len(detail['reviews']),2);self.assertEqual(detail['input'],report['input'])
  changed=profile();changed['address']['number']='999';self.save(self.othercompany,changed)
  fresh=self.run_report(p,s).json();self.assertEqual(fresh['assessment']['address_matches'],[])
  self.assertEqual(len(self.client.get(base,headers=self.headers).json()['assessment']['address_matches']),1)
  foreign=self.company_for(self.other,'33000167000101')
  self.post('/api/companies/'+foreign+'/diligence/profiles',profile(),self.other)
  self.assertEqual(self.run_report(p,s).json()['input']['compared_profiles'],1)
  self.assertEqual(self.client.get(base,headers=self.other).status_code,404)
  self.assertEqual(self.post(base+'/reviews',{'decision':'investigate','rationale':'Tentativa entre organizações.'},self.other).status_code,404)
  self.assertEqual(self.run_report(p,s,self.othercompany).status_code,422)
  self.assertEqual(self.post('/api/companies/'+foreign+'/diligence/reports',{'profile_id':p['id'],'pep_source_id':s['id']},self.other).status_code,404)
  self.assertEqual(self.client.get('/api/pep/sources',headers=self.other).json(),[])
  self.assertEqual(self.client.get('/api/companies/'+self.company+'/diligence/profiles',headers=self.other).status_code,404)
  actions=[r['action'] for r in self.client.get('/api/audit',headers=self.headers).json()];self.assertIn('pep_source_imported',actions);self.assertIn('diligence_review_recorded',actions)
 def test_document_links_confirmation_and_integrity(self):
  d=self.upload();p=profile();p['persons'][0].update(identity_status='reviewed',evidence={'document_id':d['id'],'page':1,'reference':'Documento sintético examinado.'})
  saved=self.save(data=p);self.assertEqual(self.run_report(saved).status_code,201)
  r=self.post('/api/companies/'+self.othercompany+'/diligence/profiles',p);self.assertEqual(r.status_code,422)
  p['persons'][0]['evidence']['page']=2;self.assertEqual(self.post('/api/companies/'+self.company+'/diligence/profiles',p).status_code,422)
  with self.app.state.engine.begin() as c:c.execute(update(db.documents).where(db.documents.c.id==d['id']).values(content=b'tampered'))
  self.assertEqual(self.run_report(saved).status_code,409)
 def test_source_rejection_and_tamper(self):
  p=self.save();s=self.source()
  with self.app.state.engine.begin() as c:c.execute(update(db.pep_sources).where(db.pep_sources.c.id==s['id']).values(rows_json='[]'))
  self.assertEqual(self.run_report(p,s).status_code,409)
  r=self.post('/api/pep/sources',{'label':'Base fictícia','reference':'Fixture','data_date':date.today().isoformat(),'kind':'demo','content':CSV});self.assertEqual(r.status_code,422)
  r=self.post('/api/pep/sources',{'label':'Base','reference':'Fixture','data_date':(date.today()+timedelta(days=1)).isoformat(),'kind':'user_provided','content':CSV});self.assertEqual(r.status_code,422)
 def test_review_requires_real_candidate_and_evidence(self):
  p=self.save();r=self.run_report(p,self.source()).json();base='/api/diligence/reports/'+r['id']+'/reviews'
  body={'decision':'record_review','rationale':'Conferência documental simulada.','person_index':0,'candidate_index':0,'pep_resolution':'confirmed'}
  self.assertEqual(self.post(base,body).status_code,422)
  self.assertEqual(self.post(base,body|{'evidence_reference':'Doc. 1','candidate_index':2}).status_code,422)
  self.assertEqual(self.post(base,body|{'evidence_reference':'Doc. 1'}).status_code,201)
