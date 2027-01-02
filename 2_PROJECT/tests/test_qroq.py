# The app's connection to Groq (app/ask_ai.py), down to the web request, with Groq's side played by the test: nothing leaves
# the computer and no API key is needed, so this runs on GitHub too. tests/test_ask_groq.py covers what the page does with the
# answers. To ask the real Groq a question: uv run python 2_PROJECT/app/ask_ai.py "how many patients are there"
import json

import httpx2       # the web client the openai package uses
import openai
import pytest

import ask_ai

MODEL = 'openai/gpt-oss-120b'


# Every web request the client makes lands here instead of on the internet. requests: what was asked.
@pytest.fixture
def groq(monkeypatch):
    monkeypatch.setenv('GROQ_API_KEY', 'not-a-real-key')
    requests, answer = [], {'status': 200, 'sql': 'SELECT 1 AS n'}

    def reply(request):
        requests.append(request)
        if answer['status'] != 200:
            return httpx2.Response(answer['status'], json={'error': {'message': 'account org_123 is over its limit'}})
        content = json.dumps({'sql': answer['sql'], 'explanation': 'one'})
        return httpx2.Response(200, json={'id': 'x', 'object': 'chat.completion', 'created': 0, 'model': MODEL, 'choices': [
            {'index': 0, 'finish_reason': 'stop', 'message': {'role': 'assistant', 'content': content}}]})
    monkeypatch.setattr(ask_ai, 'OpenAI', lambda **settings: openai.OpenAI(
        **settings, http_client=httpx2.Client(transport=httpx2.MockTransport(reply))))
    monkeypatch.setattr(ask_ai, 'messages', lambda question, *_: [{'role': 'user', 'content': question}])
    monkeypatch.setattr(ask_ai, 'run_sql', lambda sql, period=None: sql)
    return requests, answer


def sent(requests):
    return json.loads(requests[0].content)['messages'][-1]['content']


def test_a_question_reaches_groq_and_its_query_comes_back(groq):
    requests, _ = groq
    out = ask_ai.ask('how many patients are there', MODEL)
    assert (out['status'], out['sql']) == ('ok', 'SELECT 1 AS n')
    assert str(requests[0].url) == 'https://api.groq.com/openai/v1/chat/completions' and len(requests) == 1
    assert requests[0].headers['authorization'] == 'Bearer not-a-real-key'
    assert 'not-a-real-key' not in requests[0].content.decode()


def test_patient_ids_and_birth_dates_are_swapped_before_they_are_sent(groq):
    requests, answer = groq
    answer['sql'] = "SELECT 1 FROM core.admissions WHERE patient_id IN ('P990001', 'P990002')"
    out = ask_ai.ask('stays of p42 and P007 on 12/29/2026', MODEL)
    assert sent(requests) == 'stays of P990001 and P990002 on 12/29/2026'
    assert out['sql'] == "SELECT 1 FROM core.admissions WHERE patient_id IN ('P042', 'P007')"
    requests.clear()
    answer['sql'] = "SELECT 1 FROM core.patient_master WHERE birth_date = DATE '1900-01-01'"
    out = ask_ai.ask('who was born on 03/22/1949?', MODEL)
    assert '1949' not in requests[0].content.decode() and "DATE '1949-03-22'" in out['sql']


@pytest.mark.parametrize('status, says', [(429, 'limit'), (401, 'refused the API key'), (500, 'could not answer')])
def test_groq_saying_no_is_explained_without_its_own_words(groq, status, says):
    groq[1]['status'] = status
    out = ask_ai.ask('how many', MODEL)
    assert out['status'] == 'no_model' and says in out['error'] and 'org_123' not in out['error']


def test_without_a_key_nothing_is_sent(groq, monkeypatch):
    monkeypatch.delenv('GROQ_API_KEY')
    monkeypatch.setattr(ask_ai.db, '_read_env_file', dict)
    assert ask_ai.ask('how many', MODEL)['error'] == 'GROQ_API_KEY is not set' and groq[0] == []
