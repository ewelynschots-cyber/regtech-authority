"""Demonstração local isolada. Preparar: python -m src.platform.demo."""
import json
import time
from pathlib import Path
from src.platform.app import create_app

DIRECTORY = Path(__file__).resolve().parents[2] / 'outputs' / 'demo'
DATABASE = DIRECTORY / 'demo.db'
EMAIL = 'demo@regtech.test'
PASSWORD = 'demonstracao-local-2026'
app = create_app('sqlite:///'+str(DATABASE), demo=True)


def prepare():
    from fastapi.testclient import TestClient
    if DATABASE.exists():
        raise SystemExit('O banco de demonstração já existe. Reutilize-o; nenhum dado foi sobrescrito.')
    cases=json.loads((DIRECTORY/'scenarios.json').read_text())
    for case in cases:
        if not (DIRECTORY/case['file']).is_file():
            raise SystemExit('Falta documento de demonstração: '+case['file'])
    started=time.perf_counter();summary=[]
    with TestClient(app) as client:
        def request(method,path,expected=200,**kwargs):
            result=client.request(method,path,**kwargs)
            if result.status_code!=expected:raise RuntimeError(str(result.status_code)+': '+result.text)
            return result.json()
        account=request('POST','/api/auth/register',201,json={'email':EMAIL,'password':PASSWORD,'organization':'DEMO — Organização Fictícia'})
        headers={'Authorization':'Bearer '+account['access_token']}
        def call(method,path,expected=200,**kwargs):return request(method,path,expected,headers=headers,**kwargs)
        for case in cases:
            company=call('POST','/api/companies',201,json={'name':case['name'],'cnpj':case['cnpj']})
            cid=company['id'];base='/api/companies/'+cid
            doc=call('POST',base+'/documents?filename='+case['file'],201,content=(DIRECTORY/case['file']).read_bytes())
            call('POST','/api/documents/'+doc['id']+'/reviews',201,json={'decision':'examined','rationale':'Conferência funcional de documento inteiramente fictício; sem autenticidade ou valor probatório.','page':1})
            ex=call('POST','/api/documents/'+doc['id']+'/extract-dre?page=1',201)
            assert ex['result']['status']=='ready',ex
            dre=call('POST',base+'/dre/dfp',201,json={'extraction_id':ex['id'],'reference':case['name']+' — DRE fictícia 2024/2025','confirmed':True,'notes':'DEMONSTRAÇÃO. Valores presumidos para testar o fluxo; não representa contabilidade real. '+case['purpose'],'values':[{r['account']:r['values'][i] for r in ex['result']['rows']} for i in range(2)]})
            assert dre['assessment']['periods'][-1]['values']['net_profit']==case['expected_profit_2025']
            mismatches=[c for p in dre['assessment']['periods'] for c in p['reconciliation'] if c['status']=='mismatch']
            assert bool(mismatches)==bool(case['mismatch'])
            call('POST','/api/dre/'+dre['id']+'/reviews',201,json={'decision':'request_information' if case['mismatch'] else 'approve','rationale':'DECISÃO SIMULADA para testar o protótipo. '+case['purpose']+' Não representa aprovação de crédito ou parecer contábil.'})
            records=[{'effective_date':date,'capital':str(capital),'reference':'Documento fictício '+case['file']+', página 2','excerpt':'DADOS FICTÍCIOS. Capital social presumido de R$ '+str(capital)+' com vigência '+date+'.','document_id':doc['id'],'page':2,'origin':case['origin'] if i else 'unknown','origin_reference':case['support'] if i else ''} for i,(date,capital) in enumerate(zip(case['dates'],case['capital']))]
            capital=call('POST',base+'/capital',201,json={'title':case['name']+' — capital simulado','records':records,'dre_id':dre['id'],'notes':'DEMONSTRAÇÃO. '+case['purpose'],'missing_documents':case['missing']})
            alerts=[a['code'] for a in capital['assessment']['alerts']]
            assert ('rapid_increase' in alerts)==(case['key']=='horizonte')
            assert ('origin_not_supported' in alerts)==(case['key']=='horizonte')
            call('POST','/api/capital/'+capital['id']+'/reviews',201,json={'decision':case['review'],'rationale':'ENCAMINHAMENTO SIMULADO. '+case['purpose']+' '+case['missing']})
            # O mesmo conteúdo oferecido pela exportação da interface.
            for kind,record in [('dre',dre),('capital',capital)]:
                export=call('GET','/api/'+kind+'/'+record['id'])
                assert len(export['reviews'])==1
                (DIRECTORY/(case['key']+'-'+kind+'.json')).write_text(json.dumps(export,ensure_ascii=False,indent=2))
            blocked=client.post(base+'/reports',headers=headers)
            assert blocked.status_code==403,blocked.text
            assert call('GET',base+'/reports')==[]
            summary.append({'scenario':case['key'],'company':case['name'],'profit_2025':case['expected_profit_2025'],'dre_mismatches':len(mismatches),'capital_alerts':alerts,'external_queries':'blocked','document_pages':doc['pages']})
        html=client.get('/').text
        assert 'DEMONSTRAÇÃO — DADOS FICTÍCIOS' in html
        assert '<button id="consult" disabled' in html
    result={'data_kind':'entirely_fictional','duration_seconds':round(time.perf_counter()-started,3),'cases':summary}
    (DIRECTORY/'validation.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':prepare()
