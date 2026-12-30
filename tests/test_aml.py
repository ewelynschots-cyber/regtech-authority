"""PLD/FT: ingestão, regras de monitoramento, listas, casos e rascunho de comunicação."""
import os
import pyotp
from cryptography.fernet import Fernet
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from src.platform import aml
from src.platform.app import create_app

CPF = "52998224725"       # fictício, dígitos válidos
CPF_OTHER = "11144477735"  # fictício, dígitos válidos
CNPJ = "11222333000181"    # fictício, dígitos válidos
D = date.today() - timedelta(days=40)


def day(n):
    return (D + timedelta(days=n)).isoformat()


def enroll(client, email, password, organization):
    credentials = dict(email=email, password=password)
    setup = client.post("/api/auth/register", json=dict(**credentials, organization=organization))
    assert setup.status_code == 201
    challenge = setup.json()
    assert challenge["mfa"] == "setup" and "access_token" not in challenge
    response = client.post("/api/auth/login", json=dict(
        **credentials, ticket=challenge["ticket"], code=pyotp.TOTP(challenge["secret"]).now()))
    assert response.status_code == 200
    return response.json()["access_token"]


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setenv("PLATFORM_ALLOW_PUBLIC_REGISTRATION", "1")
    monkeypatch.setenv("PLATFORM_MFA_KEY", Fernet.generate_key().decode())
    app = create_app("sqlite://")
    with TestClient(app) as c:
        token = enroll(c, "pld@exemplo.test", "senha-forte-123", "Org PLD")
        c.headers["Authorization"] = "Bearer " + token
        yield c


def client_row(**patch):
    return {"external_id": "C1", "kind": "individual", "name": "Pessoa Ficticia Um", "document": CPF,
            "declared_monthly_income": "5000.00", "risk_level": "low"} | patch


def op(i, **patch):
    return {"external_id": f"OP{i}", "client_external_id": "C1", "kind": "deposit", "amount": "100.00",
            "occurred_on": day(i), "channel": "pix", "counterparty_document": CPF} | patch


# ---------------------------------------------------------------- validação

def test_client_and_operation_validation():
    assert aml.ClientRecord.model_validate(client_row(document="529.982.247-25")).document == CPF
    for patch in [{"document": CNPJ}, {"document": "12345678900"}, {"kind": "company"}, {"external_id": "a b"}]:
        with pytest.raises(ValidationError):
            aml.ClientRecord.model_validate(client_row(**patch))
    assert aml.OperationRecord.model_validate(op(1)).direction == "in"
    for patch in [{"kind": "disbursement", "direction": "in", "contract_id": "K"}, {"kind": "repayment"},
                  {"kind": "transfer"}, {"occurred_on": (date.today() + timedelta(days=2)).isoformat()},
                  {"amount": "0"}, {"counterparty_document": "123"}]:
        with pytest.raises(ValidationError):
            aml.OperationRecord.model_validate(op(1, **patch))


def test_csv_parsers_map_portuguese_values_and_report_line():
    clients = aml.parse_clients_csv(aml.CLIENT_TEMPLATE +
                                    f"C1;PF;Pessoa Ficticia;{CPF};5000,00;baixo;não;Autônomo;01/02/2024\n")
    assert clients[0].kind == "individual" and clients[0].pep_declared == "no"
    assert clients[0].declared_monthly_income == Decimal("5000.00")
    ops = aml.parse_operations_csv(aml.OPERATION_TEMPLATE +
                                   f"OP1;C1;K1;liberação;;1500,50;{day(1)};espécie;{CPF};Pessoa;\n")
    assert ops[0].kind == "disbursement" and ops[0].direction == "out" and ops[0].channel == "cash"
    with pytest.raises(ValueError, match="Linha 2"):
        aml.parse_operations_csv(aml.OPERATION_TEMPLATE + f"OP1;C1;K1;liberação;;1.500,50;{day(1)};pix;;;\n")
    with pytest.raises(ValueError, match="modelo"):
        aml.parse_clients_csv("id;nome\n1;a\n")


# ---------------------------------------------------------------- regras puras

SETTINGS = aml.MonitoringSettings().model_dump(mode="json")
CLIENT = aml.ClientRecord.model_validate(client_row()).model_dump(mode="json")


def ops_json(*items):
    return [aml.OperationRecord.model_validate(i).model_dump(mode="json") for i in items]


def test_third_party_and_cash_rules():
    ops = ops_json(op(1, counterparty_document=CPF_OTHER, counterparty_name="Terceiro"),
                   op(2), op(3, channel="cash", amount="60000.00"))
    third = aml.third_party_alerts(CLIENT, ops)
    assert [a["operation_ids"] for a in third] == [["OP1"]]
    assert [a["operation_ids"] for a in aml.cash_alerts(CLIENT, ops, SETTINGS)] == [["OP3"]]


def test_structuring_groups_small_operations_in_window():
    ops = ops_json(*(op(i, amount="3500.00") for i in range(1, 4)), op(30, amount="3500.00"))
    alerts = aml.structuring_alerts(CLIENT, ops, SETTINGS)
    assert len(alerts) == 1 and alerts[0]["operation_ids"] == ["OP1", "OP2", "OP3"]
    assert aml.structuring_alerts(CLIENT, ops_json(op(1, amount="3500.00"), op(2, amount="3500.00")), SETTINGS) == []


def test_income_incompatibility_and_gap_without_declared_income():
    alerts, gaps = aml.income_alerts(CLIENT, ops_json(op(1, amount="9000.00"), op(5, amount="9000.00")), SETTINGS)
    assert len(alerts) == 1 and not gaps
    alerts, gaps = aml.income_alerts(CLIENT | {"declared_monthly_income": None}, [], SETTINGS)
    assert alerts == [] and gaps


def test_early_settlement():
    base = {"contract_id": "K1", "counterparty_document": CPF}
    ops = ops_json(op(1, kind="disbursement", amount="10000.00", **base),
                   op(20, kind="prepayment", amount="8500.00", **base))
    alerts = aml.early_settlement_alerts(CLIENT, ops, SETTINGS)
    assert len(alerts) == 1 and alerts[0]["details"]["percent"] == "85.00"


def test_profile_change_and_reassessment():
    v1 = {"id": "v1", "version": 1, "record": CLIENT}
    v2 = {"id": "v2", "version": 2, "record": CLIENT | {"risk_level": "high", "pep_declared": "yes"}}
    alerts = aml.profile_change_alerts([v1, v2], SETTINGS)
    assert len(alerts) == 1 and "nível de risco" in alerts[0]["summary"]
    assert aml.reassessment_alert(CLIENT, {"structuring", "cash_operation"}, SETTINGS)
    assert aml.reassessment_alert(CLIENT | {"risk_level": "high"}, {"structuring", "cash_operation"}, SETTINGS) == []


def test_list_and_pep_matching_distinguish_document_and_homonyms():
    rows = aml.parse_list_csv(aml.LIST_TEMPLATE + f"Pessoa Ficticia Um;{CPF};Motivo;Ref\n"
                              "Terceiro Ficticio;;Motivo;Ref\n" f"Pessoa Ficticia Um;{CPF_OTHER};Outro;Ref\n")
    index = aml.build_list_index([{"id": "L1", "label": "Lista", "list_type": "sanctions", "reference": "r",
                                   "data_date": "2026-01-01", "sha256": "x", "rows": rows}])
    ops = ops_json(op(1, counterparty_document=None, counterparty_name="Terceiro Fictício"))
    alerts = aml.list_alerts(CLIENT, ops, index, None, None)
    assert sorted(a["details"]["basis"] for a in alerts) == ["document_exact", "name_only"]
    pep = [{"row": 2, "name": "Pessoa Ficticia Um", "normalized_name": "PESSOA FICTICIA UM", "cpf": "***982247**",
            "role": "Cargo", "agency": "Órgão"}]
    alerts = aml.list_alerts(CLIENT, [], aml.build_list_index([]), aml.build_pep_index(pep), {"id": "P1"})
    assert [a["details"]["basis"] for a in alerts] == ["name_masked_cpf"]


# ---------------------------------------------------------------- API ponta a ponta

def test_end_to_end_csv_api_key_alerts_case_and_communication(client):
    profile = {"legal_name": "Credito Ficticio Ltda", "cnpj": CNPJ, "segment": "esc", "supervisor": "undefined",
               "regulation_reference": "Norma setorial informada pela organização", "siscoaf_registered": True}
    assert client.post("/api/aml/profile", json=profile).status_code == 201

    csv_clients = aml.CLIENT_TEMPLATE + f"C1;PF;Pessoa Ficticia Um;{CPF};2000,00;baixo;nao;;\n"
    r = client.post("/api/aml/import/clients", json={"csv": csv_clients})
    assert r.status_code == 201 and r.json()["created"] == 1
    assert client.post("/api/aml/import/clients", json={"csv": csv_clients}).json()["unchanged"] == 1

    key = client.post("/api/aml/api-keys", json={"name": "Sistema de crédito"}).json()["api_key"]
    integration = TestClient(client.app)
    payload = {"operations": [op(1, kind="disbursement", amount="10000.00", contract_id="K1"),
                              op(2, kind="repayment", amount="9000.00", contract_id="K1",
                                 counterparty_document=CPF_OTHER, counterparty_name="Terceiro Ficticio")]}
    assert integration.post("/api/integration/v1/operations", json=payload).status_code == 401
    r = integration.post("/api/integration/v1/operations", json=payload, headers={"X-API-Key": key})
    assert r.status_code == 201, r.text
    rules = {a["rule"] for a in r.json()["monitoring"]["alerts"]}
    assert {"third_party_payment", "early_settlement", "income_incompatibility"} <= rules
    assert "risk_reassessment" in rules
    reassessment = [a for a in client.get("/api/aml/alerts").json() if a["rule"] == "risk_reassessment"][0]
    detail = client.get(f"/api/aml/alerts/{reassessment['id']}").json()
    assert detail["evidence"]["operation_ids"] == ["OP1", "OP2"]

    # Reenvio idêntico é ignorado; alteração de operação existente é recusada.
    again = integration.post("/api/integration/v1/operations", json=payload, headers={"X-API-Key": key}).json()
    assert again["duplicates_ignored"] == 2 and again["monitoring"]["alerts_created"] == 0
    changed = {"operations": [payload["operations"][0] | {"amount": "1.00"}]}
    assert integration.post("/api/integration/v1/operations", json=changed, headers={"X-API-Key": key}).status_code == 409
    unknown = {"operations": [op(9, client_external_id="NAO_EXISTE")]}
    assert integration.post("/api/integration/v1/operations", json=unknown, headers={"X-API-Key": key}).status_code == 422

    lst = client.post("/api/aml/lists", json={"label": "Lista interna", "list_type": "restricted_internal",
                                              "reference": "Cadastro interno", "data_date": date.today().isoformat(),
                                              "content": aml.LIST_TEMPLATE + f"Terceiro Ficticio;{CPF_OTHER};Fraude;R1\n"})
    assert lst.status_code == 201 and lst.json()["monitoring"]["alerts_created"] == 1

    alerts = client.get("/api/aml/alerts").json()
    third = [a for a in alerts if a["rule"] in ("third_party_payment", "restricted_list_match")]
    case = client.post("/api/aml/cases", json={"alert_ids": [a["id"] for a in third]}).json()
    assert case["status"] == "open" and len(case["alerts"]) == 2
    assert client.post("/api/aml/cases", json={"alert_ids": [third[0]["id"]]}).status_code == 409

    bad = client.post(f"/api/aml/cases/{case['id']}/events", json={"action": "record_submission", "protocol": "1",
                                                                  "submitted_at": datetime.now(timezone.utc).isoformat()})
    assert bad.status_code == 409
    decided = client.post(f"/api/aml/cases/{case['id']}/events", json={
        "action": "decide_report", "rationale": "Pagamento por terceiro presente em lista interna.",
        "legal_basis": "Enquadramento informado pelo analista", "facts_description": "Cliente quitou 90% do contrato "
        "em dois dias com recursos de terceiro presente em lista restritiva interna."})
    assert decided.status_code == 201 and decided.json()["status"] == "to_report"

    draft = client.get(f"/api/aml/cases/{case['id']}/communication").json()
    assert draft["obligated_entity"]["cnpj"] == CNPJ and draft["analysis"]["control_deadline"]
    assert {p["document"] for p in draft["involved_parties"]} == {CPF, CPF_OTHER}
    assert "Siscoaf" in draft["format_notice"] and draft["submission"] is None
    assert draft["totals"]["amount_in"] == "9000.00" and draft["totals"]["amount_out"] == "0"
    text = client.get(f"/api/aml/cases/{case['id']}/communication.txt").text
    assert "PESSOA OBRIGADA" in text and CPF_OTHER in text

    sent = client.post(f"/api/aml/cases/{case['id']}/events", json={
        "action": "record_submission", "protocol": "PROT-FICTICIO-1",
        "submitted_at": datetime.now(timezone.utc).isoformat()}).json()
    assert sent["status"] == "reported"
    assert client.get(f"/api/aml/cases/{case['id']}/communication").json()["submission"]["within_control_deadline"]

    # Alerta fora de caso pode ser encerrado com justificativa; isolamento por organização.
    remaining = client.get("/api/aml/alerts").json()[0]
    assert client.post(f"/api/aml/alerts/{remaining['id']}/dismiss", json={"rationale": "curta"}).status_code == 422
    assert client.post(f"/api/aml/alerts/{remaining['id']}/dismiss",
                       json={"rationale": "Operação conferida com contrato e comprovante."}).status_code == 200
    other = TestClient(client.app)
    token = enroll(other, "outra@exemplo.test", "senha-forte-456", "Outra")
    other.headers["Authorization"] = "Bearer " + token
    assert other.get("/api/aml/alerts?status=all").json() == []
    assert other.get(f"/api/aml/cases/{case['id']}").status_code == 404

    keys = client.get("/api/aml/api-keys").json()
    client.post(f"/api/aml/api-keys/{keys[0]['id']}/revoke")
    assert integration.post("/api/integration/v1/operations", json=payload, headers={"X-API-Key": key}).status_code == 401


def test_profile_change_via_reimport_creates_version_and_alert(client):
    base = aml.CLIENT_TEMPLATE + f"C1;PF;Pessoa Ficticia Um;{CPF};5000,00;baixo;nao;;\n"
    client.post("/api/aml/import/clients", json={"csv": base})
    r = client.post("/api/aml/import/clients", json={"csv": base.replace("baixo;nao", "alto;sim")}).json()
    assert r["updated"] == 1 and [a["rule"] for a in r["monitoring"]["alerts"]] == ["profile_change"]
    detail = client.get("/api/aml/clients/C1").json()
    assert [v["version"] for v in detail["versions"]] == [1, 2]
    assert client.get("/api/aml/clients?q=Ficticia").json()[0]["open_alerts"] == 1


def test_tenant_isolation_across_aml_endpoints(client):
    """Outra organização não lê, altera nem integra dados PLD/FT alheios, nem com a chave de API própria."""
    client.post("/api/aml/profile", json={"legal_name": "Credito Ficticio Ltda", "cnpj": CNPJ, "segment": "esc",
                                          "supervisor": "undefined", "siscoaf_registered": True,
                                          "regulation_reference": "Norma setorial informada pela organização"})
    client.post("/api/aml/import/clients", json={"csv": aml.CLIENT_TEMPLATE +
                                                 f"C1;PF;Pessoa Ficticia Um;{CPF};2000,00;baixo;nao;;\n"})
    own_key = client.post("/api/aml/api-keys", json={"name": "Integração A"}).json()
    r = TestClient(client.app).post("/api/integration/v1/operations", headers={"X-API-Key": own_key["api_key"]},
                                    json={"operations": [op(1, kind="disbursement", amount="10000.00", contract_id="K1"),
                                                         op(2, kind="repayment", amount="9000.00", contract_id="K1",
                                                            counterparty_document=CPF_OTHER,
                                                            counterparty_name="Terceiro")]})
    assert r.status_code == 201, r.text
    client.post("/api/aml/lists", json={"label": "Lista A", "list_type": "restricted_internal", "reference": "Interna",
                                        "data_date": date.today().isoformat(),
                                        "content": aml.LIST_TEMPLATE + f"Terceiro;{CPF_OTHER};Fraude;R1\n"})
    alerts = client.get("/api/aml/alerts?status=all").json()
    assert alerts, "cenário precisa gerar alerta"
    case = client.post("/api/aml/cases", json={"alert_ids": [alerts[0]["id"]]}).json()

    other = TestClient(client.app)
    token = enroll(other, "iso@exemplo.test", "senha-forte-789", "Outra")
    other.headers["Authorization"] = "Bearer " + token

    assert other.get("/api/aml/profile").json()["profile"] is None
    assert other.get("/api/aml/clients").json() == []
    assert other.get("/api/aml/clients/C1").status_code == 404
    assert other.get("/api/aml/batches").json() == []
    assert other.get("/api/aml/lists").json() == []
    assert other.get("/api/aml/api-keys").json() == []
    assert other.post(f"/api/aml/api-keys/{own_key['id']}/revoke").status_code == 404
    assert other.get("/api/aml/cases").json() == []
    for alert in alerts:
        assert other.get(f"/api/aml/alerts/{alert['id']}").status_code == 404
        assert other.post(f"/api/aml/alerts/{alert['id']}/dismiss",
                          json={"rationale": "Tentativa de encerrar alerta alheio."}).status_code == 404
    assert other.post("/api/aml/cases", json={"alert_ids": [alerts[0]["id"]]}).status_code in (404, 409, 422)
    assert other.post(f"/api/aml/cases/{case['id']}/events",
                      json={"action": "comment", "rationale": "Tentativa alheia."}).status_code in (404, 422)
    assert other.get(f"/api/aml/cases/{case['id']}/communication").status_code == 404
    assert other.get(f"/api/aml/cases/{case['id']}/communication.txt").status_code == 404

    # Chave de outra organização grava só no próprio tenant: cliente C1 da organização A não existe para ela.
    other_key = other.post("/api/aml/api-keys", json={"name": "Integração B"}).json()["api_key"]
    r = TestClient(client.app).post("/api/integration/v1/operations", headers={"X-API-Key": other_key},
                                    json={"operations": [op(5, amount="1.00")]})
    assert r.status_code == 422
    assert other.post("/api/aml/monitoring/run").json().get("alerts_created", 0) == 0
    # Organização A intacta.
    assert client.get(f"/api/aml/cases/{case['id']}").status_code == 200
    assert len(client.get("/api/aml/alerts?status=all").json()) == len(alerts)
