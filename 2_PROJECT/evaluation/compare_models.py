# compare_models.py: asks every model in ask_ai.MODELS the same Ask the data questions and writes a report saying how
# many each got right and how long each took. Models get the rules the page uses (ask_ai.DEFAULT_PROMPT); --prompts runs
# the chat models (qwen) once per version named, so versions can be compared. sqlcoder has one prompt and runs once.
#
# The questions are in 2_PROJECT/evaluation/ask_questions.json. Each has one or more reference queries we wrote by hand
# and the expected answer they return (the first row). Several references mean the question can fairly be read more
# than one way ("most common coverage": by patient or by admission), and any of them counts as correct.
#
# How an answer is marked:
#   correct      every value of one expected answer appears in the first row of the model's result (or the first
#                two rows for a two-part question). Extra columns, such as a count next to the winner, are fine.
#                Numbers are compared to 1 decimal place, so 4.67 matches 4.7; text ignores upper/lower case.
#   wrong        the query ran but returned something else
#   sql_error    the database refused the query
#   blocked      ask_ai.py's safety check refused it (not one SELECT on the allowed tables), so it never ran
#   bad_reply    the reply had no query in it
# A question can also have a trap_answer: what mixing up patient_id and admission_id gives. A wrong answer that matches
# it is counted as a mix-up in the report (evaluation/ask_questions_ids.json, made by evaluation/build_id_questions.py).
#
# Run it from the project folder (50 questions with both models takes 10 to 20 minutes):
#   uv run python 2_PROJECT/evaluation/compare_models.py
#   uv run python 2_PROJECT/evaluation/compare_models.py --models qwen3.5:4b      (only one model)
#   uv run python 2_PROJECT/evaluation/compare_models.py --prompts revised core   (more than one version)
#   uv run python 2_PROJECT/evaluation/compare_models.py --limit 5                (only the first 5 questions)
# The held-out questions (never used to write the prompts) are a separate file with their own report:
#   uv run python 2_PROJECT/evaluation/compare_models.py --models qwen3.5:4b \
#       --questions 2_PROJECT/evaluation/ask_questions_holdout.json --report 2_PROJECT/docs/model_comparison_holdout.md
# The report is written to 2_PROJECT/docs/model_comparison.md (or --report) and a short version is printed.
from datetime import datetime
from pathlib import Path
from statistics import median
import argparse
import json
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / 'app'))
import ask_ai
import store

QUESTIONS = HERE / 'ask_questions.json'
REPORT = ROOT / 'docs' / 'model_comparison.md'
OLD_PROMPTS = HERE / 'old_prompts.json'

MARK = {'correct': '✅ correct', 'wrong': '❌ wrong answer', 'sql_error': '💥 SQL error', 'blocked': '🚫 blocked',
        'bad_reply': '❓ no SQL in reply', 'no_model': '⛔ model not reachable'}


# ---------------------------------------------------------------- the earlier rules
# Adds the versions in old_prompts.json (baseline and revised) to ask_ai.PROMPTS, so --prompts can name them.
def add_old_prompts():
    old = json.loads(OLD_PROMPTS.read_text())
    for name, version in old['versions'].items():
        ask_ai.PROMPTS[name] = {'rules': '\n'.join(version['rules']), 'tables': old['tables'],
                               'notes': old['sqlcoder_notes']}


# ---------------------------------------------------------------- the questions
def load(path=QUESTIONS):
    return json.loads(Path(path).read_text())['questions']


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
        now = [[norm(v) for v in ask_ai.run_sql(sql).drop(columns=['n'], errors='ignore').iloc[0]]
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


# Did a wrong answer come from mixing up the two IDs? True when it is the question's trap_answer.
def mixed_up(result, q):
    trap = q.get('trap_answer')
    if result['mark'] != 'wrong' or trap in (None, '(SQL error)'):
        return False
    rows = result['rows'].head(q['look_in_rows'])
    if trap == '(no rows)':
        return rows.empty
    return norm(trap) in {norm(v) for row in rows.itertuples(index=False) for v in row}


def short(df, n=1):
    if df is None or df.empty:
        return '(no rows)'
    rows = [', '.join(str(v) for v in row) for row in df.head(n).itertuples(index=False)]
    return ' / '.join(rows) + (f' (+{len(df) - n} more)' if len(df) > n else '')


# ---------------------------------------------------------------- running
# What to run: one entry per model and prompt version, as (label, model, prompt). A chat model runs once per prompt
# and its label names the prompt, "qwen3.5:4b (revised prompt)"; sqlcoder uses its own prompt and runs once.
def runs(models, prompts):
    out = []
    for model in models:
        if ask_ai.MODELS.get(model, {}).get('prompt', 'chat') == 'chat':
            out += [(f'{model} ({p} prompt)', model, p) for p in prompts]
        else:
            out.append((model, model, None))
    return out


# Every question for one run, then every question for the next, so Ollama loads each model once and the times
# measure answering, not loading. Each run first answers one warm-up question that isn't marked or timed.
def run(plan, questions):
    results = {label: {} for label, _, _ in plan}
    for label, model, prompt in plan:
        print(f'\nLoading {label} ...', flush=True)
        ask_ai.ask('how many patients are there', model, prompt)
        for q in questions:
            print(f'[{q["id"]:>2}/{len(questions)}] {label}: {q["question"]} ...', end=' ', flush=True)
            r = ask_ai.ask(q['question'], model, prompt)
            r['mark'] = mark(r, q)
            results[label][q['id']] = r
            print(MARK[r['mark']], f'({r["seconds"]} s)' if r['seconds'] is not None else '', flush=True)
    return results


# ---------------------------------------------------------------- the report
def report(results, plan, questions, stale_ids, source=QUESTIONS, path=REPORT, skipped=()):
    models = [label for label, _, _ in plan]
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
         f'{n} questions from `{Path(source).resolve().relative_to(ROOT.parent)}`, '
         f'run on {datetime.now():%Y-%m-%d %H:%M} against the '
         f'last released run ({run_info["run_id"][0]}, {run_info["status"][0]}) on {store.backend_label()}. '
         'Made by `2_PROJECT/evaluation/compare_models.py`; run it again to refresh this page.', '']
    if skipped:
        L += [f'Left out: questions {list(skipped)}, because the instructions (`ask_ai.EXAMPLES`) give their answer.',
              '']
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
          'SELECT on the allowed tables), so it never ran. No SQL = the reply had no query in it. Times are how long the '
          'model took to write the query (it was already loaded).', '']

    if any('trap_answer' in q for q in questions):
        L += ['## Mixed up patient and admission IDs', '',
              'Wrong answers that are exactly what mixing up patient_id and admission_id gives.', '',
              '| Model | Mix-ups | Questions |', '|---|---|---|']
        for m in models:
            ids = [q['id'] for q in questions if mixed_up(results[m][q['id']], q)]
            L.append(f'| {m} | **{len(ids)}** | {", ".join(map(str, ids)) or "none"} |')
        L.append('')

    # Baseline against revised rules for the same model: the score, the time, and which questions changed.
    for model in dict.fromkeys(m for _, m, p in plan if p):
        pair = {p: label for label, m, p in plan if m == model and p in ('baseline', 'revised')}
        if len(pair) < 2:
            continue
        a, b = pair['baseline'], pair['revised']
        right = {label: {i for i, r in results[label].items() if r['mark'] == 'correct'} for label in (a, b)}
        fixed = [q for q in questions if q['id'] in right[b] - right[a]]
        broke = [q for q in questions if q['id'] in right[a] - right[b]]
        still = [q for q in questions if q['id'] not in right[a] | right[b]]
        L += [f'## Prompt change: {model}, baseline against revised', '',
              '| Prompt | ✅ Correct | Median time | Average time | Total time |', '|---|---|---|---|---|']
        for label in (a, b):
            t = times[label] or [0]
            L.append(f'| {label} | **{score[label]} / {n}** ({score[label] / n:.0%}) | {secs(median(t))} '
                     f'| {secs(sum(t) / len(t))} | {sum(t) / 60:.1f} min |')
        L += ['', f'**Newly correct** with the revised prompt: {len(fixed)}. **Regressions** (right before, wrong '
              f'now): {len(broke)}. Wrong with both: {len(still)}.', '']
        for title, qs in (('Newly correct', fixed), ('Regressions', broke), ('Wrong with both', still)):
            if qs:
                L += [f'**{title}**', '', '| # | Question | Baseline | Revised |', '|---|---|---|---|']
                L += [f'| {q["id"]} | {q["question"]} | {MARK[results[a][q["id"]]["mark"]]} '
                      f'| {MARK[results[b][q["id"]]["mark"]]} |' for q in qs]
                L.append('')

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
    Path(path).write_text('\n'.join(L) + '\n')
    return L


if __name__ == '__main__':
    add_old_prompts()
    parser = argparse.ArgumentParser(description='Compare the models on the Ask the data questions.')
    parser.add_argument('--models', nargs='+', default=[m for m in ask_ai.MODELS if not ask_ai.on_groq(m)],
                        help='default: the local ones. Groq limits questions per minute and per day, so name its models')
    parser.add_argument('--prompts', nargs='+', default=[ask_ai.DEFAULT_PROMPT], choices=list(ask_ai.PROMPTS),
                        help='prompt versions for chat models')
    parser.add_argument('--questions', default=str(QUESTIONS), help='the questions file')
    parser.add_argument('--report', default=str(REPORT), help='where to write the report')
    parser.add_argument('--limit', type=int, help='only the first N questions')
    args = parser.parse_args()
    ready = ask_ai.available_models(args.models)
    missing = [m for m in args.models if m not in ready]
    if missing:
        sys.exit(f'Not available: {", ".join(missing)}. Start Ollama, or make them (see ask_ai.py, section 1); a Groq model '
                 'needs GROQ_API_KEY.')
    questions = load(args.questions)[:args.limit]
    # A question given with its answer in the core rules (ask_ai.EXAMPLES) doesn't test anything.
    given = {text for text, _ in ask_ai.EXAMPLES} if 'core' in args.prompts else set()
    skipped = [q['id'] for q in questions if q['question'] in given]
    questions = [q for q in questions if q['question'] not in given]
    print(f'Left out, as the instructions give their answer: questions {skipped or "none"}.')
    stale_ids = stale(questions)
    if stale_ids:
        print(f'Warning: questions {stale_ids} no longer give their expected answer (the data changed).')
    plan = runs(args.models, args.prompts)
    results = run(plan, questions)
    lines = report(results, plan, questions, stale_ids, args.questions, args.report, skipped)
    print('\n' + '\n'.join(lines[lines.index('## Result'):lines.index('## Question by question')]))
    print(f'Full report: {args.report}')
