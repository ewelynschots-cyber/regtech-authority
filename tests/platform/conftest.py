"""Testes da plataforma integrada (src/platform), trazidos do piloto.

Os testes criam organizações pelo cadastro público, que fica desligado por
padrão na aplicação. Aqui ele é ligado apenas durante cada teste.
"""
import pytest


@pytest.fixture(autouse=True)
def allow_public_registration(monkeypatch):
    monkeypatch.setenv("PLATFORM_ALLOW_PUBLIC_REGISTRATION", "1")
