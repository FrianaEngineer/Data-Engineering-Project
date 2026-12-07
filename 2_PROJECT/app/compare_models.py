# compare_models.py: asks every model in brain.MODELS the same Ask the data questions and writes a report saying how
# many each got right and how long each took.
#
# The questions are in 2_PROJECT/tests/ask_questions.json. Each has one or more reference queries we wrote by hand
# and the expected answer they return (the first row). Several references mean the question can fairly be read more
# than one way ("most common coverage": by patient or by admission), and any of them counts as correct.
#
# How an answer is marked:
#   correct      every value of one expected answer appears in the first row of the model's result (or the first
#                two rows for a two-part question). Extra columns, such as a count next to the winner, are fine.
#                Numbers are compared to 1 decimal place, so 4.67 matches 4.7; text ignores upper/lower case.
#   wrong        the query ran but returned something else
#   sql_error    the database refused the query
#   blocked      brain.py's safety check refused it (not one SELECT on the gold tables), so it never ran
#   bad_reply    the reply had no query in it
#
# Run it from the project folder (50 questions x 2 models takes about 20 minutes):
#   uv run python 2_PROJECT/app/compare_models.py
#   uv run python 2_PROJECT/app/compare_models.py --models qwen3.5:4b      (only one model)
#   uv run python 2_PROJECT/app/compare_models.py --limit 5                (only the first 5 questions)
# The report is written to 2_PROJECT/docs/model_comparison.md and a short version is printed.
from datetime import datetime
from pathlib import Path
from statistics import median
import argparse
import json
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import brain
import store

ROOT = Path(__file__).resolve().parents[1]
QUESTIONS = ROOT / 'tests' / 'ask_questions.json'
REPORT = ROOT / 'docs' / 'model_comparison.md'

MARK = {'correct': '✅ correct', 'wrong': '❌ wrong answer', 'sql_error': '💥 SQL error', 'blocked': '🚫 blocked',
        'bad_reply': '❓ no SQL in reply', 'no_model': '⛔ model not reachable'}


# ---------------------------------------------------------------- the questions
def load():
    return json.loads(QUESTIONS.read_text())['questions']


# A value as compared: numbers to 1 decimal place (5, 5.0 and '5' are the same; 4.67 is 4.7), text without case or
# surrounding spaces.
def norm(v):
    try:
        f = round(float(v), 1)
        return str(int(f)) if f == int(f) else str(f)
    except (TypeError, ValueError):
        return str(v).strip().lower()


# Questions whose reference queries no longer return the expected answer (the released data changed since the file
# was written). Their marks would be unfair, so they are listed in the report.
def stale(questions):
    out = []
    for q in questions:
        now = [[norm(v) for v in brain.run_sql(sql).drop(columns=['n'], errors='ignore').iloc[0]]
               for sql in q['reference_sql']]
        if now != [[norm(v) for v in e] for e in q['expected']]:
            out.append(q['id'])
    return out


# ---------------------------------------------------------------- marking
def mark(result, q):
    if result['status'] != 'ok':
        return result['status']
    found = {norm(v) for row in result['rows'].head(q['look_in_rows']).itertuples(index=False) for v in row}
    return 'correct' if any({norm(v) for v in e} <= found for e in q['expected']) else 'wrong'


def short(df, n=1):
    if df is None or df.empty:
        return '(no rows)'
    rows = [', '.join(str(v) for v in row) for row in df.head(n).itertuples(index=False)]
    return ' / '.join(rows) + (f' (+{len(df) - n} more)' if len(df) > n else '')


# ---------------------------------------------------------------- running
# Every question for one model, then every question for the next, so Ollama loads each model once and the times
# measure answering, not loading. Each model first answers one warm-up question that isn't marked or timed.
def run(models, questions):
    results = {m: {} for m in models}
    for model in models:
        print(f'\nLoading {model} ...', flush=True)
        brain.ask('how many patients are there', model)
        for q in questions:
            print(f'[{q["id"]:>2}/{len(questions)}] {model}: {q["question"]} ...', end=' ', flush=True)
            r = brain.ask(q['question'], model)
            r['mark'] = mark(r, q)
            results[model][q['id']] = r
            print(MARK[r['mark']], f'({r["seconds"]} s)' if r['seconds'] is not None else '', flush=True)
    return results


# ---------------------------------------------------------------- the report
def report(results, models, questions, stale_ids):
    n = len(questions)
    times = {m: [r['seconds'] for r in results[m].values() if r['seconds'] is not None] for m in models}
    def count(m, what):
        return sum(r['mark'] == what for r in results[m].values())
    def secs(t):
        return f'{t:.1f} s'
    score = {m: count(m, 'correct') for m in models}
    best = max(score.values())
    winners = [m for m in models if score[m] == best]
    fastest = min(models, key=lambda m: median(times[m]) if times[m] else float('inf'))
    run_info = store.query('SELECT run_id, status FROM pipeline_runs WHERE released ORDER BY started_at DESC LIMIT 1')

    L = ['# Ask the data: model comparison', '',
         f'{n} questions from `2_PROJECT/tests/ask_questions.json`, run on {datetime.now():%Y-%m-%d %H:%M} against the '
         f'last released run ({run_info["run_id"][0]}, {run_info["status"][0]}) on {store.backend_label()}. '
         'Made by `2_PROJECT/app/compare_models.py`; run it again to refresh this page.', '']
    if stale_ids:
        L += [f'> ⚠️ The data has changed since the expected answers were written: questions {stale_ids} no longer '
              'give their expected answer, so their marks may be unfair.', '']

    L += ['## Result', '',
          (f'**{winners[0]}** got more right: **{best} of {n}**.' if len(winners) == 1 else
           f'**Tie**: {" and ".join(winners)} each got {best} of {n} right.') +
          f' **{fastest}** was faster (median {secs(median(times[fastest]))} per question).', '',
          '| Model | ✅ Correct | ❌ Wrong answer | 💥 SQL error | 🚫 Blocked | ❓ No SQL | Median time | Average time '
          '| Slowest | Total time |',
          '|---|---|---|---|---|---|---|---|---|---|']
    for m in models:
        t = times[m] or [0]
        L.append(f'| {m} | **{score[m]} / {n}** ({score[m] / n:.0%}) | {count(m, "wrong")} | {count(m, "sql_error")} '
                 f'| {count(m, "blocked")} | {count(m, "bad_reply") + count(m, "no_model")} | {secs(median(t))} '
                 f'| {secs(sum(t) / len(t))} | {secs(max(t))} | {sum(t) / 60:.1f} min |')
    L += ['', 'Correct = the right answer is in the first row of the result. Wrong answer = the query ran but returned '
          'something else. SQL error = the database refused the query. Blocked = the safety check refused it (not one '
          'SELECT on the gold tables), so it never ran. No SQL = the reply had no query in it. Times are how long the '
          'model took to write the query (it was already loaded).', '']

    if len(models) == 2:
        a, b = models
        both = sum(results[a][q['id']]['mark'] == 'correct' and results[b][q['id']]['mark'] == 'correct' for q in questions)
        only_a = sum(results[a][q['id']]['mark'] == 'correct' and results[b][q['id']]['mark'] != 'correct' for q in questions)
        only_b = sum(results[a][q['id']]['mark'] != 'correct' and results[b][q['id']]['mark'] == 'correct' for q in questions)
        L += ['## Where they agree', '', '| Both right | Only ' + a + ' right | Only ' + b + ' right | Both wrong |',
              '|---|---|---|---|', f'| {both} | {only_a} | {only_b} | {n - both - only_a - only_b} |', '']

    cats = list(dict.fromkeys(q['category'] for q in questions))
    L += ['## By kind of question', '', '| Kind | Questions | ' + ' | '.join(models) + ' |',
          '|---|---|' + '---|' * len(models)]
    for c in cats:
        qs = [q for q in questions if q['category'] == c]
        L.append(f'| {c} | {len(qs)} | ' + ' | '.join(
            f'{sum(results[m][q["id"]]["mark"] == "correct" for q in qs)} / {len(qs)}' for m in models) + ' |')

    L += ['', '## Question by question', '', '| # | Question | Right answer | ' + ' | '.join(models) + ' |',
          '|---|---|---|' + '---|' * len(models)]
    for q in questions:
        cells = []
        for m in models:
            r = results[m][q['id']]
            got = short(r['rows']) if r['status'] == 'ok' else r['error'][:55]
            cells.append(f'{MARK[r["mark"]].split()[0]} {got} ({r["seconds"]} s)'.replace('|', '/'))
        right = ' or '.join(', '.join(e) for e in q['expected'])
        L.append(f'| {q["id"]} | {q["question"]} | {right} | ' + ' | '.join(cells) + ' |')

    L += ['', '## The SQL each model wrote', '']
    for q in questions:
        L += [f'### {q["id"]}. {q["question"]}', '',
              f'{q["category"]}. Right answer: **{" or ".join(", ".join(e) for e in q["expected"])}**.', '']
        for m in models:
            r = results[m][q['id']]
            L += [f'**{m}**: {MARK[r["mark"]]}' + (f' in {r["seconds"]} s' if r['seconds'] is not None else ''),
                  '', '```sql', r['sql'] or '-- no SQL', '```',
                  f'Result: {short(r["rows"], 3)}' if r['status'] == 'ok' else f'Why: {r["error"]}', '']
    REPORT.write_text('\n'.join(L) + '\n')
    return L


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Compare the models on the Ask the data questions.')
    parser.add_argument('--models', nargs='+', default=list(brain.MODELS))
    parser.add_argument('--limit', type=int, help='only the first N questions')
    args = parser.parse_args()
    missing = [m for m in args.models if m not in brain.available_models()]
    if missing:
        sys.exit(f'Not available in Ollama at {brain.OLLAMA_URL}: {", ".join(missing)}. '
                 'Start Ollama, or make them (see brain.py, section 1).')
    questions = load()[:args.limit]
    stale_ids = stale(questions)
    if stale_ids:
        print(f'Warning: questions {stale_ids} no longer give their expected answer (the data changed).')
    results = run(args.models, questions)
    lines = report(results, args.models, questions, stale_ids)
    print('\n' + '\n'.join(lines[lines.index('## Result'):lines.index('## Question by question')]))
    print(f'Full report: {REPORT}')
