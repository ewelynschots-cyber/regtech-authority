"""Regras de direitos creditórios, trazidas dos testes do portal legado."""
import copy
import json
from pathlib import Path
import pytest
from src.platform.credit_rights import InputError, analyze_credits

EXAMPLE = Path(__file__).resolve().parents[2] / 'src' / 'platform' / 'credits-example.json'


@pytest.fixture
def payload():
    return json.loads(EXAMPLE.read_text())


def codes(result):
    return {a['code'] for a in result['alerts']}


def test_partial_assignments_preserve_all_interests(payload):
    result=analyze_credits(payload)
    credit=result['credits'][0]
    chain=credit['assignment_chain']
    assert chain['arithmetic_consistent'] is True
    assert chain['declared_holder_nominal_share']=='40000.00'
    assert {r['holder_ref']:r['face_amount'] for r in chain['nominal_holdings']}=={
        'CREDOR-ORIGINAL-FICTICIO':'40000.00','CESSIONARIO-B-FICTICIO':'20000.00','CESSIONARIO-C-FICTICIO':'40000.00'}
    assert credit['reference_after_deductions']=='85000.00'
    assert chain['document_references_complete'] is False
    assert 'COURT_NOTIFICATION_PENDING' in codes(result)
    assert payload['credits'][0]['assignments'][0].get('applied_to_nominal_ledger') is None


def test_oversale_does_not_infer_final_holder(payload):
    credit=payload['credits'][0]
    credit['assignments'][1]['face_amount']='70000.00'
    chain=analyze_credits(payload)['credits'][0]['assignment_chain']
    assert chain['arithmetic_consistent'] is False
    assert chain['declared_holder_nominal_share'] is None
    assert chain['events'][1]['applied_to_nominal_ledger'] is False
    assert 'ASSIGNMENT_EXCEEDS_NOMINAL_HOLDING' in codes(analyze_credits(payload))


def test_unknown_transferor_and_out_of_order_chain(payload):
    credit=payload['credits'][0]
    credit['assignments'].reverse()
    result=analyze_credits(payload)
    assert {'ASSIGNMENT_ORDER_INCONSISTENT','ASSIGNMENT_EXCEEDS_NOMINAL_HOLDING'}<=codes(result)
    assert result['credits'][0]['assignment_chain']['declared_holder_nominal_share'] is None


def test_legitimate_retransfer_back_to_original_holder(payload):
    credit=payload['credits'][0]
    credit['assignments'].append(dict(credit['assignments'][1],assignment_id='A3',date='2026-06-01',
        transferor_ref='CESSIONARIO-C-FICTICIO',transferee_ref='CREDOR-ORIGINAL-FICTICIO',face_amount='10000.00'))
    assert analyze_credits(payload)['credits'][0]['assignment_chain']['declared_holder_nominal_share']=='30000.00'


def test_duplicate_assignment_ids_rejected(payload):
    payload['credits'][0]['assignments'][1]['assignment_id']='CESSAO-01'
    with pytest.raises(InputError): analyze_credits(payload)


def test_same_party_assignment_is_not_applied(payload):
    assignment=payload['credits'][0]['assignments'][0]
    assignment['transferee_ref']=assignment['transferor_ref']
    result=analyze_credits(payload)
    assert 'ASSIGNMENT_SAME_PARTY' in codes(result)
    assert result['credits'][0]['assignment_chain']['arithmetic_consistent'] is False


def test_missing_credit_values_do_not_become_zero(payload):
    del payload['credits'][0]['paid_amount']
    result=analyze_credits(payload)
    assert result['credits'][0]['reference_after_deductions'] is None
    assert 'PAYMENT_RESERVE_DATA_PENDING' in codes(result)


def test_deductions_exceeding_face_are_flagged(payload):
    payload['credits'][0]['paid_amount']='100001.00'
    result=analyze_credits(payload)
    assert result['credits'][0]['reference_after_deductions']=='0.00'
    assert 'DEDUCTIONS_EXCEED_FACE' in codes(result)


def test_reference_value_difference_and_duplicates(payload):
    credit=payload['credits'][0]
    credit['document_amount']='99999.00'
    payload['credits'].append(copy.deepcopy(credit))
    assert {'CREDIT_AMOUNT_MISMATCH','REPEATED_CREDIT_ID','POSSIBLE_REPEATED_PRECATORIO','POSSIBLE_REPEATED_CREDIT_DOCUMENT'}<=codes(analyze_credits(payload))


def test_scenarios_use_partial_acquisition_not_full_credit(payload):
    economic=analyze_credits(payload)['credits'][0]['economic']
    assert economic['purchase_discount_percent']=='25.0000'
    assert economic['total_initial_investment']=='30500.00'
    first,second=economic['scenarios']
    assert first['net_receipt']=='44200.00'
    assert first['profit_or_loss']=='13700.00'
    assert first['annualized_return_percent']==first['total_return_percent']
    assert first['net_present_value']=='8964.29'
    assert float(second['annualized_return_percent'])<float(first['annualized_return_percent'])
    assert float(second['net_present_value'])<float(first['net_present_value'])


def test_nonpositive_receipt_has_no_annualized_rate(payload):
    scenario=payload['credits'][0]['economic']['scenarios'][0]
    scenario.update(expected_gross_amount='0.00',receipt_costs='300.00',taxes='500.00')
    result=analyze_credits(payload)
    assert result['credits'][0]['economic']['scenarios'][0]['annualized_return_percent'] is None
    assert {'SCENARIO_LOSS','SCENARIO_NONPOSITIVE_RECEIPT'}<=codes(result)


def test_no_discount_rate_means_no_present_value(payload):
    del payload['credits'][0]['economic']['scenarios'][0]['discount_rate_annual_percent']
    assert analyze_credits(payload)['credits'][0]['economic']['scenarios'][0]['net_present_value'] is None


@pytest.mark.parametrize('months',[0,-1,1.5,True,601,'12'])
def test_invalid_scenario_duration(payload,months):
    payload['credits'][0]['economic']['scenarios'][0]['months_to_receipt']=months
    with pytest.raises(InputError): analyze_credits(payload)


def test_contradictory_confirmation_rejected(payload):
    payload['credits'][0]['document_ref']=''
    with pytest.raises(InputError): analyze_credits(payload)


def test_absent_confirmation_is_pending_and_negative_is_distinct(payload):
    payload['credits'][0]['claim_confirmed']=False
    result=analyze_credits(payload)
    assert 'CLAIM_CONFIRMED_NEGATIVE' in codes(result)
    assert 'HOLDER_CONFIRMED_PENDING' in codes(result)


def test_no_court_notice_requirement_for_contractual_credit(payload):
    payload['credits'][0]['kind']='contractual'
    assert 'COURT_NOTIFICATION_PENDING' not in codes(analyze_credits(payload))
    payload['credits'][0]['assignments'][0]['debtor_notification_ref']=''
    assert 'DEBTOR_NOTIFICATION_PENDING' in codes(analyze_credits(payload))


def test_undocumented_no_encumbrance_does_not_clear_check(payload):
    payload['credits'][0].update(encumbrance_status='none',encumbrance_ref='')
    assert 'ENCUMBRANCE_STATUS_CHECK_PENDING' in codes(analyze_credits(payload))


def test_assignments_after_analysis_date_rejected(payload):
    payload['credits'][0]['assignments'][0]['date']='2026-10-21'
    with pytest.raises(InputError): analyze_credits(payload)


def test_acquisition_larger_than_current_holders_share_is_flagged(payload):
    payload['credits'][0]['economic']['acquired_face_amount']='50000.00'
    assert 'ACQUISITION_EXCEEDS_DECLARED_NOMINAL_SHARE' in codes(analyze_credits(payload))
