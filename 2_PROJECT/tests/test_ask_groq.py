# ask_ai.py with a model on Groq, without calling Groq: when it is used, what is sent, and what the page says when it
# doesn't answer.
import importlib
import json
from types import SimpleNamespace

import openai
import pytest

import ask_ai

MODEL, KEY = 'openai/gpt-oss-120b', 'gsk_hidden-word'


# Stands in for the OpenAI client and keeps what was asked of it. reply: the text it answers with, or an error to raise.
@pytest.fixture
def groq(monkeypatch):
    monkeypatch.setenv('GROQ_API_KEY', KEY)
    seen = SimpleNamespace(client=None, request=None, reply='{"sql": "SELECT 1 AS n", "explanation": "one"}')

    def create(**request):
        seen.request = request
        if isinstance(seen.reply, Exception):
            raise seen.reply
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=seen.reply))])

    def fake(**settings):
        seen.client = settings
        return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    monkeypatch.setattr(ask_ai, 'OpenAI', fake)
    monkeypatch.setattr(ask_ai, 'run_sql', lambda sql, period=None: sql)
    return seen


@pytest.mark.parametrize('key, model', [(KEY, MODEL), ('', 'qwen3:14b')])
def test_groq_is_used_when_there_is_a_key(key, model, monkeypatch):
    monkeypatch.delenv('ASK_MODEL', raising=False)
    monkeypatch.delenv('GROQ_API_KEY', raising=False)
    monkeypatch.setattr(ask_ai.db, '_read_env_file', lambda: {'GROQ_API_KEY': key})
    try:
        assert importlib.reload(ask_ai).DEFAULT_MODEL == model
    finally:
        monkeypatch.undo()
        importlib.reload(ask_ai)


def test_the_question_goes_to_groq_and_its_query_runs(groq):
    out = ask_ai.ask('how many', MODEL)
    assert (out['status'], out['sql'], out['rows']) == ('ok', 'SELECT 1 AS n', 'SELECT 1 AS n')
    assert groq.client['base_url'] == ask_ai.GROQ_URL and groq.client['api_key'] == KEY
    assert groq.request['response_format']['json_schema']['strict'] is True
    assert KEY not in json.dumps(groq.request)


def test_a_local_model_never_gets_the_groq_key(groq):
    ask_ai.ask('how many', 'qwen3:14b')
    assert groq.client['base_url'] == ask_ai.OLLAMA_URL and groq.client['api_key'] == 'ollama'


def test_a_query_from_groq_is_checked_too(groq):
    groq.reply = '{"sql": "SELECT * FROM core.daily_rows", "explanation": ""}'
    assert ask_ai.ask('q', MODEL)['status'] == 'blocked'


# Groq's own text can name the account (or anything else), so the page gets ours.
@pytest.mark.parametrize('kind, said', [
    (openai.RateLimitError, 'limit on questions'), (openai.AuthenticationError, 'refused the API key'),
    (openai.APITimeoutError, 'longer than'), (openai.InternalServerError, 'could not answer')])
def test_why_groq_did_not_answer(groq, kind, said):
    groq.reply = kind.__new__(kind, 'organization org_private')     # the real type, without a real web response
    out = ask_ai.ask('q', MODEL)
    assert out['status'] == 'no_model' and said in out['error'] and 'org_private' not in out['error']


def test_without_a_key_nothing_is_sent(groq, monkeypatch):
    monkeypatch.setattr(ask_ai, 'groq_key', lambda: '')
    assert ask_ai.ask('q', MODEL)['error'] == 'GROQ_API_KEY is not set' and groq.request is None
