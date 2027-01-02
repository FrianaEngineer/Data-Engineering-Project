# What each person has to do next, for the Home page and the menu counts, worked out from data the app already
# keeps (no new tables): the latest run's issues, flags, change requests, coverage cases and the stored days.
# No Streamlit here, so it can be tested on its own.
#
# A task is a dict: kind ('fix' red, 'wait' amber, 'info' blue), label (the pill text), title, button,
# target (the page the button opens: issues, approvals, requests, flags, cases, daily) and pick (what that
# page should open on: a patient, a request or a case). Tasks come most urgent first.
import pandas as pd

import issues

URGENCY = {'fix': 0, 'wait': 1, 'info': 2}
APPROVER_LABEL = {'receptionist': 'Admin', 'admin': 'Audit Reviewer'}


def _task(kind, label, title, button, target, pick=None):
    return {'kind': kind, 'label': label, 'title': title, 'button': button, 'target': target, 'pick': pick}


# 'P042, P043 +2 more'
def names(ids, most=6):
    ids = list(dict.fromkeys(ids))
    return ', '.join(ids[:most]) + (f' +{len(ids) - most} more' if len(ids) > most else '')


# Each title is one short line: what the issue is and whose it is. The fix itself is on the page the button opens.
# user: {username, role}; can: permission -> bool; status: the latest run's status (or None); found: the run's
# issues (issues.build); flags_df: flags.all_flags(); requests_df: approvals.requests(); decidable: request ids
# this user may approve; duplicates: pairs of patient IDs to check
# (duplicate_patients.pairs, the open ones); missing: [(patient, day)] still admitted but not on that day's list;
# core_held: patients whose rows the core's own checks held; cases_df: coverage_cases.cases(); days: stored batch dates; today: 'YYYY-MM-DD'.
def home_tasks(user, can, status, found, flags_df, requests_df, decidable, cases_df, days, today, duplicates=(),
               missing=(), core_held=()):
    me, out = user['username'], []
    if can('cases.resubmit') and len(cases_df):
        back = cases_df[(cases_df['status'] == 'returned') & (cases_df['submitted_by'] == me)]
        out += [_task('fix', 'Needs fixing', f'Insurance form {c} was sent back', 'Fix the form', 'cases', c)
                for c in back['case_id']]
    if can('forms.attach') and len(cases_df) and 'patient_id' in cases_df:
        out += [_task('fix', 'Needs fixing', f'Insurance form needed: {c.patient_id} {c.old_value} → {c.new_value} ({c.changed_on})',
                      'Add the form', 'form', c.patient_id) for c in cases_df[cases_df['status'] == 'form_needed'].itertuples()]
    dups = []
    if can('daily.edit'):
        seen = set()
        for i in found:
            k = (i['file'], i['patient_id'])
            if i['rule'] == 'duplicate_patient_id' and i['file'] and k not in seen:
                seen.add(k)
                dups.append(i)
        out += [_task('fix', 'Blocking gold' if status == 'RED' else 'Needs fixing',
                      f'Duplicate patient {i["patient_id"]} on {i["date"]}', 'Fix duplicate', 'issues', i['patient_id'])
                for i in dups]
    if can('daily.edit') and user['role'] == 'receptionist' and today not in set(days):
        out.append(_task('wait', 'To do today', f'Enter today\'s roster ({today})', 'Add today\'s roster', 'daily'))
    if can('changes.approve') and len(requests_df):
        waiting = requests_df[requests_df['request_id'].isin(decidable)]
        out += [_task('wait', 'Waiting for you', f'Approve {r.request_id} from {r.requested_name}', 'Review request',
                      'approvals', r.request_id) for r in waiting.itertuples()]
    readmits = []
    if can('readmission.confirm'):
        readmits = [i for i in found if i['rule'] == 're-added' and i['patient_id'] != 'whole day']
        out += [_task('wait', 'Waiting for you', f'Confirm {i["patient_id"]}\'s readmission on {i["date"]}', 'Review',
                      'issues', i['patient_id']) for i in readmits]
    if can('daily.edit') and duplicates:
        high = any(d['level'] == 'high' for d in duplicates)
        out.append(_task('wait' if high else 'info', 'High priority' if high else 'Needs a check', 'Possible duplicate patients: '
                         + names([f'{d["new_id"]} and {d["existing_id"]}' for d in duplicates], 3), 'Check duplicates', 'issues'))
    if can('daily.edit') and missing:
        for day in sorted({d for _, d in missing}):
            who = [p for p, d in missing if d == day]
            out.append(_task('wait', 'Waiting for you', f'Discharge not confirmed: {names(who)} (not on the {day} list)', 'Answer', 'discharge'))
    if can('flags.resolve') and len(flags_df):
        waiting = flags_df[flags_df['status'] == 'needs_review']
        if len(waiting):
            which = ', '.join(f'{r.patient_id} {r.rule}' for r in waiting.head(2).itertuples())
            out.append(_task('info', 'Needs a check', f'{len(waiting)} flag(s) need review ({which}'
                             + (', …' if len(waiting) > 2 else '') + ')', 'Review flag', 'flags'))
    if can('issues.view'):
        handled = {id(i) for i in dups + readmits}
        no_form = {(c.patient_id, str(c.changed_on)[:10]) for c in cases_df[cases_df['status'] == 'form_needed'].itertuples()} \
            if can('forms.attach') and 'patient_id' in cases_df else set()      # said above, with the button for the form
        rest = [i for i in found if id(i) not in handled and i['rule'] != 'duplicate_patient_id'
                and not (i['rule'] == 'coverage_unverified' and (i['patient_id'], i['date']) in no_form)]
        by_rule = {}
        for i in rest:
            by_rule.setdefault((not i.get('held'), i['rule']), []).append(i)
        for (released, rule), mine in sorted(by_rule.items()):
            days_ = {i['date'] for i in mine}
            who = names(i['patient_id'] for i in mine)
            out.append(_task('info' if released else 'fix', 'Needs a check' if released else 'Held',
                             f'{issues.issue_label(rule)}: {who}' + (f' ({days_.pop()})' if len(days_) == 1 else ''),
                             'Review', 'issues', mine[0]['patient_id'] if len({i['patient_id'] for i in mine}) == 1 else None))
        if core_held:
            out.append(_task('info', 'Needs a check', f'Caught by the core database: {names(core_held)}', 'Review', 'issues'))
    if len(requests_df) and user['role'] in APPROVER_LABEL:
        mine = requests_df[(requests_df['requested_by'] == me) & (requests_df['status'] == 'pending')]
        out += [_task('info', 'Waiting on someone else',
                      f'Request {r.request_id} is waiting for an {APPROVER_LABEL[user["role"]]}', 'View request',
                      'requests', r.request_id) for r in mine.itertuples()]
    return sorted(out, key=lambda t: URGENCY[t['kind']])


# One-click fixes for a patient_id that appears more than once in a day. df: the day's rows; pid: the patient;
# new_id: the ID to give a copy that is someone else. Returns [(button label, the day's rows after the fix,
# what was done)]. Copies that are identical are merged; copies that differ get one "keep this one" button
# each, named by the values that differ; and copies that differ get a "different people" button that gives
# every copy but the first a new ID (counting up from new_id). run_date (when a row was entered) isn't compared.
def duplicate_options(df, pid, new_id):
    rows = df[df['patient_id'].fillna('').str.strip() == pid]
    if len(rows) < 2:
        return []
    cols = [c for c in df.columns if c not in ('patient_id', 'run_date')]
    differ = [c for c in cols if rows[c].fillna('').str.strip().nunique() > 1]
    if not differ:
        return [('Merge the copies into one', df.drop(index=rows.index[1:]),
                 f'merged {len(rows)} identical copies of {pid} into one')]
    out = []
    for i, r in rows.iterrows():
        shown = ', '.join(str(r[c]).strip() or '(blank)' for c in differ)
        out.append((f'Keep the {shown} row', df.drop(index=[j for j in rows.index if j != i]),
                    f'kept the {pid} row with {shown}, deleted the other cop{"y" if len(rows) == 2 else "ies"}'))
    fixed, ids = df.copy(), []
    for i in rows.index[1:]:
        ids.append(new_id if not ids else f'P{int(ids[-1][1:]) + 1:03d}')
        fixed.loc[i, 'patient_id'] = ids[-1]
    out.append(('They\'re different people: new ID', fixed, f'{len(ids)} cop{"y" if len(ids) == 1 else "ies"} of {pid} '
                f'now {", ".join(ids)}'))
    return out


# A day's rows with one patient's rows replaced by their edited rows (fewer if some were deleted, more if added):
# they go where the patient's first row was, and every other row keeps its place. mine: True for that patient's
# rows in day.
def put_back(day, mine, edited):
    mine = list(mine)
    rest = day[[not m for m in mine]]
    before = sum(1 for m in mine[:mine.index(True)] if not m) if True in mine else len(rest)
    return pd.concat([rest.iloc[:before], edited, rest.iloc[before:]], ignore_index=True)


# Whole days since a timestamp (a case waiting, a request open).
def days_waiting(since, now=None):
    if since is None or pd.isna(since):
        return 0
    return max(0, ((now or pd.Timestamp.now()) - pd.Timestamp(since)).days)


def waited_text(n):
    return 'today' if n == 0 else f'{n} day{"s" if n != 1 else ""}'
