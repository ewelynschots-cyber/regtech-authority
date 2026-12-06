"""Cliente DataJud, trazido dos testes do portal legado."""
import json
import urllib.error
import pytest
from src.platform.credit_rights import InputError
from src.platform.datajud import identify_process, lookup_process

PROCESS='00008323520184013202'  # Number from the official CNJ documentation; tests mock all network calls.


def number_for(branch,region):
    rest=f'00000012024{branch}{region:02d}0001'
    checksum=98-int(rest+'00')%97
    return rest[:7]+str(checksum).zfill(2)+rest[7:]


def response_for(process=PROCESS,total=1,private=False):
    return json.dumps({'timed_out':False,'hits':{'total':{'value':total,'relation':'eq'},'hits':[
        {'_source':{'numeroProcesso':process,'tribunal':'TRF1','grau':'G1','nivelSigilo':1 if private else 0,
          'classe':{'codigo':1,'nome':'Classe de teste'},'orgaoJulgador':{'nome':'Órgão de teste'},
          'dataHoraUltimaAtualizacao':'2026-10-20T10:00:00Z','movimentos':[{'nome':'Movimento de teste','dataHora':'2026-10-20T09:00:00Z'}],
          'unexpected_personal_field':'must not be retained'}}]}}).encode()


def test_identify_official_example():
    process=identify_process(PROCESS)
    assert process['court']=='TRF1'
    assert identify_process(process['formatted'])['number']==PROCESS


@pytest.mark.parametrize('branch,region,court',[(8,13,'TJMG'),(8,26,'TJSP'),(8,7,'TJDFT'),(8,3,'TJAP'),(8,4,'TJAM'),(4,6,'TRF6'),(5,24,'TRT24')])
def test_inferred_courts(branch,region,court):
    assert identify_process(number_for(branch,region))['court']==court


@pytest.mark.parametrize('value',['1','0'*20,'A'+PROCESS[1:],None,123,'０'*20])
def test_bad_numbers(value):
    with pytest.raises(InputError):identify_process(value)


def test_lookup_uses_only_official_endpoint_and_public_fields():
    def transport(url,body,key):
        assert url=='https://api-publica.datajud.cnj.jus.br/api_publica_trf1/_search'
        assert body['query']['bool']['filter']==[{'term':{'nivelSigilo':0}}]
        assert 'partes' not in body['_source']
        return response_for()
    result=lookup_process(PROCESS,'test',transport)
    assert result['status']=='found'
    assert result['complete'] is True
    assert len(result['response_sha256'])==64
    assert 'unexpected_personal_field' not in result['records'][0]


def test_not_found_is_not_a_negative_certificate():
    raw=json.dumps({'hits':{'total':{'value':0,'relation':'eq'},'hits':[]}}).encode()
    assert lookup_process(PROCESS,'test',lambda *args:raw)['status']=='not_found'


def test_partial_response_is_explicit():
    result=lookup_process(PROCESS,'test',lambda *args:response_for(total=2))
    assert result['status']=='found'
    assert result['complete'] is False
    assert result['error_code']=='partial_response'


@pytest.mark.parametrize('error,code',[(urllib.error.HTTPError('x',403,'',{},None),'access_rejected'),
    (urllib.error.HTTPError('x',429,'',{},None),'rate_limited'),(TimeoutError(),'timeout'),
    (urllib.error.URLError('no route'),'connection_error')])
def test_external_failures_are_not_not_found(error,code):
    def transport(*args):raise error
    result=lookup_process(PROCESS,'test',transport)
    assert result['status']=='unavailable'
    assert result['error_code']==code


def test_private_or_mismatched_records_rejected():
    assert lookup_process(PROCESS,'test',lambda *args:response_for(private=True))['error_code']=='invalid_response'
    assert lookup_process(PROCESS,'test',lambda *args:response_for(process='0'*20))['error_code']=='invalid_response'


def test_not_configured_and_unsupported_courts_do_not_query():
    def transport(*args):raise AssertionError('Must not query')
    assert lookup_process(PROCESS,None,transport)['error_code']=='not_configured'
    assert lookup_process(number_for(1,0),'test',transport)['error_code']=='unsupported_court'
