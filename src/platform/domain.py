import hashlib
import re
from typing import Literal
from pydantic import BaseModel, Field, field_validator


def normalize_cnpj(value: str) -> str:
    if re.search(r"[^0-9./\s-]", value):
        raise ValueError("Este piloto aceita apenas CNPJ numérico.")
    digits = re.sub(r"\D", "", value)
    if len(digits) != 14 or len(set(digits)) == 1:
        raise ValueError("CNPJ inválido.")
    for size in (12, 13):
        weights = ([5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2] if size == 12
                   else [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2])
        remainder = sum(int(n) * w for n, w in zip(digits[:size], weights)) % 11
        if int(digits[size]) != (0 if remainder < 2 else 11 - remainder):
            raise ValueError("Dígitos verificadores do CNPJ inválidos.")
    return digits


class Credentials(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=12, max_length=128)

    @field_validator("email")
    @classmethod
    def email_format(cls, value):
        value = value.strip().lower()
        if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value):
            raise ValueError("E-mail inválido.")
        return value


class Registration(Credentials):
    organization: str = Field(min_length=2, max_length=120)


class CompanyInput(BaseModel):
    cnpj: str
    name: str = Field(min_length=2, max_length=200)

    @field_validator("cnpj")
    @classmethod
    def validate_cnpj(cls, value):
        return normalize_cnpj(value)


class ReviewInput(BaseModel):
    decision: Literal["approve", "request_information", "reject"]
    rationale: str = Field(min_length=10, max_length=4000)

    @field_validator("rationale")
    @classmethod
    def meaningful_reason(cls, value):
        value = value.strip()
        if len(value) < 10:
            raise ValueError("Justifique a decisão com pelo menos 10 caracteres.")
        return value


def assess(payload: dict) -> dict:
    """Sinais cadastrais explicáveis; não infere fraude ou conformidade."""
    situation = payload.get("situacao_cadastral")
    if situation is None:
        level, finding = "inconclusivo", "A fonte não informou a situação cadastral."
    elif str(situation) != "2":
        level, finding = "atenção", "A situação cadastral informada pela fonte não é ativa."
    else:
        level, finding = "sem alerta cadastral", "A fonte informou situação cadastral ativa."
    return {
        "rule_version": "cadastro-v1", "level": level, "findings": [finding],
        "limitations": [
            "Consulta cadastral pontual; não inclui sanções, PEP, processos ou análise financeira.",
            "Os dados podem estar desatualizados. Situação ativa não comprova ausência de risco.",
            "A decisão depende de revisão humana e das evidências necessárias ao caso.",
        ],
    }


def password_hash(password: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 600_000).hex()
