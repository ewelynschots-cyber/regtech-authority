import asyncio
import copy
import io
import json
import unittest
import zipfile
from datetime import date, timedelta
from unittest.mock import AsyncMock, patch
import httpx
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import select
from src.platform.app import create_app
from src.platform import storage as db
from src.platform.financial_risk import BackingInput, IssuerInput, assess_backing, assess_issuer
from src.platform.public_financial import fetch_issuer, fetch_fund, published_quarters, map_metrics, PublicSourceError

TODAY=date.today(); CNPJ='00000000000191'; OTHER='27977293000118'; THIRD='33000167000101'; FOURTH='60701190000104'
def backing():
 return {'fund_name':'Fundo fictício','fund_cnpj':OTHER,'share_class':'Classe fictícia','portfolio_reference':'Carteira teste',
  'as_of':str(TODAY),'receivables':[{'identifier':'NF 1','debtor_cnpj':OTHER,'amount':'1000','issued_on':str(TODAY-timedelta(days=10)),'due_on':str(TODAY+timedelta(days=30))}]}
def offer():return {'reference':'Oferta teste','observed_on':str(TODAY),'cdi_percent':'140','term_days':365,'liquidity':'maturity'}
def issuer():return {'conglomerate':'Conglomerado teste','investment_brl':'1000','exposure_brl':'2000','exposure_limit_brl':'1500','exposure_reference':'Posição fictícia de teste','financial_scope':'Individual: dados fictícios','offer':offer()}

class Rules(unittest.TestCase):
 def test_missing_is_not_clearance(self):
  r=assess_backing(BackingInput.model_validate(backing()),{'cnpj':CNPJ},TODAY)
  self.assertEqual(r['incomplete_brl'],'1000');self.assertEqual(r['documentary_checks_complete_brl'],'0')
  self.assertIn('backing_missing',{f['code'] for f in r['findings']})
  self.assertNotIn('score',r)
 def test_duplicate_all_occurrences_excluded_and_installments_distinct(self):
  d=backing();r=d['receivables'][0];r.update(document_amount='1000',evidence={'document_id':'doc','page':1},assignment_reference='Cessão de teste')
  check={'status':'reviewed','checked_on':str(TODAY),'independent':True,'evidence':{'document_id':'doc','page':1,'reference':'Conferência independente de teste'}}
  r.update(existence=check,ownership=check)
  d['receivables'].append(copy.deepcopy(r));out=assess_backing(BackingInput.model_validate(d),{},TODAY)
  self.assertEqual(out['documentary_checks_complete_brl'],'0');self.assertTrue(all(not r['documentary_checks_complete'] for r in out['items']))
  d['receivables'][1]['installment']='2'
  self.assertEqual(assess_backing(BackingInput.model_validate(d),{},TODAY)['documentary_checks_complete_brl'],'2000')
 def test_mismatch_paid_disputed_and_stale(self):
  d=backing();d['receivables'][0].update(document_amount='900',settlement='paid',existence={'checked_on':str(TODAY-timedelta(days=181))})
  codes={f['code'] for f in assess_backing(BackingInput.model_validate(d),{},TODAY)['findings']}
  self.assertTrue({'amount_mismatch','paid_in_portfolio','existence_stale'}<=codes)
 def test_invalid_inputs(self):
  for patch_data in [{'amount':'NaN'},{'amount':'Infinity'},{'amount':'0'},{'amount':'1.001'},{'debtor_cnpj':'123'},{'issued_on':str(TODAY+timedelta(days=1))}]:
   with self.subTest(patch_data=patch_data),self.assertRaises(ValidationError):BackingInput.model_validate(backing()|{'receivables':[backing()['receivables'][0]|patch_data]})
 def test_140_alone_no_fraud_conclusion(self):
  r=assess_issuer(IssuerInput.model_validate(issuer()),{'cnpj':CNPJ},TODAY)
  codes={f['code'] for f in r['findings']}
  self.assertNotIn('rate_outlier',codes);self.assertIn('comparables_insufficient',codes);self.assertIn('financial_missing',codes)
 def test_comparison_needs_three_distinct_external_issuers(self):
  d=issuer();d['peers']=[offer()|{'issuer_cnpj':c,'cdi_percent':'110'} for c in [OTHER,THIRD,FOURTH]]
  r=assess_issuer(IssuerInput.model_validate(d),{'cnpj':CNPJ},TODAY)
  self.assertEqual(r['benchmark_cdi_percent'],'110');self.assertEqual(r['gap_percentage_points_of_cdi'],'30');self.assertIn('rate_outlier',{f['code'] for f in r['findings']})
  for peers in [[d['peers'][0]]*3,[d['peers'][0]|{'liquidity':'daily'},*d['peers'][1:]],[d['peers'][0]|{'issuer_cnpj':CNPJ},*d['peers'][1:]]]:
   r=assess_issuer(IssuerInput.model_validate(d|{'peers':peers}),{'cnpj':CNPJ},TODAY)
   self.assertIsNone(r['benchmark_cdi_percent'])
 def test_financial_trend_and_missing_not_zero(self):
  d=issuer();d['periods']=[{'as_of':str(TODAY-timedelta(days=90)),'reference':'Referência anterior','deposits':'100','equity':'50','capital_ratio_percent':'15'},
   {'as_of':str(TODAY),'reference':'Referência atual','deposits':'200','equity':'40','capital_ratio_percent':'12','net_income':'-5'}]
  r=assess_issuer(IssuerInput.model_validate(d),{'cnpj':CNPJ},TODAY)
  self.assertTrue({'funding_equity_divergence','loss','capital_ratio_decline','problem_assets_percent_missing'}<={f['code'] for f in r['findings']})
  with self.assertRaises(ValidationError):IssuerInput.model_validate(d|{'periods':[d['periods'][0]]*2})
 def test_exposure_not_investment_and_numeric_validation(self):
  for p in [{'investment_brl':'3000'},{'exposure_limit_brl':'0'},{'rate_gap_pp':'NaN'}]:
   with self.assertRaises(ValidationError):IssuerInput.model_validate(issuer()|p)

class PublicSources(unittest.TestCase):
 def test_publication_lag(self):
  self.assertEqual(str(published_quarters(date(2026,10,15))[0]),'2026-06-30')
  self.assertEqual(str(published_quarters(date(2026,2,1))[0]),'2025-09-30')
 def test_unit_mapping_is_explicit_and_ambiguous_never_guessed(self):
  mapped,notices=map_metrics([{'NomeColuna':'Patrimônio Líquido','Saldo':'12.34','DescricaoColuna':'Em milhares de reais'},
   {'NomeColuna':'Depósitos','Saldo':'100','DescricaoColuna':'Sem unidade'},
   {'NomeColuna':'Índice de Basileia','Saldo':'15.5','Unidade':'%'}])
  self.assertEqual(mapped['equity'],'12340.00');self.assertEqual(mapped['capital_ratio_percent'],'15.5');self.assertNotIn('deposits',mapped);self.assertTrue(notices)
  mapped,_=map_metrics([{'NomeColuna':'Depósitos','Saldo':'100','Unidade':'Reais'}]*2)
  self.assertNotIn('deposits',mapped)
 def test_issuer_official_responses_and_root_validation(self):
  def handler(req):
   ym=req.url.params['@AnoMes']
   if 'IfDataCadastro' in str(req.url):return httpx.Response(200,json={'value':[{'CodInst':CNPJ[:8],'NomeInstituicao':'Banco teste','Data':ym}]})
   report=req.url.params['@Relatorio'].strip("'")
   row={'CodInst':CNPJ[:8],'AnoMes':ym,'TipoInstituicao':3,'NumeroRelatorio':report,'Saldo':'123.45'}
   row.update({'NomeColuna':'Patrimônio Líquido','Conta':'140246'} if report=='1' else {'NomeColuna':'Depósitos \n(a)','Conta':'140228'})
   return httpx.Response(200,json={'value':[row]})
  async def run():
   async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:return await fetch_issuer(CNPJ,c,TODAY)
  r=asyncio.run(run());self.assertEqual(len(r['suggestions']['periods']),2);self.assertEqual(r['suggestions']['periods'][0]['deposits'],'123.45')
  json.dumps(r)

 def test_official_contract_preserves_reais_without_guessing_other_fields(self):
  rows=[{'TipoInstituicao':3,'NumeroRelatorio':'1','Conta':'140246','NomeColuna':'Patrimônio Líquido','DescricaoColuna':'[6000000004]+ [7000000003]+ [8000000002]','Saldo':'181333104561.84'},
        {'TipoInstituicao':3,'NumeroRelatorio':'1','Conta':'141870','NomeColuna':'Lucro Líquido','DescricaoColuna':'[7000000003] + [8000000002] - [8195600001]','Saldo':'6216055845.3'},
        {'TipoInstituicao':3,'NumeroRelatorio':'3','Conta':'140228','NomeColuna':'Depósitos \n(a)','DescricaoColuna':'[4100000009]','Saldo':'946578045792.99'},
        {'TipoInstituicao':3,'NumeroRelatorio':'1','Conta':'140239','NomeColuna':'Captações','Saldo':'1974660924020.46'}]
  result,_=map_metrics(rows,official_ifdata=True)
  self.assertEqual(result,{'equity':'181333104561.84','net_income':'6216055845.3','deposits':'946578045792.99'})
  self.assertEqual(rows[0].get('Unidade'),None)
  for change in ({'NomeColuna':'Ativo Total'},{'Conta':'other'},{'TipoInstituicao':1},{'Unidade':'R$ mil'}):
   with self.subTest(change=change):
    result,_=map_metrics([rows[0]|change],official_ifdata=True)
    self.assertNotIn('equity',result)

 def test_official_rejects_wrong_scope_or_period(self):
  for change in ({'AnoMes':'200003'},{'TipoInstituicao':1},{'CodInst':'99999999'},{'NumeroRelatorio':'4'}):
   def handler(req):
    ym=req.url.params['@AnoMes']
    if 'IfDataCadastro' in str(req.url):return httpx.Response(200,json={'value':[{'CodInst':CNPJ[:8],'Data':ym}]})
    report=req.url.params['@Relatorio'].strip("'")
    return httpx.Response(200,json={'value':[{'CodInst':CNPJ[:8],'AnoMes':ym,'TipoInstituicao':3,'NumeroRelatorio':report}|change]})
   async def run():
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
     with self.assertRaises(PublicSourceError):await fetch_issuer(CNPJ,c,TODAY)
   asyncio.run(run())

 def test_bank_balance_above_one_trillion_remains_exact(self):
  from src.platform.financial_risk import FinancialPeriod
  value='2461086914237.77'
  data=FinancialPeriod.model_validate({'as_of':str(TODAY),'reference':'Referência bancária de teste','deposits':value,'equity':'-1.23'})
  self.assertEqual(str(data.deposits),value)
 def test_failure_no_synthetic_data(self):
  async def run():
   async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r:httpx.Response(503))) as c:
    with self.assertRaises(PublicSourceError):await fetch_issuer(CNPJ,c,TODAY)
  asyncio.run(run())
 def test_cvm_fund_and_classes(self):
  raw=io.BytesIO()
  with zipfile.ZipFile(raw,'w') as z:
   z.writestr('registro_fundo.csv','CNPJ_Fundo;ID_Registro_Fundo;Denominacao_Social\n27.977.293/0001-18;1;Fundo teste\n')
   z.writestr('registro_classe.csv','ID_Registro_Fundo;CNPJ_Classe;Denominacao_Social\n1;00000000000191;Classe teste\n2;123;Outra classe\n')
  async def run():
   async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r:httpx.Response(200,content=raw.getvalue()))) as c:return await fetch_fund(OTHER,c)
  r=asyncio.run(run());self.assertEqual(r['suggestions']['fund_name'],'Fundo teste');self.assertEqual(len(r['classes']),1)

class FinancialAPI(unittest.TestCase):
 def setUp(self):
  self.app=create_app('sqlite://');self.c=TestClient(self.app);self.c.__enter__();self.h=self.register('one@test.test');self.company=self.create_company(self.h)
 def tearDown(self):self.c.__exit__(None,None,None)
 def register(self,email):
  r=self.c.post('/api/auth/register',json={'organization':'Teste','email':email,'password':'senha-muito-longa-teste'})
  return {'Authorization':'Bearer '+r.json()['access_token']}
 def create_company(self,h,cnpj=CNPJ):return self.c.post('/api/companies',headers=h,json={'name':'Empresa teste','cnpj':cnpj}).json()['id']
 def create(self,kind='backing',data=None):
  r=self.c.post('/api/companies/'+self.company+'/financial/'+kind,headers=self.h,json=data or (backing() if kind=='backing' else issuer()))
  self.assertEqual(r.status_code,201,r.text);return r.json()
 def test_both_complete_flow_reviews_export_history(self):
  for kind in ['backing','issuer']:
   r=self.create(kind);path='/api/financial/'+r['id']
   for n in range(2):self.assertEqual(self.c.post(path+'/reviews',headers=self.h,json={'decision':'investigate','rationale':'Revisão de teste número '+str(n),'evidence_reference':'Fonte de teste examinada'}).status_code,201)
   exported=self.c.get(path+'/export',headers=self.h);self.assertEqual(exported.status_code,200);self.assertEqual(len(exported.json()['reviews']),2)
   self.assertIn('attachment',exported.headers['content-disposition'])
   history=self.c.get('/api/companies/'+self.company+'/financial/'+kind+'?limit=1',headers=self.h).json();self.assertEqual(history[0]['id'],r['id'])
   self.assertEqual(self.c.get(path).status_code,401)
 def test_tenant_isolation_and_invalid_page(self):
  r=self.create();other=self.register('two@test.test')
  for suffix in ['', '/export']:
   self.assertEqual(self.c.get('/api/financial/'+r['id']+suffix,headers=other).status_code,404)
  self.assertEqual(self.c.get('/api/companies/'+self.company+'/financial/backing',headers=other).status_code,404)
  d=backing();d['receivables'][0]['evidence']={'document_id':'missing','page':1}
  self.assertEqual(self.c.post('/api/companies/'+self.company+'/financial/backing',headers=self.h,json=d).status_code,404)
 def test_tampering_report_and_review_detected(self):
  r=self.create();path='/api/financial/'+r['id']
  with self.app.state.engine.begin() as c:c.execute(db.financial_reports.update().where(db.financial_reports.c.id==r['id']).values(assessment_json='{}'))
  self.assertEqual(self.c.get(path,headers=self.h).status_code,409)
  r=self.create();path='/api/financial/'+r['id'];review=self.c.post(path+'/reviews',headers=self.h,json={'decision':'investigate','rationale':'Revisão de teste','evidence_reference':'Fonte de teste'}).json()
  with self.app.state.engine.begin() as c:c.execute(db.financial_reviews.update().where(db.financial_reviews.c.id==review['id']).values(input_json='{}'))
  self.assertEqual(self.c.get(path+'/export',headers=self.h).status_code,409)
 def test_public_source_snapshot_and_cross_link_rejected(self):
  payload={'source':'Teste BCB','queried_at':str(TODAY),'requested_cnpj':CNPJ,'suggestions':{'periods':[]},'notices':[]}
  with patch('src.platform.financial_routes.fetch_issuer',new=AsyncMock(return_value=payload)):
   r=self.c.post('/api/companies/'+self.company+'/financial/public/issuer',headers=self.h);self.assertEqual(r.status_code,201,r.text)
  source_id=r.json()['id'];report=self.create('issuer',issuer()|{'public_source_id':source_id})
  self.assertEqual(report['input']['public_source']['input'],payload)
  d=backing()|{'public_source_id':source_id}
  self.assertEqual(self.c.post('/api/companies/'+self.company+'/financial/backing',headers=self.h,json=d).status_code,422)
 def test_public_failure_and_demo_block(self):
  with patch('src.platform.financial_routes.fetch_issuer',new=AsyncMock(side_effect=PublicSourceError('Indisponível'))):
   self.assertEqual(self.c.post('/api/companies/'+self.company+'/financial/public/issuer',headers=self.h).status_code,502)
  with self.app.state.engine.connect() as c:self.assertEqual(len(list(c.execute(select(db.financial_public_sources)))),0)
  with TestClient(create_app('sqlite://',demo=True)) as c:
   token=c.post('/api/auth/register',json={'organization':'Teste','email':'demo@test.test','password':'senha-longa-de-teste'}).json()['access_token'];h={'Authorization':'Bearer '+token}
   company=c.post('/api/companies',headers=h,json={'name':'Teste','cnpj':CNPJ}).json()['id']
   self.assertEqual(c.post('/api/companies/'+company+'/financial/public/issuer',headers=h).status_code,403)
 def test_blank_review_invalid(self):
  r=self.create()
  self.assertEqual(self.c.post('/api/financial/'+r['id']+'/reviews',headers=self.h,json={'decision':'record_review','rationale':' '*20,'evidence_reference':' '*20}).status_code,422)

 def upload_finding_pdf(self, company=None):
  from pypdf import PdfWriter
  writer=PdfWriter();writer.add_blank_page(width=300,height=300)
  stream=io.BytesIO();writer.write(stream)
  response=self.c.post('/api/companies/'+(company or self.company)+'/documents',
   params={'filename':'suporte.pdf'},headers=self.h,content=stream.getvalue())
  self.assertEqual(response.status_code,201,response.text)
  return response.json()

 def test_finding_lifecycle_both_modules_preserves_original(self):
  document=self.upload_finding_pdf()
  for kind in ('backing','issuer'):
   original=self.create(kind);path='/api/financial/'+original['id']
   initial=self.c.get(path,headers=self.h).json()
   self.assertEqual(initial['follow_up']['pending'],len(original['assessment']['findings']))
   for revision,status in enumerate(('explained','investigate','pending')):
    response=self.c.post(path+'/findings/0/reviews',headers=self.h,json={
     'expected_revision':revision,'status':status,'rationale':'Providência documentada de teste',
     'evidence':{'document_id':document['id'],'page':1,'reference':'Referência de teste examinada'}})
    self.assertEqual(response.status_code,201,response.text)
   exported=self.c.get(path+'/export',headers=self.h).json()
   self.assertEqual(exported['assessment'],original['assessment'])
   self.assertEqual(exported['evidence_sha256'],original['evidence_sha256'])
   self.assertEqual(exported['finding_states'][0]['revision'],3)
   self.assertEqual(exported['finding_states'][0]['status'],'pending')
   history=exported['finding_states'][0]['history']
   self.assertEqual(history[0]['input']['document']['sha256'],document['sha256'])
   self.assertEqual(history[1]['input']['previous_event_sha256'],history[0]['evidence_sha256'])
   self.assertEqual(exported['follow_up']['explained'],0)

 def test_finding_concurrent_revision_rejected(self):
  report=self.create();path='/api/financial/'+report['id']+'/findings/0/reviews'
  data={'expected_revision':0,'status':'investigate','rationale':'Investigar documentos pendentes'}
  self.assertEqual(self.c.post(path,headers=self.h,json=data).status_code,201)
  self.assertEqual(self.c.post(path,headers=self.h,json=data).status_code,409)
  detail=self.c.get('/api/financial/'+report['id'],headers=self.h).json()
  self.assertEqual(len(detail['finding_states'][0]['history']),1)
  self.assertEqual(detail['follow_up']['investigate'],1)

 def test_finding_validation_and_access(self):
  report=self.create();path='/api/financial/'+report['id']+'/findings/'
  data={'expected_revision':0,'status':'investigate','rationale':'Providência documentada'}
  other=self.register('finding-other@test.test')
  self.assertEqual(self.c.post(path+'0/reviews',headers=other,json=data).status_code,404)
  self.assertEqual(self.c.post(path+'0/reviews',json=data).status_code,401)
  for index in (-1,999999):
   self.assertEqual(self.c.post(path+str(index)+'/reviews',headers=self.h,json=data).status_code,422)
  for patch_data in ({'status':'explained'},{'rationale':' '*20},{'expected_revision':True},{'expected_revision':-1}):
   self.assertEqual(self.c.post(path+'0/reviews',headers=self.h,json=data|patch_data).status_code,422)
  other_company=self.create_company(self.h,OTHER);document=self.upload_finding_pdf(other_company)
  explained=data|{'status':'explained','evidence':{'document_id':document['id'],'page':1,'reference':'Documento de outra empresa'}}
  self.assertEqual(self.c.post(path+'0/reviews',headers=self.h,json=explained).status_code,422)
  document=self.upload_finding_pdf();explained['evidence']['document_id']=document['id'];explained['evidence']['page']=2
  self.assertEqual(self.c.post(path+'0/reviews',headers=self.h,json=explained).status_code,422)

 def test_finding_rejects_tampered_document(self):
  report=self.create();document=self.upload_finding_pdf()
  with self.app.state.engine.begin() as c:
   c.execute(db.documents.update().where(db.documents.c.id==document['id']).values(content=b'adulterado'))
  data={'expected_revision':0,'status':'explained','rationale':'Conferência documentada',
        'evidence':{'document_id':document['id'],'page':1,'reference':'Referência documentada'}}
  self.assertEqual(self.c.post('/api/financial/'+report['id']+'/findings/0/reviews',headers=self.h,json=data).status_code,409)

 def test_finding_tampering_and_broken_sequence_block_export(self):
  for mode in ('tamper','missing'):
   report=self.create();path='/api/financial/'+report['id']
   data={'status':'investigate','rationale':'Investigar documentos pendentes'}
   for revision in range(2):
    self.assertEqual(self.c.post(path+'/findings/0/reviews',headers=self.h,json=data|{'expected_revision':revision}).status_code,201)
   table=db.financial_finding_events
   with self.app.state.engine.begin() as c:
    condition=(table.c.report_id==report['id']) & (table.c.revision==1)
    if mode=='tamper':c.execute(table.update().where(condition).values(input_json='{}'))
    else:c.execute(table.delete().where(condition))
   self.assertEqual(self.c.get(path+'/export',headers=self.h).status_code,409)
   self.assertEqual(self.c.post(path+'/findings/0/reviews',headers=self.h,json=data|{'expected_revision':2}).status_code,409)

 def test_old_report_starts_pending_without_events(self):
  first=self.create();path='/api/financial/'+first['id']
  self.c.post(path+'/findings/0/reviews',headers=self.h,json={'expected_revision':0,'status':'investigate','rationale':'Encaminhar para investigação'})
  second=self.create();detail=self.c.get('/api/financial/'+second['id'],headers=self.h).json()
  self.assertTrue(all(s['revision']==0 and s['status']=='pending' for s in detail['finding_states']))

class CSVAndGuarantee(unittest.TestCase):
 def test_csv_decimal_quotes_and_limits(self):
  from src.platform.financial_risk import parse_backing_csv, CSV_TEMPLATE
  csv=CSV_TEMPLATE+'"NF;1";1;27.977.293/0001-18;1000,50;2025-01-01;2025-02-01;;;open\n'
  row=parse_backing_csv(csv)[0];self.assertEqual(row['identifier'],'NF;1');self.assertEqual(row['amount'],'1000.50');self.assertIsNone(row['document_amount'])
  self.assertEqual(BackingInput.model_validate(backing()|{'original_csv':csv}).original_csv,csv)
  with_bom='\ufeff'+csv.replace('\n','\r\n')
  self.assertEqual(BackingInput.model_validate(backing()|{'original_csv':with_bom}).original_csv.encode('utf-8'),with_bom.encode('utf-8'))
  for content in [CSV_TEMPLATE,'wrong;header\n1;2\n',CSV_TEMPLATE+('x'*100001)]:
   with self.assertRaises(ValueError):parse_backing_csv(content)
 def test_fgc_ceiling_and_declared_history(self):
  from src.platform.financial_risk import FGCEstimate, estimate_fgc
  d={'investor_type':'individual','eligible_aggregate_balance_brl':'300000','guarantees_received_last_four_years_brl':'900000','reference':'Conferência fictícia de histórico','conditions_confirmed':True}
  r=estimate_fgc(FGCEstimate.model_validate(d));self.assertEqual(r['estimated_aggregate_coverage_brl'],'100000');self.assertEqual(r['eligible_balance_above_estimate_brl'],'200000')
  d['guarantees_received_last_four_years_brl']='1100000';self.assertEqual(estimate_fgc(FGCEstimate.model_validate(d))['estimated_aggregate_coverage_brl'],'0')
  with self.assertRaises(ValidationError):FGCEstimate.model_validate(d|{'conditions_confirmed':False})
