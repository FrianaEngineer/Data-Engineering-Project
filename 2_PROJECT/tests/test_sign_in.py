# The demo accounts: the public password opens every role but admin, which has a private one.
# Usage:  uv run pytest 2_PROJECT/tests/test_sign_in.py   (from the repo root)
import tomllib

import pytest

import auth, demo_accounts


def test_the_public_password_opens_every_account_but_admin():
    text = demo_accounts.secrets_text('', 'a-private-one')
    users = tomllib.loads(text)['demo_users']
    opens = {u: auth.check_password(auth.DEMO_PASSWORD, a['password_hash']) for u, a in users.items()}
    assert opens == {'admin': False, 'reception': True, 'verifier': True, 'auditor': True}
    assert auth.check_password('a-private-one', users['admin']['password_hash'])
    assert 'a-private-one' not in text and auth.DEMO_PASSWORD not in text


@pytest.mark.parametrize('password', [auth.DEMO_PASSWORD, auth.DEMO_PASSWORD.lower(), 'short'])
def test_admin_can_not_get_the_public_or_a_short_password(password):
    with pytest.raises(ValueError):
        demo_accounts.secrets_text('', password)


def test_new_accounts_keep_the_other_secrets():
    other = 'DATABASE_URL = "postgresql://example/db"\n\n[other]\nkey = "kept"\n'
    once = demo_accounts.secrets_text(other, 'private-pass-1')
    twice = demo_accounts.secrets_text(once + '\n[last]\nkey = "kept too"\n', 'private-pass-2')
    found = tomllib.loads(twice)
    assert found['DATABASE_URL'].endswith('/db') and found['other']['key'] == 'kept' and found['last']['key'] == 'kept too'
    assert auth.check_password('private-pass-2', found['demo_users']['admin']['password_hash'])
    assert twice.count('[demo_users.admin]') == 1 and twice.count('# Demo accounts') == 1
