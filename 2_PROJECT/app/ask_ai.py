# ask_ai.py: turns a plain question ("which patient has been admitted the most?") into a SQL query with an LLM
# (on Groq, or on this computer with Ollama), then runs that query safely on the core tables (and gold, for coverage history).
#
# How it fits together (read the sections in order):
#
#   1. SETTINGS        where Groq and Ollama are and which models we use
#   2. THE CLIENT      one OpenAI client, pointed at Groq or Ollama instead of OpenAI
#   3. THE SCHEMA      the tables and columns we describe to the model (core, plus gold for coverage history)
#   4. THE PROMPT      the instructions and the question we send
#   5. CHAT + JSON     one chat-completions call that asks for a JSON reply, and reading that reply
#   6. SAFETY CHECKS   the SQL must be a single SELECT on the tables in section 3, with no age worked out backwards,
#                      or it never runs
#   7. RUNNING IT      a read-only transaction that is always rolled back, with a time limit
#   8. ask()           the whole trip: question -> model -> JSON -> checks -> rows
#
# Groq and Ollama both speak the OpenAI API, so the official `openai` Python package works with either: we only change
# base_url and the key.
#   Groq     runs the model on its own servers. It is used when GROQ_API_KEY is set. Groq gets the question, the rules and
#            table descriptions below and the first and last admission date, never a patient's row or the answer.
#   Ollama   runs the model on this computer (http://localhost:11434/v1), so nothing leaves it. Used without a Groq key.
#
# Try it from the project folder:
#   uv run python 2_PROJECT/app/ask_ai.py "how many times has P004 been admitted"
#   uv run python 2_PROJECT/app/ask_ai.py "what is the most common admission type" --model sqlcoder-chat:latest
import json
import os
import re
import sys
import time
from datetime import date
from pathlib import Path

from openai import APITimeoutError, AuthenticationError, OpenAI, RateLimitError

sys.path.insert(0, str(Path(__file__).resolve().parent))
import store
import dates    # engineering/dates.py, on the path once store.py is imported
import db       # engineering/db.py, which reads 2_PROJECT/.env (store.py puts its folder on the path)


# ================================================================ 1. SETTINGS
# From the environment, or else 2_PROJECT/.env. (Streamlit Cloud puts the app's secrets in the environment.)
def setting(name, default=''):
    return (os.environ.get(name) or db._read_env_file().get(name) or default).strip()


GROQ_URL = 'https://api.groq.com/openai/v1'


# Read each time it is needed, so the key is never kept in a module variable, printed or put in an error.
def groq_key():
    return setting('GROQ_API_KEY')


# Ollama's OpenAI-compatible address. Change it with the OLLAMA_URL environment variable if Ollama runs elsewhere.
OLLAMA_URL = setting('OLLAMA_URL', 'http://localhost:11434/v1')

# The models we compare (the names `ollama list` shows). Each has a few settings, because the models behave
# differently:
#   host       'groq' for a model on Groq; without it the model is on Ollama.
#   json_mode  'schema': the reply must match REPLY_SCHEMA (section 5), which Groq's gpt-oss models support.
#              True: ask Ollama to force the reply to be valid JSON (response_format, section 5).
#              sqlcoder fails with "Failed to initialize samplers" when JSON is forced, so for it we only ask for
#              JSON in the prompt and read the reply more loosely (it answers with plain SQL).
#   prompt     how the prompt is sent (section 4). 'chat': a system message with the rules and a user message with
#              the question. 'sqlcoder': one user message in the format sqlcoder was trained on.
#
# sqlcoder needs one setup step. It is a completion model, not a chat model: its Ollama template has no chat
# format, so the chat-completions API wrapped our messages in a format it doesn't know, and it copied the prompt
# back instead of answering. ollama/sqlcoder-chat.Modelfile makes "sqlcoder-chat", the same model with a template
# that passes our message through unchanged. Make it once with:
#   ollama create sqlcoder-chat -f 2_PROJECT/app/ollama/sqlcoder-chat.Modelfile
#   stop       text that ends the reply. sqlcoder doesn't stop by itself after its answer: it goes on to make up
#              the next question and answer until max_tokens, which took 95 seconds.
#   extra      extra fields sent with the request. qwen3.5 "thinks" before it answers, which took over 100 seconds
#              for one question here; reasoning_effort 'none' turns the thinking off (15 seconds). qwen3 thinks too,
#              so it gets the same setting. gpt-oss always thinks, so it is kept short ('low').
#   max_tokens the longest reply, when it isn't MAX_TOKENS: gpt-oss's thinking counts towards it.
GPT_OSS = {'host': 'groq', 'prompt': 'chat', 'json_mode': 'schema', 'stop': None, 'extra': {'reasoning_effort': 'low'},
           'max_tokens': 1500}
MODELS = {
    'openai/gpt-oss-120b': GPT_OSS,
    'openai/gpt-oss-20b': GPT_OSS,
    'qwen3.5:4b': {'prompt': 'chat', 'json_mode': True, 'stop': None, 'extra': {'reasoning_effort': 'none'}},
    'qwen3:14b': {'prompt': 'chat', 'json_mode': True, 'stop': None, 'extra': {'reasoning_effort': 'none'}},
    'sqlcoder-chat:latest': {'prompt': 'sqlcoder', 'json_mode': False,
                             'stop': ['[/SQL]', '[SQL]', '[QUESTION]', '<|endoftext|>'], 'extra': {}},
}
# The model the Ask the data page uses: Groq's when there is a key, else the local one. ASK_MODEL (in .env or the
# environment) picks another.
DEFAULT_MODEL = setting('ASK_MODEL', 'openai/gpt-oss-120b' if groq_key() else 'qwen3:14b')

TIMEOUT_SECONDS = 180   # the longest we wait for one reply from a local model
GROQ_SECONDS = 30       # the same for Groq, which usually answers in a second or two
MAX_TOKENS = 600        # the longest reply (about 450 words); stops a model that keeps writing
MAX_ROWS = 200          # the most rows a query may return
QUERY_SECONDS = 5       # the longest a query may run on the database


# ================================================================ 2. THE CLIENT
def on_groq(model):
    return MODELS.get(model, {}).get('host') == 'groq'


# The same client you would use for OpenAI. Ollama ignores the API key, but the package needs one, so any text does.
def client(model=''):
    if on_groq(model):
        return OpenAI(base_url=GROQ_URL, api_key=groq_key(), timeout=GROQ_SECONDS, max_retries=0)
    return OpenAI(base_url=OLLAMA_URL, api_key='ollama', timeout=TIMEOUT_SECONDS, max_retries=0)


# Which of these models can be used now? GET /v1/models, the OpenAI "list models" call, on each host they are on.
def available_models(models=tuple(MODELS)):
    found = set()
    for example in {on_groq(m): m for m in models}.values():
        if on_groq(example) and not groq_key():
            continue
        try:
            found |= {m.id for m in client(example).models.list().data}
        except Exception:
            pass
    return [m for m in models if m in found]


# Why a model gave no reply, in words for the page. Groq's own text is left out: it can name the account.
def no_reply(model, e):
    if not on_groq(model):
        return f'Couldn\'t reach {model} through Ollama at {OLLAMA_URL}: {e}'
    if isinstance(e, RateLimitError):
        return 'Groq\'s limit on questions is reached; try again in a minute, or tomorrow if it lasts'
    if isinstance(e, AuthenticationError):
        return 'Groq refused the API key; check GROQ_API_KEY'
    if isinstance(e, APITimeoutError):
        return f'Groq took longer than {GROQ_SECONDS} seconds'
    return f'Groq could not answer: {type(e).__name__}'


# ================================================================ 3. THE SCHEMA
# Patients, admissions and facilities come from core, which is filled from each GREEN or YELLOW run after its own second
# round of checks. Core keeps no coverage history, so two gold tables cover that. The core can have
# one stay where gold has two (the admission type changed), so gold's admission_id is left out and the model can't join
# on it. The model is never told about daily rows or held rows, and section 6 refuses any other table.
# A column is TEXT unless 'types' says otherwise.
TABLES = {
    'core.patient_master': {
        'about': 'one row per person',
        'columns': {'patient_id': 'P001, P002, ... one per person, never changes', 'birth_date': 'date of birth',
                    'sex': 'M or F', 'region': 'where the patient lives: Northeast, South, Midwest or West',
                    'city': 'the city the patient lives in',
                    'coverage_type': 'current coverage: Medicare, Medicaid or Commercial'},
        'types': {'birth_date': 'DATE'},
    },
    'core.admissions': {
        'about': 'one row per visit, so one patient can have many rows',
        'columns': {'admission_id': 'A001, A002, ... one per visit, never repeats',
                    'patient_id': 'the person, joins to core.patient_master; repeats for every visit',
                    'facility_id': 'joins to core.facilities', 'admit_date': 'when the visit started',
                    'discharge_date': 'when it ended; NULL while the patient is still in hospital',
                    'admission_type': 'Elective, Emergency or Urgent',
                    'length_of_stay': 'days in hospital; NULL while still in hospital'},
        'types': {'admit_date': 'DATE', 'discharge_date': 'DATE', 'length_of_stay': 'INTEGER'},
    },
    'core.facilities': {
        'about': 'one row per facility',
        'columns': {'facility_id': 'F001, F002, F003',
                    'facility_name': 'North / Central / South Public Medical Center'},
    },
    'gold_admission_coverage': {
        'about': 'one row per visit, only for questions about coverage at admission, at discharge or changes',
        'columns': {'patient_id': 'P001, ...', 'facility_id': 'F001, ...', 'admit_date': 'YYYY-MM-DD',
                    'coverage_at_admit': 'Medicare, Medicaid or Commercial, when admitted',
                    'coverage_at_discharge': 'coverage when discharged',
                    'changed_during_stay': 'yes or no', 'patient_changed_coverage': 'yes or no, ever'},
    },
    'gold_scd2_coverage_history': {
        'about': 'every coverage period of every patient',
        'columns': {'patient_id': 'P001, ...', 'coverage_type': 'Medicare, Medicaid or Commercial',
                    'effective_from': 'YYYY-MM-DD', 'effective_to': 'YYYY-MM-DD, 9999-12-31 if current',
                    'current_flag': '1 for the current period, else 0'},
    },
}


def schema_text(tables):
    lines = []
    for table, info in tables.items():
        lines.append(f'TABLE {table} -- {info["about"]}')
        types = info.get('types', {})
        lines += [f'  {col} {types.get(col, "TEXT")} -- {note}' for col, note in info['columns'].items()]
    return '\n'.join(lines)


# ================================================================ 4. THE PROMPT
# A chat is a list of messages. The "system" message sets the rules; the "user" message is the question.
# We ask for a JSON object with two keys, so the answer is easy to read in code:
#   {"sql": "SELECT ...", "explanation": "one sentence on what the query counts"}
#
# These are the only rules the page uses. The earlier versions, written for the gold tables, are in
# evaluation/old_prompts.json so compare_models.py can still measure against them.
#
# Sample questions with the correct query, shown to both models at the end of the rules. They come from
# evaluation/ask_questions_ids.json; compare_models.py leaves a question out of the test when its answer is given here.
EXAMPLES = [
    ('how many patients have been admitted',
     'SELECT COUNT(DISTINCT patient_id) FROM core.admissions'),
    ('which patient has been admitted the most',
     'SELECT patient_id, COUNT(*) AS n FROM core.admissions GROUP BY patient_id ORDER BY n DESC LIMIT 1'),
    ('how many patients have been admitted more than once',
     'SELECT COUNT(*) FROM (SELECT patient_id FROM core.admissions GROUP BY patient_id HAVING COUNT(*) > 1) AS t'),
    ('which admission had the longest stay',
     'SELECT admission_id FROM core.admissions ORDER BY length_of_stay DESC NULLS LAST LIMIT 1'),
    ('which patient had the longest stay',
     'SELECT patient_id FROM core.admissions ORDER BY length_of_stay DESC NULLS LAST LIMIT 1'),
    ('which patient was admission A014 for',
     "SELECT patient_id FROM core.admissions WHERE admission_id = 'A014'"),
    ('how many female patients have been admitted',
     'SELECT COUNT(DISTINCT a.patient_id) FROM core.admissions a JOIN core.patient_master p ON p.patient_id = a.patient_id '
     "WHERE p.sex = 'F'"),
    ('how many admissions were for female patients',
     "SELECT COUNT(*) FROM core.admissions a JOIN core.patient_master p ON p.patient_id = a.patient_id WHERE p.sex = 'F'"),
    ('how many patients were admitted to the Central Public Medical Center',
     'SELECT COUNT(DISTINCT a.patient_id) FROM core.admissions a JOIN core.facilities f ON f.facility_id = '
     "a.facility_id WHERE f.facility_name = 'Central Public Medical Center'"),
    ('how many admissions have no discharge date yet',
     'SELECT COUNT(*) FROM core.admissions WHERE discharge_date IS NULL'),
    ('what was the average age at admission in October 2026',
     'SELECT ROUND(AVG(EXTRACT(YEAR FROM AGE(a.admit_date, p.birth_date))), 1) FROM core.admissions a '
     'JOIN core.patient_master p ON p.patient_id = a.patient_id '
     "WHERE a.admit_date >= '2026-10-01' AND a.admit_date < '2026-11-01'"),
    ('how many patients were admitted in October 2026 and what were their sex and age',
     'SELECT COUNT(*) OVER () AS patients, p.patient_id, p.sex, EXTRACT(YEAR FROM AGE(MIN(a.admit_date), p.birth_date)) '
     'AS age FROM core.admissions a JOIN core.patient_master p ON p.patient_id = a.patient_id '
     "WHERE a.admit_date >= '2026-10-01' AND a.admit_date < '2026-11-01' "
     'GROUP BY p.patient_id, p.sex, p.birth_date ORDER BY p.patient_id'),
]


def examples_text(prefix=''):
    return '\n'.join(f'{prefix}Question: {q}\n{prefix}SQL: {sql}' for q, sql in EXAMPLES)


PROMPT = """You turn questions about hospital admissions into one SQL query for {dialect}.

Tables:
{schema}

What each ID means:
- patient_id (P004) is one person. It never changes, and it repeats in core.admissions, once for every visit.
- admission_id (A012) is one visit. Every visit gets a new one, so it never repeats.
- Facts about the person (birth_date, sex, region, current coverage) are in core.patient_master. Facts about the visit
  (dates, length_of_stay, admission_type, facility_id) are in core.admissions. Join them on patient_id when a
  question needs both.

Rules:
- Write exactly one SELECT statement. Never change data.
- Use only the tables above, spelled exactly as written. Use a column only from a table that lists it.
- Only filter by date, facility, type or patient when the question asks for it.
- "How many" asks for one number: SELECT only the COUNT.
- "Patients" means people: use COUNT(DISTINCT patient_id) in core.admissions, and COUNT(DISTINCT a.patient_id) after a
  join. "Admissions", "visits", "stays" and "times admitted" mean visits: use COUNT(*).
- After a join, write the table's letter before every column (a.patient_id, p.sex): patient_id is in both tables.
- When the question asks which patient, return patient_id. When it asks which admission, return admission_id.
- A patient is still in hospital when discharge_date IS NULL. Never compare a date or a number with ''. A
  length_of_stay of 0 is a stay of zero days.
- length_of_stay is a number: use AVG, MIN, MAX and SUM on it directly, and ROUND(AVG(length_of_stay), 1) for an
  average.
- "Which admission (or patient) had the longest stay" is about one visit: no GROUP BY, ORDER BY length_of_stay DESC
  NULLS LAST LIMIT 1.
- "Which type (or facility) has the longest average stay" compares groups: GROUP BY that column and
  ORDER BY AVG(length_of_stay) DESC NULLS LAST LIMIT 1.
- First or earliest is MIN of a date; last, latest or most recent is MAX. A month is admit_date >= 'YYYY-MM-01' AND
  admit_date < the first of the next month. For the oldest patient, ORDER BY birth_date ASC.
- Age is not stored. Work it out in whole years with the later date first and birth_date second: age at admission is
  EXTRACT(YEAR FROM AGE(a.admit_date, p.birth_date)), age today is EXTRACT(YEAR FROM AGE(CURRENT_DATE, p.birth_date)).
  The other way round gives a negative age.
- Use AVG for age only when the question says "average". "Their age" means each patient's age: return one row per
  patient, GROUP BY p.patient_id, p.sex, p.birth_date, with the age at their first visit,
  EXTRACT(YEAR FROM AGE(MIN(a.admit_date), p.birth_date)), and COUNT(*) OVER () AS patients in front when it also asks
  how many.
{dates}- "north", "central" and "south" are facilities F001, F002 and F003.
- For "most" or "most common", return the value and its count, biggest first. The most common region is
  SELECT region, COUNT(*) AS n FROM core.patient_master GROUP BY region ORDER BY n DESC LIMIT 1.
- "Most common admission" means admission_type. An admission_id is unique, so it is never the most common.
- "Most common A and B" asks two questions: find each in its own subquery, with the same filter in both, and return one
  row. The most common sex and region is SELECT (SELECT sex FROM core.patient_master GROUP BY sex ORDER BY COUNT(*) DESC
  LIMIT 1) AS sex, (SELECT region FROM core.patient_master GROUP BY region ORDER BY COUNT(*) DESC LIMIT 1) AS region.
- "Coverage type" means current coverage, coverage_type in core.patient_master. Coverage at admission or at a facility is
  coverage_at_admit in gold_admission_coverage, which has its own facility_id. Use the gold_ tables only for those,
  coverage at discharge, coverage changes and coverage periods.
- Every column in the gold_ tables is text. To join gold_admission_coverage g to core.admissions a, use
  g.patient_id = a.patient_id AND g.admit_date = CAST(a.admit_date AS TEXT).

Sample questions with the right SQL. Follow the pattern, but take IDs, dates and filters from the question you are
asked, never from a sample:
{examples}

Reply with only a JSON object, no other text:
{{"sql": "<the query>", "explanation": "<one short sentence saying what the query returns>"}}"""

# sqlcoder's own prompt format (from its model card): the task, the schema, then the start of the answer for it to
# finish. It writes plain SQL and ends with [/SQL], so it gets no JSON instructions. It answers best when the prompt
# has only these sections, so our rules and samples go in as SQL comments above the tables (an extra "Instructions"
# section made it write sentences instead of SQL).
SQLCODER_PROMPT = """### Task
Generate a SQL query to answer [QUESTION]{question}[/QUESTION]

### Database Schema
The query will run on a {dialect} database with the following schema:
{notes}
{schema}

### Answer
Given the database schema, here is the SQL query that answers [QUESTION]{question}[/QUESTION]
[SQL]
"""


SQLCODER_NOTES = ('-- patient_id is one person and repeats for every visit. '
                  'admission_id is one visit and never repeats.\n'
                  '-- Count patients with COUNT(DISTINCT patient_id) and admissions with COUNT(*).\n'
                  '-- discharge_date and length_of_stay are NULL while the patient is still in hospital.\n'
                  '-- Age at admission is EXTRACT(YEAR FROM AGE(admit_date, birth_date)): the later date goes first.\n'
                  '{dates}')


# Each version of the rules: its text for chat models, its tables, and the comments sqlcoder gets above the tables.
PROMPTS = {'core': {'rules': PROMPT, 'tables': TABLES, 'notes': f'{SQLCODER_NOTES}\n{examples_text("-- ")}'}}
DEFAULT_PROMPT = 'core'


# The dates the data covers, as one more rule. A model doesn't know them: asked about "november" with no year, it guessed
# 2023 and counted 0. They are read from core.admissions for every question, so they stay right as days are added.
# Returns '' when there are no admissions to read. mark: what the line starts with ('- ' for a rule, '-- ' for SQL).
def dates_text(mark='- '):
    try:
        first, last = run_sql('SELECT CAST(MIN(admit_date) AS TEXT) AS first, CAST(MAX(admit_date) AS TEXT) AS last '
                              'FROM core.admissions').iloc[0]
        month = date.fromisoformat(last).strftime('%B')
    except Exception:
        return ''
    return (f'{mark}Admissions run from {first} to {last}. When the question names a month or a day without a year, use the '
            f'latest year that falls in these dates: {month} is {last[:7]}.\n')


def messages(question, style='chat', prompt=None):
    version = PROMPTS[prompt or DEFAULT_PROMPT]
    dialect = 'PostgreSQL' if store.backend_label() == 'Postgres' else 'DuckDB'
    schema = schema_text(version['tables'])
    if style == 'sqlcoder':
        return [{'role': 'user', 'content': SQLCODER_PROMPT.format(question=question, dialect=dialect,
                                                                  notes=version['notes'].format(dates=dates_text('-- ')),
                                                                  schema=schema)}]
    return [
        {'role': 'system', 'content': version['rules'].format(dialect=dialect, schema=schema,
                                                              examples=examples_text(), dates=dates_text())},
        {'role': 'user', 'content': question},
    ]


# A question for Groq leaves this computer, so patient IDs and birth dates in it are swapped for made-up ones first, and put
# back in the SQL that comes back. Returns (the question to send, {made-up value: real value}).
_BORN = re.compile(r'(?i)((?:born|birth\s*date|birthday|date of birth|dob)\b[^\d]{0,20})'
                   r'(\d{4}[-/.]\d{1,2}[-/.]\d{1,2}|\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}|[a-z]{3,9}\.? \d{1,2},? \d{4}|\d{1,2} [a-z]{3,9} \d{4})')


def without_patient_details(question):
    back = {}

    def pid(m):
        real = f'P{int(m[1]):03d}'
        fake = next((f for f, v in back.items() if v == real), None) or f'P{990001 + len(back)}'
        back[fake] = real
        return fake

    def born(m):
        d = dates.parse(m[2])
        fake = f'1900-01-{len(back) + 1:02d}'
        back[fake] = d.isoformat() if d else m[2]
        return m[1] + fake
    return re.sub(r'(?i)\bp[\s-]?(\d{1,6})\b', pid, _BORN.sub(born, question)), back


def put_back(text, back):
    for fake, real in back.items():
        text = text.replace(fake, real)
    return text


# ================================================================ 5. CHAT + JSON
# One call to POST /v1/chat/completions. The parts that matter:
#   model            which model answers
#   messages         the chat from section 4 (in the model's prompt style)
#   temperature 0    the most likely answer every time, so the same question gives the same SQL
#   max_tokens       a cap on the reply's length
#   stop             text that ends the reply early (section 1)
#   response_format  {"type": "json_object"} makes Ollama only produce valid JSON (when the model supports it);
#                    "json_schema" makes Groq's gpt-oss models reply with exactly the two keys we read
# The reply text is in response.choices[0].message.content.
REPLY_SCHEMA = {'type': 'object', 'properties': {'sql': {'type': 'string'}, 'explanation': {'type': 'string'}},
                'required': ['sql', 'explanation'], 'additionalProperties': False}


def chat(question, model, prompt=None):
    settings = MODELS.get(model, {'prompt': 'chat', 'json_mode': True, 'stop': None, 'extra': {}})
    request = {'model': model, 'messages': messages(question, settings['prompt'], prompt), 'temperature': 0,
               'max_tokens': settings.get('max_tokens', MAX_TOKENS)}
    if settings['stop']:
        request['stop'] = settings['stop']
    if settings['json_mode'] == 'schema':
        request['response_format'] = {'type': 'json_schema',
                                      'json_schema': {'name': 'query', 'strict': True, 'schema': REPLY_SCHEMA}}
    elif settings['json_mode']:
        request['response_format'] = {'type': 'json_object'}
    response = client(model).chat.completions.create(**request, extra_body=settings['extra'] or None)
    return response.choices[0].message.content or ''


# The reply should be a JSON object, but a model that isn't forced into JSON may wrap it in text or ```json
# fences, or skip the JSON and just write SQL. We try, in order: the whole reply as JSON, the first {...} in it,
# then a ```sql block or a bare SELECT. sqlcoder's prompt markers ([SQL], [/SQL], [QUESTION], ...) are removed.
# Returns (sql, explanation).
def read_reply(text):
    text = re.sub(r'\[/?(SQL|QUESTION)\]', '', text or '')
    for candidate in (text, *re.findall(r'\{.*\}', text, re.S)):
        try:
            data = json.loads(candidate)
        except (json.JSONDecodeError, TypeError):
            continue
        if isinstance(data, dict) and data.get('sql'):
            return str(data['sql']).strip(), str(data.get('explanation', '')).strip()
    block = re.search(r'```(?:sql)?\s*(.+?)```', text, re.S | re.I)
    bare = re.search(r'\b(SELECT|WITH)\b.+', text, re.S | re.I)
    sql = (block.group(1) if block else bare.group(0) if bare else '').strip()
    return sql, ''


# ================================================================ 6. SAFETY CHECKS
# A model can write anything, so its SQL is checked before it runs. Section 7 adds a second guard (a read-only
# transaction that is rolled back), so even a query that slipped past these checks couldn't change anything.
FORBIDDEN = r'\b(insert|update|delete|merge|drop|alter|create|truncate|grant|revoke|copy|call|execute|vacuum|' \
            r'attach|detach|install|load|pragma|set|reset)\b'


# The arguments of every call to a function in the SQL, split at the commas that aren't inside inner brackets.
def _calls(name, sql):
    for m in re.finditer(rf'\b{name}\s*\(', sql, re.I):
        args, depth = [''], 1
        for ch in sql[m.end():]:
            depth += (ch == '(') - (ch == ')')
            if depth == 0:
                break
            if ch == ',' and depth == 1:
                args.append('')
            else:
                args[-1] += ch
        yield args


# birth_date, maybe inside EXTRACT(YEAR FROM ...), CAST(... AS DATE) or DATE_PART('year', ...), with something taken
# away from it. Taking away a number or an interval only moves the date, so that is allowed.
BIRTH_MINUS = re.compile(r'(?:\b\w+\s*\([^()]*?)?(?:\b\w+\.)?\bbirth_date\b(?:\s*::\s*\w+|\s+as\s+\w+)?[\s)]*'
                         r'(?:::\s*\w+\s*)?-(?!-)(?!\s*(?:interval\b|\d))', re.I)


# Does the SQL work out an age backwards (birth date minus a later date)? The query would run, but every age would be
# negative. AGE(a, b) is a - b; DATE_DIFF(part, a, b) is b - a.
def reversed_age(sql):
    def birth(text):
        return re.search(r'\bbirth_date\b', text, re.I)
    if any(len(args) == 2 and birth(args[0]) and not birth(args[1]) for args in _calls('age', sql)):
        return True
    if any(len(args) == 3 and birth(args[2]) and not birth(args[1]) for args in _calls('date_?diff', sql)):
        return True
    # "admit year - birth year - 1 if no birthday yet" is right: there birth_date is itself being taken away.
    return any(not sql[:m.start()].rstrip(' \n\t(').endswith('-') for m in BIRTH_MINUS.finditer(sql))


# Returns the reason the SQL is refused, or '' when it's fine to run. tables: the ones the model was told about.
def check_sql(sql, tables=TABLES):
    s = sql.strip().rstrip(';').strip()
    if not s:
        return 'The model wrote no SQL.'
    if ';' in s:
        return 'Only one statement is allowed.'
    if not re.match(r'(select|with)\b', s, re.I):
        return 'Only SELECT queries are allowed.'
    if re.search(FORBIDDEN, s, re.I):
        return f'The query uses a word that could change data: {re.search(FORBIDDEN, s, re.I).group(0)}.'
    # System tables, and functions that read files, other databases or other tables (Postgres pg_*, lo_*, dblink;
    # DuckDB read_*, glob, query), or a file name in quotes after FROM (DuckDB can read a file that way).
    if re.search(r'\bpg_|information_schema|\blo_\w+\s*\(|\bdblink|\bread_\w+\s*\(|\bglob\s*\(|'
                 r'\bquery(_table)?\s*\(|\b(from|join)\s+\'', s, re.I):
        return 'The query reads system tables or files.'
    # Every name after FROM or JOIN must be an allowed table, a name the query defines itself (WITH name AS (...)), or
    # a column. A name followed by ( is a function, not a table. The FROM in EXTRACT(YEAR FROM a.admit_date) is taken out
    # first: what follows it is a date, never a table.
    ctes = {m.lower() for m in re.findall(r'(?:with|,)\s*(\w+)\s+as\s*\(', s, re.I)}
    columns = {c for info in tables.values() for c in info['columns']}
    # A core table may also be written without "core.": Postgres finds it either way.
    allowed = {*tables, *(t.split('.')[-1] for t in tables)}
    used = {m.lower().strip('"') for m in re.findall(r'\b(?:from|join)\s+([\w."]+)\b(?!\s*\()',
                                                      re.sub(r'\bextract\s*\(\s*\w+\s+from\b', 'extract(', s,
                                                             flags=re.I), re.I)}
    other = sorted(used - allowed - ctes - columns)
    if other:
        return 'The query uses tables outside the released data: ' + ', '.join(other) + '.'
    if reversed_age(s):
        return 'The query works out age backwards (birth date minus a later date), which gives negative ages.'
    return ''


# ================================================================ 7. RUNNING IT
# The time period picked at the top of the app (period.Period). The model isn't told about it: its query runs as
# written, but on copies of the tables that hold only the period. Each table the query reads becomes a WITH query of the
# same name without "core.", which the database uses in place of the real table. Admissions count by the date they
# started, patients when they had such an admission, and a coverage period when it overlaps the dates.
def in_period(sql, period):
    s = sql.strip().rstrip(';')
    if period is None or period.everything:
        return s
    between = f"BETWEEN DATE '{date.fromisoformat(period.first)}' AND DATE '{date.fromisoformat(period.last)}'"
    copies = {
        'core.patient_master': f'patient_id IN (SELECT patient_id FROM core.admissions WHERE admit_date {between})',
        'core.admissions': f'admit_date {between}',
        'gold_admission_coverage': f'CAST(admit_date AS DATE) {between}',
        'gold_scd2_coverage_history': f"effective_from <= '{period.last}' AND effective_to >= '{period.first}'",
    }
    kept = []
    for table, where in copies.items():
        name = table.split('.')[-1]
        if re.search(rf'\b{name}\b', s, re.I):
            kept.append(f'{name} AS (SELECT * FROM {table} WHERE {where})')
            s = re.sub(rf'\bcore\.{name}\b', name, s, flags=re.I)
    return f'WITH {", ".join(kept)} SELECT * FROM ({s}) AS in_period' if kept else s


# The same pattern as the app's "Query the database" page: open a transaction, make it read-only, run the query,
# and always roll back. A time limit stops a runaway query, and the outer SELECT caps the rows.
def run_sql(sql, period=None):
    s = in_period(sql, period)
    with store.connect() as con:
        con.execute('BEGIN TRANSACTION')
        try:
            if con.backend == 'postgres':
                con.execute('SET TRANSACTION READ ONLY')
                con.execute(f"SET LOCAL statement_timeout = '{QUERY_SECONDS}s'")
            return con.execute(f'SELECT * FROM ({s}) AS answer LIMIT {MAX_ROWS}').df()
        finally:
            con.execute('ROLLBACK')


# ================================================================ 8. ask()
# The whole trip for one question. Returns a dict that says what happened at each step, so the page and the
# model comparison can show it:
#   model, prompt, question, seconds (the model's reply time)
#   reply        the model's raw text           sql, explanation   read from the reply
#   status       ok | no_model | bad_reply | blocked | sql_error
#   error        why, when status isn't ok      rows               a pandas DataFrame when status is ok
def ask(question, model=None, prompt=None, period=None):
    model, prompt = model or DEFAULT_MODEL, prompt or DEFAULT_PROMPT
    out = {'model': model, 'prompt': prompt, 'question': question, 'seconds': None, 'reply': '', 'sql': '',
           'explanation': '', 'status': 'ok', 'error': '', 'rows': None}
    if on_groq(model) and not groq_key():
        out.update(status='no_model', error='GROQ_API_KEY is not set')
        return out
    start = time.time()
    try:
        sent, back = without_patient_details(question) if on_groq(model) else (question, {})
        out['reply'] = put_back(chat(sent, model, prompt), back)      # step 1: ask the model
    except Exception as e:
        out.update(status='no_model', error=no_reply(model, e))
        return out
    out['seconds'] = round(time.time() - start, 1)
    out['sql'], out['explanation'] = read_reply(out['reply'])        # step 2: read its JSON
    if not out['sql']:
        out.update(status='bad_reply', error='The reply had no SQL in it.')
        return out
    problem = check_sql(out['sql'], PROMPTS[prompt]['tables'])        # step 3: check the SQL
    if problem:
        out.update(status='blocked', error=problem)
        return out
    return run_answer(out, period)                                    # step 4: run it, read-only


# Runs the query of an answer from ask() and fills in its rows. The page calls it again when the period changes.
def run_answer(out, period=None):
    try:
        out.update(status='ok', error='', rows=run_sql(out['sql'], period))
    except Exception as e:
        out.update(status='sql_error', error=str(e).strip().splitlines()[0][:300], rows=None)
    return out


# Run one question from the command line and print every step.
if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description='Ask a question about the released data with an LLM.')
    parser.add_argument('question')
    parser.add_argument('--model', default=DEFAULT_MODEL, help=f'one of: {", ".join(MODELS)}')
    args = parser.parse_args()
    result = ask(args.question, args.model)
    print(f'Model:       {result["model"]} ({result["seconds"]} s)')
    print(f'SQL:         {result["sql"] or "-"}')
    print(f'Explanation: {result["explanation"] or "-"}')
    print(f'Status:      {result["status"]}' + (f' - {result["error"]}' if result['error'] else ''))
    if result['rows'] is not None:
        print(result['rows'].to_string(index=False))
