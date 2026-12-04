"""PLD/FT: carteira de clientes, operações, listas restritivas e regras de monitoramento explicáveis.

As regras geram alertas para análise humana. Nenhum alerta é, por si, indício de crime ou decisão de
comunicar. Parâmetros são operacionais e editáveis pela organização: não representam limiares legais.
"""
import csv
import hashlib
import io
import json
import re
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from src.platform.diligence import cpf as validate_cpf, normalized
from src.platform.domain import normalize_cnpj

RULES_VERSION = "aml-rules-v1"
MAX_BATCH_CLIENTS = 5000
MAX_BATCH_OPERATIONS = 20000
MAX_LIST_ROWS = 50000
MAX_CSV_BYTES = 5 * 1024 * 1024

SEGMENTS = {
    "financial_institution": "Instituição financeira ou de pagamento autorizada pelo BCB",
    "esc": "Empresa Simples de Crédito (ESC)",
    "factoring_securitization": "Fomento mercantil (factoring) ou securitizadora",
    "credit_fintech_partner": "Correspondente ou parceiro de crédito não autorizado pelo BCB",
    "securities": "Mercado de valores mobiliários",
    "insurance_pension": "Seguros, capitalização ou previdência complementar",
    "real_estate": "Atividade imobiliária",
    "luxury_goods": "Comércio de bens de luxo, joias, metais preciosos ou arte",
    "professional_services": "Serviços contábeis, de assessoria ou consultoria",
    "virtual_assets": "Prestadora de serviços de ativos virtuais",
    "other": "Outra pessoa obrigada (art. 9º da Lei 9.613/1998)",
}
SUPERVISORS = {
    "bcb": "Banco Central do Brasil",
    "cvm": "Comissão de Valores Mobiliários",
    "susep": "Superintendência de Seguros Privados",
    "previc": "Superintendência Nacional de Previdência Complementar",
    "coaf": "COAF (setores sem órgão próprio de fiscalização)",
    "professional_council": "Conselho profissional (ex.: CFC, COFECI)",
    "other": "Outro órgão — informar na referência normativa",
    "undefined": "A definir pela organização",
}
CLIENT_KINDS = ("individual", "company")
RISK_LEVELS = ("unrated", "low", "medium", "high")
OPERATION_KINDS = ("contracting", "disbursement", "repayment", "prepayment", "deposit", "withdrawal", "transfer", "other")
CHANNELS = ("pix", "ted", "boleto", "cash", "card", "check", "other", "unknown")
LIST_TYPES = ("sanctions", "administrative_sanctions", "restricted_internal", "other")
RULE_LABELS = {
    "third_party_payment": "Pagamento ou liberação envolvendo terceiro",
    "structuring": "Possível fracionamento de operações",
    "income_incompatibility": "Movimentação acima da capacidade declarada",
    "early_settlement": "Liquidação antecipada relevante",
    "cash_operation": "Operação em espécie acima do parâmetro",
    "profile_change": "Mudança no perfil cadastral ou de risco",
    "restricted_list_match": "Coincidência com lista restritiva importada",
    "pep_match": "Coincidência com base PEP importada",
    "risk_reassessment": "Reavaliação de risco sugerida",
}


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


def document_digits(value):
    """Valida CPF (11 dígitos) ou CNPJ (14 dígitos) e devolve apenas os dígitos."""
    digits = re.sub(r"\D", "", value or "")
    if not digits:
        return None
    if re.search(r"[^0-9./\s-]", value):
        raise ValueError("Documento deve conter somente números e pontuação.")
    if len(digits) == 11:
        return validate_cpf(digits)
    if len(digits) == 14:
        return normalize_cnpj(digits)
    raise ValueError("Documento deve ser CPF (11 dígitos) ou CNPJ (14 dígitos).")


EXTERNAL_ID = r"^[A-Za-z0-9._:/-]{1,100}$"


class OrgProfile(Strict):
    legal_name: str = Field(min_length=2, max_length=200)
    cnpj: str
    segment: Literal[tuple(SEGMENTS)]
    supervisor: Literal[tuple(SUPERVISORS)]
    regulation_reference: str = Field(default="", max_length=1000)
    compliance_officer: str = Field(default="", max_length=200)
    siscoaf_registered: bool = False
    report_deadline_hours: int = Field(default=24, ge=1, le=720)

    @field_validator("cnpj")
    @classmethod
    def valid_cnpj(cls, value):
        return normalize_cnpj(value)


class MonitoringSettings(Strict):
    structuring_threshold: Decimal = Field(default=Decimal("10000"), gt=0, le=Decimal("1000000000"))
    structuring_window_days: int = Field(default=10, ge=1, le=90)
    structuring_min_count: int = Field(default=3, ge=2, le=50)
    income_multiple: Decimal = Field(default=Decimal("3"), gt=0, le=100)
    income_window_days: int = Field(default=30, ge=7, le=365)
    early_settlement_percent: Decimal = Field(default=Decimal("80"), gt=0, le=100)
    early_settlement_days: int = Field(default=90, ge=1, le=3650)
    cash_threshold: Decimal = Field(default=Decimal("50000"), gt=0, le=Decimal("1000000000"))
    income_change_percent: Decimal = Field(default=Decimal("50"), gt=0, le=1000)
    reassessment_window_days: int = Field(default=180, ge=7, le=3650)
    pep_source_id: str | None = Field(default=None, max_length=36)


class ClientRecord(Strict):
    external_id: str = Field(pattern=EXTERNAL_ID)
    kind: Literal[CLIENT_KINDS]
    name: str = Field(min_length=2, max_length=200)
    document: str
    declared_monthly_income: Decimal | None = Field(default=None, ge=0, le=Decimal("1000000000000"), decimal_places=2)
    risk_level: Literal[RISK_LEVELS] = "unrated"
    pep_declared: Literal["unknown", "no", "yes", "related"] = "unknown"
    activity: str = Field(default="", max_length=200)
    onboarded_on: date | None = None

    @model_validator(mode="after")
    def valid_document(self):
        digits = document_digits(self.document)
        if not digits:
            raise ValueError("Documento do cliente é obrigatório.")
        if (self.kind == "individual") != (len(digits) == 11):
            raise ValueError("Pessoa física exige CPF; pessoa jurídica exige CNPJ.")
        if not normalized(self.name):
            raise ValueError("Informe o nome do cliente.")
        if self.onboarded_on and self.onboarded_on > date.today():
            raise ValueError("Início do relacionamento não pode estar no futuro.")
        self.document = digits
        return self


DEFAULT_DIRECTION = {"disbursement": "out", "withdrawal": "out", "repayment": "in", "prepayment": "in", "deposit": "in"}


class OperationRecord(Strict):
    external_id: str = Field(pattern=EXTERNAL_ID)
    client_external_id: str = Field(pattern=EXTERNAL_ID)
    contract_id: str = Field(default="", max_length=100)
    kind: Literal[OPERATION_KINDS]
    direction: Literal["in", "out"] | None = None
    amount: Decimal = Field(gt=0, le=Decimal("1000000000000"), decimal_places=2)
    occurred_on: date
    channel: Literal[CHANNELS] = "unknown"
    counterparty_document: str | None = Field(default=None, max_length=20)
    counterparty_name: str = Field(default="", max_length=200)
    description: str = Field(default="", max_length=500)

    @model_validator(mode="after")
    def consistent(self):
        if self.occurred_on > date.today():
            raise ValueError("Data da operação não pode estar no futuro.")
        expected = DEFAULT_DIRECTION.get(self.kind)
        if self.direction is None:
            self.direction = expected
        if expected and self.direction != expected:
            raise ValueError(f"Operação do tipo {self.kind} deve ter sentido {expected}.")
        if self.kind != "contracting" and self.direction is None:
            raise ValueError("Informe o sentido (entrada ou saída) da operação.")
        if self.kind in ("contracting", "disbursement", "repayment", "prepayment") and not self.contract_id:
            raise ValueError("Operações de crédito exigem o identificador do contrato.")
        self.counterparty_document = document_digits(self.counterparty_document) if self.counterparty_document else None
        return self


class ClientBatch(Strict):
    clients: list[ClientRecord] = Field(min_length=1, max_length=MAX_BATCH_CLIENTS)


class OperationBatch(Strict):
    operations: list[OperationRecord] = Field(min_length=1, max_length=MAX_BATCH_OPERATIONS)


class CSVUpload(Strict):
    csv: str = Field(min_length=1, max_length=MAX_CSV_BYTES)


class ListImport(Strict):
    label: str = Field(min_length=3, max_length=200)
    list_type: Literal[LIST_TYPES]
    reference: str = Field(min_length=3, max_length=1000)
    data_date: date
    content: str = Field(min_length=1, max_length=MAX_CSV_BYTES)

    @field_validator("data_date")
    @classmethod
    def not_future(cls, value):
        if value > date.today():
            raise ValueError("Data da lista não pode estar no futuro.")
        return value


class APIKeyInput(Strict):
    name: str = Field(min_length=3, max_length=100)


class AlertDismissal(Strict):
    rationale: str = Field(min_length=20, max_length=4000)


class CaseInput(Strict):
    alert_ids: list[str] = Field(min_length=1, max_length=200)
    title: str = Field(default="", max_length=200)


class CaseEvent(Strict):
    action: Literal["note", "archive", "decide_report", "record_submission"]
    rationale: str = Field(default="", max_length=8000)
    legal_basis: str = Field(default="", max_length=2000)
    facts_description: str = Field(default="", max_length=16000)
    protocol: str = Field(default="", max_length=100)
    submitted_at: datetime | None = None

    @model_validator(mode="after")
    def required_fields(self):
        if self.action in ("note", "archive", "decide_report") and len(self.rationale) < 20:
            raise ValueError("Justifique com pelo menos 20 caracteres.")
        if self.action == "decide_report" and (len(self.legal_basis) < 5 or len(self.facts_description) < 50):
            raise ValueError("Decisão de comunicar exige enquadramento e descrição dos fatos (mínimo de 50 caracteres).")
        if self.action == "record_submission" and (not self.protocol or not self.submitted_at):
            raise ValueError("Registro do envio exige protocolo e data/hora informados pelo Siscoaf.")
        return self


CASE_TRANSITIONS = {
    "open": {"note", "archive", "decide_report"},
    "to_report": {"note", "record_submission"},
    "archived": {"note"},
    "reported": {"note"},
}
CASE_RESULT = {"archive": "archived", "decide_report": "to_report", "record_submission": "reported"}


# ---------------------------------------------------------------- CSV

CLIENT_TEMPLATE = ("id_cliente;tipo;nome;documento;renda_faturamento_mensal;nivel_risco;pep;atividade;"
                   "inicio_relacionamento\n")
OPERATION_TEMPLATE = ("id_operacao;id_cliente;id_contrato;tipo;sentido;valor;data;canal;"
                      "documento_contraparte;nome_contraparte;descricao\n")
LIST_TEMPLATE = "nome;documento;motivo;referencia\n"

CLIENT_COLUMNS = {"id_cliente": "external_id", "tipo": "kind", "nome": "name", "documento": "document",
                  "renda_faturamento_mensal": "declared_monthly_income", "nivel_risco": "risk_level",
                  "pep": "pep_declared", "atividade": "activity", "inicio_relacionamento": "onboarded_on"}
OPERATION_COLUMNS = {"id_operacao": "external_id", "id_cliente": "client_external_id", "id_contrato": "contract_id",
                     "tipo": "kind", "sentido": "direction", "valor": "amount", "data": "occurred_on",
                     "canal": "channel", "documento_contraparte": "counterparty_document",
                     "nome_contraparte": "counterparty_name", "descricao": "description"}
CSV_VALUES = {
    "kind": {"pf": "individual", "pessoa_fisica": "individual", "pj": "company", "pessoa_juridica": "company",
             "contratacao": "contracting", "liberacao": "disbursement", "desembolso": "disbursement",
             "pagamento_parcela": "repayment", "pagamento": "repayment", "liquidacao_antecipada": "prepayment",
             "deposito": "deposit", "saque": "withdrawal", "transferencia": "transfer", "outro": "other"},
    "risk_level": {"nao_classificado": "unrated", "": "unrated", "baixo": "low", "medio": "medium", "alto": "high"},
    "pep_declared": {"nao_informado": "unknown", "": "unknown", "nao": "no", "sim": "yes", "relacionado": "related"},
    "direction": {"entrada": "in", "saida": "out", "": None},
    "channel": {"pix": "pix", "ted": "ted", "boleto": "boleto", "especie": "cash", "dinheiro": "cash",
                "cartao": "card", "cheque": "check", "outro": "other", "nao_informado": "unknown", "": "unknown"},
}


class CSVRowError(ValueError):
    def __init__(self, line, message):
        super().__init__(f"Linha {line}: {message}")


def _slug(value):
    return normalized(value).lower().replace(" ", "_")


def _date(value):
    value = value.strip()
    if not value:
        return None
    for pattern in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(value, pattern).date().isoformat()
        except ValueError:
            continue
    raise ValueError("Data inválida: use AAAA-MM-DD ou DD/MM/AAAA.")


def _amount(value):
    value = value.strip()
    if not value:
        return None
    if not re.fullmatch(r"\d+([.,]\d{1,2})?", value):
        raise ValueError("Valor inválido: use números sem separador de milhares, ex.: 1500,00.")
    return value.replace(",", ".")


def _rows(content, columns, limit):
    if len(content.encode("utf-8")) > MAX_CSV_BYTES:
        raise ValueError("O arquivo deve ter até 5 MiB em UTF-8.")
    reader = csv.DictReader(io.StringIO(content.lstrip("﻿")), delimiter=";", strict=True)
    header = [c.strip().lower() for c in (reader.fieldnames or [])]
    if len(header) != len(set(header)) or not set(columns) <= set(header):
        raise ValueError("Use o modelo CSV: colunas obrigatórias ausentes ou duplicadas.")
    reader.fieldnames = header
    rows = []
    for line, row in enumerate(reader, start=2):
        if len(rows) >= limit:
            raise ValueError(f"Limite de {limit} linhas por importação.")
        if None in row or any(v is None for v in row.values()):
            raise CSVRowError(line, "linha incompleta.")
        rows.append((line, {columns[k]: v.strip() for k, v in row.items() if k in columns}))
    if not rows:
        raise ValueError("Arquivo sem linhas de dados.")
    return rows


def _map(line, field, value):
    table = CSV_VALUES[field]
    key = _slug(value) if value else ""
    if key not in table:
        raise CSVRowError(line, f"valor '{value[:40]}' não reconhecido para {field}.")
    return table[key]


def parse_clients_csv(content):
    records = []
    for line, row in _rows(content, CLIENT_COLUMNS, MAX_BATCH_CLIENTS):
        try:
            row["kind"] = _map(line, "kind", row["kind"])
            row["risk_level"] = _map(line, "risk_level", row["risk_level"])
            row["pep_declared"] = _map(line, "pep_declared", row["pep_declared"])
            row["declared_monthly_income"] = _amount(row["declared_monthly_income"])
            row["onboarded_on"] = _date(row["onboarded_on"])
            records.append(ClientRecord.model_validate(row))
        except CSVRowError:
            raise
        except ValueError as exc:
            raise CSVRowError(line, _first_error(exc)) from exc
    return records


def parse_operations_csv(content):
    records = []
    for line, row in _rows(content, OPERATION_COLUMNS, MAX_BATCH_OPERATIONS):
        try:
            row["kind"] = _map(line, "kind", row["kind"])
            row["direction"] = _map(line, "direction", row["direction"])
            row["channel"] = _map(line, "channel", row["channel"])
            row["amount"] = _amount(row["amount"])
            row["occurred_on"] = _date(row["occurred_on"])
            row["counterparty_document"] = row["counterparty_document"] or None
            records.append(OperationRecord.model_validate(row))
        except CSVRowError:
            raise
        except ValueError as exc:
            raise CSVRowError(line, _first_error(exc)) from exc
    return records


def _first_error(exc):
    errors = getattr(exc, "errors", None)
    if callable(errors):
        first = errors()[0]
        field = ".".join(str(p) for p in first.get("loc", ()))
        return (field + ": " if field else "") + str(first.get("msg", "valor inválido")).removeprefix("Value error, ")
    return str(exc)


def parse_list_csv(content):
    if len(content.encode("utf-8")) > MAX_CSV_BYTES:
        raise ValueError("A lista deve ter até 5 MiB em UTF-8.")
    reader = csv.DictReader(io.StringIO(content.lstrip("﻿")), delimiter=";", strict=True)
    header = [c.strip().lower() for c in (reader.fieldnames or [])]
    if len(header) != len(set(header)) or not {"nome", "documento", "motivo", "referencia"} <= set(header):
        raise ValueError("Use o modelo CSV: nome;documento;motivo;referencia.")
    reader.fieldnames = header
    rows = []
    for line, row in enumerate(reader, start=2):
        if len(rows) >= MAX_LIST_ROWS:
            raise ValueError("Limite de 50 mil linhas por lista.")
        if None in row or any(v is None for v in row.values()):
            raise CSVRowError(line, "linha incompleta.")
        name = row["nome"].strip()
        if not 2 <= len(name) <= 300 or not normalized(name):
            raise CSVRowError(line, "nome obrigatório (até 300 caracteres).")
        try:
            document = document_digits(row["documento"].strip())
        except ValueError as exc:
            raise CSVRowError(line, str(exc)) from exc
        rows.append({"row": line, "name": name, "normalized_name": normalized(name), "document": document,
                     "reason": row["motivo"].strip()[:500], "reference": row["referencia"].strip()[:500]})
    if not rows:
        raise ValueError("Lista vazia.")
    return rows


# ---------------------------------------------------------------- regras

def _money(value):
    return f"R$ {Decimal(value):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _key(*parts):
    return hashlib.sha256(json.dumps(parts, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _alert(rule, client, operations, summary, details, subject):
    return {"rule": rule, "rule_label": RULE_LABELS[rule], "rule_version": RULES_VERSION,
            "client_external_id": client["external_id"], "client": client,
            "operation_ids": sorted(op["external_id"] for op in operations), "operations": operations,
            "summary": summary, "details": details,
            "dedupe_key": _key(rule, client["external_id"], subject)}


def _windows(operations, days, accept):
    """Agrupa operações ordenadas por data em janelas não sobrepostas, da primeira à última data."""
    ordered = sorted(operations, key=lambda o: (o["occurred_on"], o["external_id"]))
    i = 0
    while i < len(ordered):
        start = date.fromisoformat(ordered[i]["occurred_on"])
        end = start + timedelta(days=days - 1)
        group = [o for o in ordered[i:] if date.fromisoformat(o["occurred_on"]) <= end]
        if accept(group):
            yield group, start, end
            i += len(group)
        else:
            i += 1


def third_party_alerts(client, operations):
    alerts = []
    for op in operations:
        other = op.get("counterparty_document")
        if not other or other == client["document"] or op["kind"] == "contracting":
            continue
        if op["direction"] == "in":
            summary = (f"Recebimento de {_money(op['amount'])} em {op['occurred_on']} pago por documento "
                       f"diferente do cliente ({op.get('counterparty_name') or 'nome não informado'}).")
        else:
            summary = (f"Pagamento/liberação de {_money(op['amount'])} em {op['occurred_on']} a documento "
                       f"diferente do cliente ({op.get('counterparty_name') or 'nome não informado'}).")
        alerts.append(_alert("third_party_payment", client, [op], summary,
                             {"counterparty_document": other, "counterparty_name": op.get("counterparty_name", ""),
                              "direction": op["direction"]}, op["external_id"]))
    return alerts


def structuring_alerts(client, operations, settings):
    limit = Decimal(settings["structuring_threshold"])
    candidates = [o for o in operations if o["kind"] != "contracting" and Decimal(o["amount"]) < limit]
    alerts = []
    for direction in ("in", "out"):
        same = [o for o in candidates if o["direction"] == direction]

        def accept(group):
            return (len(group) >= settings["structuring_min_count"]
                    and sum(Decimal(o["amount"]) for o in group) >= limit)
        for group, start, end in _windows(same, settings["structuring_window_days"], accept):
            total = sum(Decimal(o["amount"]) for o in group)
            alerts.append(_alert("structuring", client, group,
                                 f"{len(group)} operações de {'entrada' if direction == 'in' else 'saída'} abaixo de "
                                 f"{_money(limit)} somam {_money(total)} entre {start} e {end}.",
                                 {"direction": direction, "total": str(total), "window_start": start.isoformat(),
                                  "window_end": end.isoformat(), "threshold": str(limit)},
                                 sorted(o["external_id"] for o in group)))
    return alerts


def income_alerts(client, operations, settings):
    income = client.get("declared_monthly_income")
    if income in (None, "") or Decimal(income) <= 0:
        return [], ["Capacidade financeira não declarada: regra de compatibilidade não aplicada."]
    days = settings["income_window_days"]
    ceiling = Decimal(income) * Decimal(settings["income_multiple"]) * Decimal(days) / Decimal(30)
    flows = [o for o in operations if o["kind"] != "contracting" and o["direction"] == "in"]

    def accept(group):
        return sum(Decimal(o["amount"]) for o in group) > ceiling
    alerts = []
    for group, start, end in _windows(flows, days, accept):
        total = sum(Decimal(o["amount"]) for o in group)
        alerts.append(_alert("income_incompatibility", client, group,
                             f"Entradas de {_money(total)} entre {start} e {end} superam {_money(ceiling)} "
                             f"({settings['income_multiple']}× a capacidade mensal declarada, proporcional a {days} dias).",
                             {"total": str(total), "ceiling": str(ceiling), "declared_monthly_income": str(income),
                              "window_start": start.isoformat(), "window_end": end.isoformat()},
                             sorted(o["external_id"] for o in group)))
    return alerts, []


def early_settlement_alerts(client, operations, settings):
    by_contract = defaultdict(list)
    for op in operations:
        if op.get("contract_id"):
            by_contract[op["contract_id"]].append(op)
    alerts = []
    for contract, ops in sorted(by_contract.items()):
        origin = [o for o in ops if o["kind"] in ("contracting", "disbursement")]
        if not origin:
            continue
        first = min(origin, key=lambda o: (o["occurred_on"], o["external_id"]))
        principal = max(Decimal(o["amount"]) for o in origin)
        limit_day = date.fromisoformat(first["occurred_on"]) + timedelta(days=settings["early_settlement_days"])
        paid = [o for o in ops if o["kind"] in ("repayment", "prepayment")
                and first["occurred_on"] <= o["occurred_on"] <= limit_day.isoformat()]
        total = sum((Decimal(o["amount"]) for o in paid), Decimal(0))
        share = total / principal * 100 if principal else Decimal(0)
        if paid and share >= Decimal(settings["early_settlement_percent"]):
            alerts.append(_alert("early_settlement", client, [first, *paid],
                                 f"Contrato {contract}: {_money(total)} pagos ({share:.1f}% do valor contratado) em até "
                                 f"{settings['early_settlement_days']} dias após {first['occurred_on']}.",
                                 {"contract_id": contract, "principal": str(principal), "paid": str(total),
                                  "percent": f"{share:.2f}"}, contract))
    return alerts


def cash_alerts(client, operations, settings):
    limit = Decimal(settings["cash_threshold"])
    return [_alert("cash_operation", client, [op],
                   f"Operação em espécie de {_money(op['amount'])} em {op['occurred_on']} (parâmetro {_money(limit)}).",
                   {"threshold": str(limit)}, op["external_id"])
            for op in operations if op["channel"] == "cash" and Decimal(op["amount"]) >= limit]


def profile_change_alerts(versions, settings):
    alerts = []
    order = {level: i for i, level in enumerate(RISK_LEVELS)}
    for previous, current in zip(versions, versions[1:]):
        before, after = previous["record"], current["record"]
        changes = []
        if order[after["risk_level"]] > order[before["risk_level"]] and after["risk_level"] != "unrated":
            changes.append(f"nível de risco elevado de {before['risk_level']} para {after['risk_level']}")
        if after["pep_declared"] in ("yes", "related") and before["pep_declared"] != after["pep_declared"]:
            changes.append("passou a declarar exposição política")
        if normalized(after["name"]) != normalized(before["name"]):
            changes.append("alteração de nome/razão social")
        old, new = before.get("declared_monthly_income"), after.get("declared_monthly_income")
        if old not in (None, "") and new not in (None, "") and Decimal(old) > 0:
            variation = abs(Decimal(new) - Decimal(old)) / Decimal(old) * 100
            if variation >= Decimal(settings["income_change_percent"]):
                changes.append(f"capacidade declarada variou {variation:.0f}% ({_money(old)} → {_money(new)})")
        if changes:
            alerts.append(_alert("profile_change", after, [],
                                 "Mudança cadastral: " + "; ".join(changes) + ".",
                                 {"previous_version": previous["version"], "current_version": current["version"],
                                  "changes": changes}, current["id"]))
    return alerts


def build_list_index(lists):
    by_document, by_name = defaultdict(list), defaultdict(list)
    for source in lists:
        meta = {k: source[k] for k in ("id", "label", "list_type", "reference", "data_date", "sha256")}
        for row in source["rows"]:
            entry = {"source": meta, "entry": row}
            if row["document"]:
                by_document[row["document"]].append(entry)
            by_name[row["normalized_name"]].append(entry)
    return by_document, by_name


def build_pep_index(rows):
    by_cpf, by_name = defaultdict(list), defaultdict(list)
    for row in rows:
        if re.fullmatch(r"\d{11}", row["cpf"] or ""):
            by_cpf[row["cpf"]].append(row)
        by_name[row.get("normalized_name") or normalized(row["name"])].append(row)
    return by_cpf, by_name


def _parties(client, operations):
    parties = {("client", client["document"]): {"role": "client", "name": client["name"],
                                                 "document": client["document"], "operations": []}}
    for op in operations:
        if not (op.get("counterparty_document") or op.get("counterparty_name")):
            continue
        if op.get("counterparty_document") == client["document"]:
            continue
        key = ("counterparty", op.get("counterparty_document") or normalized(op["counterparty_name"]))
        party = parties.setdefault(key, {"role": "counterparty", "name": op.get("counterparty_name", ""),
                                         "document": op.get("counterparty_document"), "operations": []})
        party["operations"].append(op)
    return list(parties.values())


def list_alerts(client, operations, list_index, pep_index, pep_source):
    alerts = []
    by_document, by_name = list_index
    for party in _parties(client, operations):
        name = normalized(party["name"]) if party["name"] else ""
        found = {}
        for entry in by_document.get(party["document"], []) if party["document"] else []:
            found[(entry["source"]["id"], entry["entry"]["row"])] = (entry, "document_exact")
        for entry in by_name.get(name, []) if name else []:
            key = (entry["source"]["id"], entry["entry"]["row"])
            if key in found:
                continue
            if party["document"] and entry["entry"]["document"] and entry["entry"]["document"] != party["document"]:
                continue  # Mesmo nome, documento diferente: pessoa distinta.
            found[key] = (entry, "name_only")
        for (source_id, row), (entry, basis) in sorted(found.items()):
            who = "Cliente" if party["role"] == "client" else "Contraparte"
            summary = (f"{who} {party['name'] or party['document']} coincide com '{entry['entry']['name']}' na lista "
                       f"{entry['source']['label']} ({'documento idêntico' if basis == 'document_exact' else 'somente nome — pode ser homônimo'}).")
            alerts.append(_alert("restricted_list_match", client, party["operations"][:50], summary,
                                 {"party_role": party["role"], "party_name": party["name"],
                                  "party_document": party["document"], "basis": basis,
                                  "list": entry["source"], "entry": entry["entry"]},
                                 [party["role"], party["document"] or name, source_id, row]))
        individual = party["document"] is None or len(party["document"]) == 11
        if pep_index and individual and (party["document"] or name):
            alerts.extend(_pep_alerts(client, party, name, pep_index, pep_source))
    return alerts


def _pep_alerts(client, party, name, pep_index, source):
    by_cpf, by_name = pep_index
    found = {}
    for row in by_cpf.get(party["document"] or "", []):
        found[row["row"]] = (row, "cpf_exact")
    for row in by_name.get(name, []) if name else []:
        if row["row"] in found:
            continue
        cpf_value = row["cpf"] or ""
        if party["document"] and re.fullmatch(r"\d{11}", cpf_value):
            continue  # CPF completo diferente: pessoa distinta.
        if party["document"] and "*" in cpf_value:
            if not all(a == "*" or a == b for a, b in zip(cpf_value, party["document"])):
                continue
            found[row["row"]] = (row, "name_masked_cpf")
        else:
            found[row["row"]] = (row, "name_only")
    alerts = []
    for row_number, (row, basis) in sorted(found.items()):
        who = "Cliente" if party["role"] == "client" else "Contraparte"
        labels = {"cpf_exact": "CPF idêntico", "name_masked_cpf": "nome e CPF mascarado compatíveis",
                  "name_only": "somente nome — pode ser homônimo"}
        alerts.append(_alert("pep_match", client, party["operations"][:50],
                             f"{who} {party['name'] or party['document']} coincide com PEP '{row['name']}' "
                             f"({row.get('role', '')}, {row.get('agency', '')}) — {labels[basis]}.",
                             {"party_role": party["role"], "party_name": party["name"],
                              "party_document": party["document"], "basis": basis, "pep_source": source,
                              "entry": row}, [party["role"], party["document"] or name, source["id"], row_number]))
    return alerts


def reassessment_alert(client, rules_seen, settings, operations=()):
    """Sugere reclassificar o cliente quando regras distintas disparam na janela configurada."""
    relevant = sorted(set(rules_seen) - {"risk_reassessment", "profile_change"})
    # Uma sugestão vigente (não encerrada) na janela basta; evita repetir a cada nova regra disparada.
    if "risk_reassessment" in rules_seen or len(relevant) < 2 or client["risk_level"] == "high":
        return []
    labels = ", ".join(RULE_LABELS[r] for r in relevant)
    return [_alert("risk_reassessment", client, list(operations)[:200],
                   f"{len(relevant)} tipos de alerta em {settings['reassessment_window_days']} dias ({labels}). "
                   f"Nível de risco declarado: {client['risk_level']}. Avalie a reclassificação.",
                   {"rules": relevant, "declared_risk": client["risk_level"]}, relevant)]


def monitor_client(versions, operations, settings, list_index, pep_index, pep_source, recent_rules, today):
    """Executa todas as regras para um cliente. `versions` está em ordem crescente de versão."""
    client = versions[-1]["record"]
    gaps = []
    alerts = []
    alerts += third_party_alerts(client, operations)
    alerts += structuring_alerts(client, operations, settings)
    income, income_gaps = income_alerts(client, operations, settings)
    alerts += income
    gaps += income_gaps
    alerts += early_settlement_alerts(client, operations, settings)
    alerts += cash_alerts(client, operations, settings)
    alerts += profile_change_alerts(versions, settings)
    alerts += list_alerts(client, operations, list_index, pep_index, pep_source)
    unknown = sum(1 for o in operations if o["kind"] != "contracting" and not o.get("counterparty_document"))
    if unknown:
        gaps.append(f"{unknown} operação(ões) sem documento da contraparte: pagamento por terceiro não verificável.")
    window_start = (today - timedelta(days=settings["reassessment_window_days"])).isoformat()
    recent = set(recent_rules)
    for alert in alerts:
        dates = [o["occurred_on"] for o in alert["operations"]]
        if not dates or max(dates) >= window_start:
            recent.add(alert["rule"])
    contributing = {}
    for alert in alerts:
        for op in alert["operations"]:
            contributing[op["external_id"]] = op
    ordered = sorted(contributing.values(), key=lambda o: (o["occurred_on"], o["external_id"]))
    alerts += reassessment_alert(client, recent, settings, ordered)
    return alerts, gaps
