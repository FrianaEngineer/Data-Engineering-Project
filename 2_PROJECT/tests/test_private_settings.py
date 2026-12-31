# The database address holds a password, and script messages are shown in the app's pipeline logs.
# Usage:  uv run pytest 2_PROJECT/tests/test_private_settings.py   (from the repo root)
import pytest

import daily_inputs


def test_the_missing_database_message_leaves_out_the_address(monkeypatch):
    monkeypatch.setenv('DB_BACKEND', 'postgres')
    monkeypatch.setenv('DATABASE_URL', 'postgresql://someone:hidden-word@db.example/app')
    monkeypatch.setattr(daily_inputs, 'database_exists', lambda: False)
    with pytest.raises(SystemExit) as stopped:
        daily_inputs.require_database()
    assert 'hidden-word' not in str(stopped.value) and 'db.example' not in str(stopped.value)
    assert 'no daily inputs yet' in str(stopped.value)
