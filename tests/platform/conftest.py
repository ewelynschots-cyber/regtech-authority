"""Testes da plataforma integrada (src/platform), trazidos do piloto.

Os testes criam organizações pelo cadastro público, que fica desligado por
padrão na aplicação. Aqui ele é ligado apenas durante cada teste.
"""
import pytest


@pytest.fixture(autouse=True)
def allow_public_registration(monkeypatch):
    monkeypatch.setenv("PLATFORM_ALLOW_PUBLIC_REGISTRATION", "1")


@pytest.fixture(autouse=True)
def legacy_session_fixtures(monkeypatch, request):
    # Apenas os cenários antigos simulam o segundo fator já validado.
    if request.module.__name__.split(".")[-1] != "test_rc_mfa":
        from cryptography.fernet import Fernet
        monkeypatch.setenv("PLATFORM_MFA_KEY", Fernet.generate_key().decode())
        monkeypatch.setattr("src.platform.mfa.verify", lambda *args: None)
