import time
import pyotp
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import select
from src.platform.app import create_app
from src.platform import storage as db

CREDS = dict(email='test@example.test', password='local-test-password')
URL = '/api/auth/login'


@pytest.fixture
def account(monkeypatch):
    monkeypatch.setenv('PLATFORM_MFA_KEY', Fernet.generate_key().decode())
    with TestClient(create_app('sqlite://')) as client:
        setup = client.post('/api/auth/register', json=dict(**CREDS, organization='Teste')).json()
        assert setup['mfa'] == 'setup' and 'access_token' not in setup
        yield client, setup


def confirm(client, setup):
    code = pyotp.TOTP(setup['secret']).now()
    result = client.post(URL, json=dict(**CREDS, ticket=setup['ticket'], code=code))
    assert result.status_code == 200
    assert 'recovery_code' in result.json()
    return code, result.json()


def test_key_required(monkeypatch):
    monkeypatch.delenv('PLATFORM_MFA_KEY', raising=False)
    with pytest.raises(RuntimeError, match='PLATFORM_MFA_KEY'):
        create_app('sqlite://')


def test_replay_and_secrets(account):
    client, setup = account
    assert client.post(URL, json=dict(**CREDS, ticket='wrong', code='123456')).status_code == 401
    code, result = confirm(client, setup)
    assert client.post(URL, json=CREDS).json() == {'mfa': 'verify'}
    assert client.post(URL, json=dict(**CREDS, code=code)).status_code == 401
    with client.app.state.engine.connect() as c:
        row = c.execute(select(db.factors)).one()
        assert setup['secret'] not in row.secret
        assert result['recovery_code'] != row.recovery
        next_code = pyotp.TOTP(setup['secret']).at((row.last_step + 1)*30)
    assert 'access_token' in client.post(URL, json=dict(**CREDS, code=next_code)).json()


def test_recovery_revokes_sessions_and_rotates(account):
    client, setup = account
    _, result = confirm(client, setup)
    headers = {'Authorization': 'Bearer '+result['access_token']}
    assert client.get('/api/companies', headers=headers).status_code == 200
    recovery = dict(**CREDS, code=result['recovery_code'])
    new = client.post(URL, json=recovery).json()
    assert new['secret'] != setup['secret'] and 'access_token' not in new
    assert client.get('/api/companies', headers=headers).status_code == 401
    assert client.post(URL, json=CREDS).json() == {'mfa': 'verify'}
    _, renewed = confirm(client, new)
    assert renewed['recovery_code'] != result['recovery_code']
    assert client.post(URL, json=recovery).status_code == 401


def test_expired_ticket(account):
    client, setup = account
    with client.app.state.engine.begin() as c:
        c.execute(db.factors.update().values(expires=int(time.time())-1))
    res = client.post(URL, json=dict(**CREDS, ticket=setup['ticket'], code=pyotp.TOTP(setup['secret']).now()))
    assert res.status_code == 401


def test_second_factor_rate_limit(account):
    client, setup = account
    confirm(client, setup)
    for _ in range(5):
        assert client.post(URL, json=dict(**CREDS, code='invalid')).status_code == 401
    assert client.post(URL, json=CREDS).status_code == 429


def test_existing_session_removed_once(tmp_path):
    from src.platform.migrations import migrate, versions
    engine = db.make_engine('sqlite:///' + str(tmp_path / 'old.db'))
    migrate(engine)
    with engine.begin() as c:
        c.execute(versions.delete().where(versions.c.revision == 6))
        db.factors.drop(c)
        c.execute(db.sessions.insert().values(token_hash='prior', user_id='u', expires_at=2000000000))
    migrate(engine)
    with engine.begin() as c:
        assert not c.execute(select(db.sessions)).first()
        c.execute(db.sessions.insert().values(token_hash='after', user_id='u', expires_at=2000000000))
    migrate(engine)
    with engine.connect() as c:
        assert c.execute(select(db.sessions)).one().token_hash == 'after'
    engine.dispose()
