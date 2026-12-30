import pytest
from src.platform import integrated as mod
from src.platform.extraction import operation_candidates
from src.platform.antifraud import AntifraudInput

XML = """<NFe xmlns="http://www.portalfiscal.inf.br/nfe"><infNFe>
<ide><nNF>7</nNF><dhEmi>2026-12-10T09:00:00-03:00</dhEmi></ide>
<emit><CNPJ>94826157000114</CNPJ></emit>
<det><prod><vProd>156000.00</vProd><indTot>1</indTot></prod>
<imposto><ICMS><ICMS00><vICMS>100.00</vICMS></ICMS00></ICMS>
<IBSCBS><gIBSCBS><vIBS>10.00</vIBS><gCBS><vCBS>20.00</vCBS></gCBS></gIBSCBS></IBSCBS>
</imposto></det><total><ICMSTot><vProd>156000.00</vProd><vICMS>110.00</vICMS><vNF>156000.00</vNF></ICMSTot>
<IBSCBSTot><gIBS><vIBS>10.00</vIBS></gIBS><gCBS><vCBS>21.00</vCBS></gCBS></IBSCBSTot>
</total></infNFe></NFe>"""
CSV = """entry_id,date,account,debit,credit,counterparty,document_id
E1,2026-12-10,Estoque,120000,0,Orbe,7
E1,2026-12-10,Fornecedor,0,120000,Orbe,7"""


def test_arithmetic():
    data=AntifraudInput(contract=dict(purpose='Equipamentos industriais',value=120000,start='2026-12-01',
        end='2027-02-28'),nfe_xml=XML,ledger_csv=CSV,ledger_document='7')
    result=mod.reconcile(data,dict(cnpj='94826157000114'),[])
    assert {v['code'] for v in result['checks']}=={'tax_ICMS','tax_CBS','contract_xml','ledger_difference'}
    assert result['ledger']['status']=='balanced_in_scope'
    assert mod.ledger(CSV.replace('0,120000','0,120001'),'7')['findings']


@pytest.mark.parametrize('value',['<!DOCTYPE foo><foo/>','<bad/>',XML.replace('vNF>156000','vNF>NaN'),
                                  XML.replace('indTot>1','indTot>9')])
def test_bad_xml(value):
    with pytest.raises(ValueError):
        mod.fiscal(value)


@pytest.mark.parametrize('value',['NaN','1e999','-1','10.002'])
def test_bad_ledger(value):
    with pytest.raises(ValueError):
        mod.ledger(CSV.replace('120000',value),'7')


def test_extract():
    result=operation_candidates('Contrato R$ 120.000,00 Fatura R$ 156.000,00 94.826.157/0001-14 31/02/2026')
    assert result==dict(contract=['120000.00'],invoice=['156000.00'],cnpj=['94826157000114'])


def test_registry(monkeypatch):
    import httpx
    original=httpx.Client
    data={'taxId':'94826157000114','status':{'label':'Ativa'},'company':{'legalName':'Exemplo'}}
    mock=httpx.MockTransport(lambda r:httpx.Response(200,json=data))
    monkeypatch.setattr(httpx,'Client',lambda **kw:original(transport=mock,**kw))
    assert mod.registry('94826157000114')['available']
    assert not mod.registry('00000000000191')['available']


def test_corporate_matches():
    data=AntifraudInput(contract=dict(purpose='Equipamentos industriais',value=120000,start='2026-12-01',end='2027-02-28'))
    records=[dict(available=True,cnpj='94826157000114',status='Ativa',corporate_partners=['95381246000167','11222333000181']),
             dict(available=True,cnpj='95381246000167',status='Ativa',corporate_partners=['11222333000181'])]
    result=mod.reconcile(data,{},records)
    assert {x['code'] for x in result['checks']}=={'shared_company','direct_company'}


def test_integrated_flow(monkeypatch):
    from src.platform.app import create_app
    from fastapi.testclient import TestClient
    seen=[]
    def unavailable(cnpj):
        seen.append(cnpj)
        return dict(available=False,cnpj=cnpj)
    monkeypatch.setattr(mod,'registry',unavailable)
    with TestClient(create_app('sqlite://')) as client:
        token=client.post('/api/auth/register',json=dict(email='local@example.test',organization='Teste local',password='Senha-teste-1234')).json()['access_token']
        client.headers['Authorization']='Bearer '+token
        c=client.post('/api/companies',json=dict(name='Orbe teste',cnpj='94826157000114')).json()
        payload=dict(contract=dict(purpose='Equipamentos industriais',value=120000,start='2026-12-01',
            end='2027-02-28',beneficiary_cnpj='95381246000167'),nfe_xml=XML,ledger_csv=CSV,ledger_document='7')
        url='/api/companies/'+c['id']+'/antifraud'
        assert client.post(url,json=payload).status_code==201
        assert not seen
        payload['external_check']=True
        report=client.post(url,json=payload).json()
        assert seen==['94826157000114','95381246000167']
        detail=client.get('/api/antifraud/'+report['id']+'/export').json()
        assert len(detail['assessment']['integrated']['registry'])==2
        assert 'ledger_csv' not in detail['input']['request']
        assert 'Aprofundar' in detail['executive_opinion']['recommendation']
        assert detail['evidence_sha256']==report['evidence_sha256']
