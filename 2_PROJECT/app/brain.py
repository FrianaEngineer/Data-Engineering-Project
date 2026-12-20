# brain.py: turns a plain question ("which patient has been admitted the most?") into a SQL query with a local
# LLM, then runs that query safely on the released gold tables.
#
# How it fits together (read the sections in order):
#
#   1. SETTINGS        where Ollama is and which models we use
#   2. THE CLIENT      one OpenAI client, pointed at Ollama instead of OpenAI
#   3. THE SCHEMA      the tables and columns we describe to the model (released gold only)
#   4. THE PROMPT      the instructions and the question we send
#   5. CHAT + JSON     one chat-completions call that asks for a JSON reply, and reading that reply
#   6. SAFETY CHECKS   the SQL must be a single SELECT on gold tables, or it never runs
#   7. RUNNING IT      a read-only transaction that is always rolled back, with a time limit
#   8. ask()           the whole trip: question -> model -> JSON -> checks -> rows
#
# Ollama runs the models on this computer. Since version 0.1.24 it also speaks the OpenAI API at
# http://localhost:11434/v1, so the official `openai` Python package works with it: we only change base_url.
# Nothing leaves the computer.
#
# Try it from the project folder:
#   uv run python 2_PROJECT/app/brain.py "how many times has P004 been admitted"
#   uv run python 2_PROJECT/app/brain.py "what is the most common admission type" --model sqlcoder-chat:latest
import json
import os
import re
import sys
import time
from pathlib import Path

from openai import OpenAI

sys.path.insert(0, str(Path(__file__).resolve().parent))
import store


# ================================================================ 1. SETTINGS
# Ollama's OpenAI-compatible address. Change it with the OLLAMA_URL environment variable if Ollama runs elsewhere.
OLLAMA_URL = os.environ.get('OLLAMA_URL', 'http://localhost:11434/v1')

# The two models we compare (the names `ollama list` shows). Each has a few settings, because the two models
# behave differently:
#   json_mode  True: ask Ollama to force the reply to be valid JSON (response_format, section 5).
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
#              for one question here; reasoning_effort 'none' turns the thinking off (15 seconds).
MODELS = {
    'qwen3.5:4b': {'prompt': 'chat', 'json_mode': True, 'stop': None, 'extra': {'reasoning_effort': 'none'}},
    'sqlcoder-chat:latest': {'prompt': 'sqlcoder', 'json_mode': False,
                             'stop': ['[/SQL]', '[SQL]', '[QUESTION]', '<|endoftext|>'], 'extra': {}},
}
# The model the Ask the data page uses. Change it with the ASK_MODEL environment variable.
DEFAULT_MODEL = os.environ.get('ASK_MODEL', 'qwen3.5:4b')

TIMEOUT_SECONDS = 180   # the longest we wait for one model reply
MAX_TOKENS = 600        # the longest reply (about 450 words); stops a model that keeps writing
MAX_ROWS = 200          # the most rows a query may return
QUERY_SECONDS = 5       # the longest a query may run on the database


# ================================================================ 2. THE CLIENT
# The same client you would use for OpenAI. Ollama ignores the API key, but the package needs one, so any text does.
def client():
    return OpenAI(base_url=OLLAMA_URL, api_key='ollama', timeout=TIMEOUT_SECONDS, max_retries=0)


# Is Ollama running, and which models does it have? GET /v1/models, the OpenAI "list models" call.
def available_models():
    try:
        return [m.id for m in client().models.list().data]
    except Exception:
        return []


# ================================================================ 3. THE SCHEMA
# Only the released gold tables (what the pipeline let through after its checks). The model is never told about
# daily rows, held rows or core, and section 6 refuses any other table. Every column is stored as text, so the
# model is told how to treat numbers and dates.
TABLES = {
    'gold_decision_ready_admissions': {
        'about': 'one row per hospital admission',
        'columns': {'admission_id': 'A001, A002, ...', 'patient_id': 'P001, P002, ...',
                    'facility_id': 'F001, F002 or F003', 'admit_date': 'YYYY-MM-DD',
                    'discharge_date': 'YYYY-MM-DD, empty while the patient is still in hospital',
                    'admission_type': 'Elective, Emergency or Urgent',
                    'length_of_stay': 'days in hospital, a number stored as text; empty while still in hospital'},
    },
    'gold_admission_coverage': {
        'about': 'one row per admission, with the patient\'s insurance coverage around it',
        'columns': {'admission_id': 'joins to gold_decision_ready_admissions', 'patient_id': 'P001, ...',
                    'facility_id': 'F001, ...', 'admit_date': 'YYYY-MM-DD', 'discharge_date': 'YYYY-MM-DD',
                    'coverage_at_admit': 'Medicare, Medicaid or Commercial, when admitted',
                    'coverage_at_discharge': 'coverage when discharged',
                    'changed_during_stay': 'yes or no', 'current_coverage': 'the patient\'s coverage now',
                    'patient_changed_coverage': 'yes or no, ever', 'coverage_history': 'text summary'},
    },
    'gold_patients': {
        'about': 'one row per patient, with their current details',
        'columns': {'patient_id': 'P001, ...', 'birth_date': 'YYYY-MM-DD', 'sex': 'M or F',
                    'region': 'Northeast, South, Midwest or West',
                    'coverage_type': 'current coverage: Medicare, Medicaid or Commercial'},
    },
    'gold_facilities': {
        'about': 'one row per facility',
        'columns': {'facility_id': 'F001, F002, F003',
                    'facility_name': 'North / Central / South Public Medical Center'},
    },
    'gold_scd2_coverage_history': {
        'about': 'every coverage period of every patient',
        'columns': {'patient_id': 'P001, ...', 'coverage_type': 'Medicare, Medicaid or Commercial',
                    'effective_from': 'YYYY-MM-DD', 'effective_to': 'YYYY-MM-DD, 9999-12-31 if current',
                    'current_flag': '1 for the current period, else 0'},
    },
}
ALLOWED_TABLES = set(TABLES)


def schema_text():
    lines = []
    for table, info in TABLES.items():
        lines.append(f'TABLE {table} -- {info["about"]}')
        lines += [f'  {col} TEXT -- {note}' for col, note in info['columns'].items()]
    return '\n'.join(lines)


# ================================================================ 4. THE PROMPT
# A chat is a list of messages. The "system" message sets the rules; the "user" message is the question.
# We ask for a JSON object with two keys, so the answer is easy to read in code:
#   {"sql": "SELECT ...", "explanation": "one sentence on what the query counts"}
#
# There are two versions of the rules, so they can be compared (compare_models.py --prompts baseline revised):
#   baseline  the first version, kept unchanged as the yardstick
#   revised   written after reading qwen's mistakes on tests/ask_questions.json: its example date was being copied
#             into queries that asked for no date, it tested empty values with IS NULL, put a cast column next to
#             COUNT or GROUP BY instead of inside AVG, and counted admissions when asked about patients
# The page uses DEFAULT_PROMPT. Change it with the ASK_PROMPT environment variable. sqlcoder has its own prompt
# (below) and isn't affected.
BASELINE_PROMPT = """You turn questions about hospital admissions into one SQL query for {dialect}.

Tables (all columns are TEXT):
{schema}

Rules:
- Write exactly one SELECT statement. Never change data.
- Use only the tables above.
- Cast numbers before maths or sorting. Empty text means no value, so use NULLIF first:
  CAST(NULLIF(length_of_stay, '') AS INTEGER).
- Dates are 'YYYY-MM-DD' text, so compare them as text: admit_date >= '2026-11-01'.
- IDs look like P004, F001, A012. "north", "central" and "south" are facilities F001, F002 and F003.
- For "most" or "most common", return the value and its count, biggest first.

Reply with only a JSON object, no other text:
{{"sql": "<the query>", "explanation": "<one short sentence saying what the query returns>"}}"""

REVISED_PROMPT = """You turn questions about hospital admissions into one SQL query for {dialect}.

Tables (all columns are TEXT):
{schema}

Rules:
- Write exactly one SELECT statement. Never change data.
- Use only the tables above, spelled exactly as written. Use a column only from a table that lists it
  (coverage_at_admit is only in gold_admission_coverage; join on admission_id if you need both).
- Only filter by date, facility, type or patient when the question asks for it.
- Empty text '' means no value. These columns are never NULL: test for a missing value with = '' and a present one
  with <> ''. A patient is still in hospital when discharge_date = ''. A length_of_stay of '0' is a stay of zero
  days; '' means still in hospital.
- Cast numbers before maths: CAST(NULLIF(length_of_stay, '') AS NUMERIC). Use NUMERIC or INTEGER, never DOUBLE.
- An average is ROUND(AVG(CAST(NULLIF(length_of_stay, '') AS NUMERIC)), 1). Every column in SELECT must be in
  GROUP BY or inside COUNT, AVG, MIN or MAX.
- A longest or shortest stay is one admission. For "which admission (or patient) had the longest stay", use no
  GROUP BY: ORDER BY CAST(NULLIF(length_of_stay, '') AS NUMERIC) DESC NULLS LAST LIMIT 1 (ASC for shortest).
- A longest or shortest average stay compares groups. For "which admission type (or facility) has the longest
  average stay", GROUP BY that column and ORDER BY AVG(CAST(NULLIF(length_of_stay, '') AS NUMERIC)) DESC NULLS LAST
  LIMIT 1.
- Dates are 'YYYY-MM-DD' text, which already sorts in date order: compare, sort and take MIN/MAX of them as text,
  never cast or subtract them. First or earliest is MIN; last, latest or most recent is MAX. A month is
  admit_date >= 'YYYY-MM-01' AND admit_date < the first of the next month. The oldest patient has the earliest
  birth_date.
- "How many" asks for one number: SELECT only the COUNT.
- "Patients" means people, not admissions. Count rows of gold_patients when the question is about all patients or
  their details there. In every other table one patient can have many rows, so use COUNT(DISTINCT patient_id): for
  patients admitted, still in hospital, at a facility, or who changed coverage.
- When the question asks who or which, include the ID (patient_id, admission_id).
- IDs look like P004, F001, A012. "north", "central" and "south" are facilities F001, F002 and F003.
- For "most" or "most common", return the value and its count, biggest first. When one question asks about two
  different things, answer each in its own subquery and return them as one row: SELECT (SELECT ...), (SELECT ...).

Reply with only a JSON object, no other text:
{{"sql": "<the query>", "explanation": "<one short sentence saying what the query returns>"}}"""

PROMPTS = {'baseline': BASELINE_PROMPT, 'revised': REVISED_PROMPT}
DEFAULT_PROMPT = os.environ.get('ASK_PROMPT', 'revised')


# sqlcoder's own prompt format (from its model card): the task, the schema, then the start of the answer for it to
# finish. It writes plain SQL and ends with [/SQL], so it gets no JSON instructions. It answers best when the prompt
# has only these sections, so our rules go in as SQL comments above the tables (an extra "Instructions" section made
# it write sentences instead of SQL).
SQLCODER_PROMPT = """### Task
Generate a SQL query to answer [QUESTION]{question}[/QUESTION]

### Database Schema
The query will run on a {dialect} database with the following schema:
-- All columns are TEXT. Cast numbers with CAST(NULLIF(column, '') AS INTEGER). Dates are 'YYYY-MM-DD' text.
{schema}

### Answer
Given the database schema, here is the SQL query that answers [QUESTION]{question}[/QUESTION]
[SQL]
"""


def messages(question, style='chat', prompt=None):
    dialect = 'PostgreSQL' if store.backend_label() == 'Postgres' else 'DuckDB'
    if style == 'sqlcoder':
        return [{'role': 'user', 'content': SQLCODER_PROMPT.format(question=question, dialect=dialect,
                                                                  schema=schema_text())}]
    return [
        {'role': 'system', 'content': PROMPTS[prompt or DEFAULT_PROMPT].format(dialect=dialect, schema=schema_text())},
        {'role': 'user', 'content': question},
    ]


# ================================================================ 5. CHAT + JSON
# One call to POST /v1/chat/completions. The parts that matter:
#   model            which model answers
#   messages         the chat from section 4 (in the model's prompt style)
#   temperature 0    the most likely answer every time, so the same question gives the same SQL
#   max_tokens       a cap on the reply's length
#   stop             text that ends the reply early (section 1)
#   response_format  {"type": "json_object"} makes Ollama only produce valid JSON (when the model supports it)
# The reply text is in response.choices[0].message.content.
def chat(question, model, prompt=None):
    settings = MODELS.get(model, {'prompt': 'chat', 'json_mode': True, 'stop': None, 'extra': {}})
    request = {'model': model, 'messages': messages(question, settings['prompt'], prompt), 'temperature': 0,
               'max_tokens': MAX_TOKENS}
    if settings['stop']:
        request['stop'] = settings['stop']
    if settings['json_mode']:
        request['response_format'] = {'type': 'json_object'}
    response = client().chat.completions.create(**request, extra_body=settings['extra'] or None)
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


# Returns the reason the SQL is refused, or '' when it's fine to run.
def check_sql(sql):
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
    # Every name after FROM or JOIN must be a gold table, a name the query defines itself (WITH name AS (...)), or
    # a column (EXTRACT(YEAR FROM admit_date) also has a FROM in it). A name followed by ( is a function, not a table.
    ctes = {m.lower() for m in re.findall(r'(?:with|,)\s*(\w+)\s+as\s*\(', s, re.I)}
    columns = {c for info in TABLES.values() for c in info['columns']}
    used = {m.lower().strip('"') for m in re.findall(r'\b(?:from|join)\s+([\w."]+)\b(?!\s*\()', s, re.I)}
    other = sorted(used - ALLOWED_TABLES - ctes - columns)
    if other:
        return 'The query uses tables outside the released gold data: ' + ', '.join(other) + '.'
    return ''


# ================================================================ 7. RUNNING IT
# The same pattern as the app's "Query the database" page: open a transaction, make it read-only, run the query,
# and always roll back. A time limit stops a runaway query, and the outer SELECT caps the rows.
def run_sql(sql):
    s = sql.strip().rstrip(';')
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
def ask(question, model=None, prompt=None):
    model, prompt = model or DEFAULT_MODEL, prompt or DEFAULT_PROMPT
    out = {'model': model, 'prompt': prompt, 'question': question, 'seconds': None, 'reply': '', 'sql': '',
           'explanation': '', 'status': 'ok', 'error': '', 'rows': None}
    start = time.time()
    try:
        out['reply'] = chat(question, model, prompt)                  # step 1: ask the model
    except Exception as e:
        out.update(status='no_model', error=f'Couldn\'t reach {model} through Ollama at {OLLAMA_URL}: {e}')
        return out
    out['seconds'] = round(time.time() - start, 1)
    out['sql'], out['explanation'] = read_reply(out['reply'])        # step 2: read its JSON
    if not out['sql']:
        out.update(status='bad_reply', error='The reply had no SQL in it.')
        return out
    problem = check_sql(out['sql'])                                   # step 3: check the SQL
    if problem:
        out.update(status='blocked', error=problem)
        return out
    try:
        out['rows'] = run_sql(out['sql'])                             # step 4: run it, read-only
    except Exception as e:
        out.update(status='sql_error', error=str(e).strip().splitlines()[0][:300])
    return out


# Run one question from the command line and print every step.
if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description='Ask a question about the released gold data with a local LLM.')
    parser.add_argument('question')
    parser.add_argument('--model', default=DEFAULT_MODEL, help=f'one of: {", ".join(MODELS)}')
    parser.add_argument('--prompt', default=DEFAULT_PROMPT, choices=list(PROMPTS), help='rules for chat models')
    args = parser.parse_args()
    result = ask(args.question, args.model, args.prompt)
    print(f'Model:       {result["model"]} ({result["seconds"]} s)')
    print(f'SQL:         {result["sql"] or "-"}')
    print(f'Explanation: {result["explanation"] or "-"}')
    print(f'Status:      {result["status"]}' + (f' - {result["error"]}' if result['error'] else ''))
    if result['rows'] is not None:
        print(result['rows'].to_string(index=False))
