# Streamlit front end for the 2_PROJECT pipeline.
# Run from the repo root:  uv run streamlit run 2_PROJECT/app/streamlit_app.py
# Before sign-in, anyone sees the welcome page (welcome.py). Then each role gets its own menu (MENUS at the bottom):
#   Home               your tasks, most urgent first, with the fix for the most urgent one (Admin, Receptionist)
#   Summary            hero cards from the latest run (or the last released gold in the database)
#   Ask the data       plain questions (admissions, most common type / coverage) answered from core
#   Daily patients     the day files stored in the database; add a day, ingest history, view / edit a day and what changed
#   Insurance changes  1 Submit a form · 2 Review (verify, or fix what was sent back) · 3 Track status
#   Approvals          change requests for roster rows entered before today; My requests for the Receptionist
#   Rows to review     release status and every patient issue of the latest run, with fixes on the page
#   Technical tools    gates & pipeline run, run logs, flags, audit trail, change report, ingest log, queries
from datetime import date as date_type, timedelta
from pathlib import Path
import csv, io, re, sys, time
from html import escape

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent))
import store, gates, pipeline, issues, events, snapshot, flags, changes, coverage_forms, fill_coverage_pdf, auth, approvals
import entry_checks, coverage_cases, tasks, ui, core_sync, ask_rules, ask_ai, welcome, checks, search
import runner       # keeps the running pipeline and, with sessions.py, who is signed in: never reloaded below
import dates, period
# A running app keeps modules imported before an edit to them (an old store.py without a new table, or an
# old build() signature, then fails here), so reload every app module on each run, each after the modules
# it uses. store.py creates any new table on its next connection.
import importlib
for module in (period, store, issues, snapshot, events, changes, coverage_forms, fill_coverage_pdf, flags, gates, pipeline, auth,
               core_sync, approvals, entry_checks, coverage_cases, tasks, ui, ask_rules, ask_ai, welcome, checks, search):
    importlib.reload(module)
from store import ROOT, DAY_COLUMNS, ENTERED_COLUMNS, MISSING, as_text
from cities import ALL_CITIES
import duplicate_patients

st.set_page_config(page_title='Patient Pipeline', page_icon='🏥', layout='wide')
ui.inject()

ALLOWED = {
    'sex': ['M', 'F'],
    'region': ['Northeast', 'South', 'Midwest', 'West'],
    'coverage_type': ['Medicare', 'Medicaid', 'Commercial'],
    'admission_type': ['Elective', 'Emergency', 'Urgent'],
}
# Reference palette (dataviz skill): categorical slots 1-3, status colors.
SERIES = ['#2a78d6', '#eb6834', '#1baf7a']
STATUS_COLOR = {'GREEN': '#0ca30c', 'YELLOW': '#fab219', 'RED': '#d03b3b', 'FAILED': '#d03b3b'}
STATUS_ICON = {'GREEN': '✅', 'YELLOW': '⚠️', 'RED': '⛔', 'FAILED': '⛔'}



def flash(msg, kind='success'):
    st.session_state.setdefault('flash', []).append((kind, msg))


# Every change to the daily inputs (a day added, edited, archived or restored, a duplicate fixed) is checked by the pipeline
# straight away. The run starts here, in the background, before the page is drawn again: whatever is clicked next, the
# saved rows are checked (watch_run shows how far it is).
def changed(msg, kind='success', run=True):
    flash(msg, kind)
    if run and any(auth.can(p) for p in ('daily.edit', 'day.archive', 'changes.approve')):
        start_checks('Checking your change')
    st.rerun()


# ---------------------------------------------------------------- rows typed but not saved
# Streamlit forgets what was typed in a table as soon as a page run ends without drawing it: opening another page, the
# insurance form step, a reload. So every table keeps its rows here (auth.drafts, on the server) until they are saved or
# the person takes them out.
def typed():
    return auth.drafts().setdefault('rows', {})


# A roster change was saved or sent for approval: its rows aren't waiting any more.
def saved_rows(items):
    kept, state = typed(), st.session_state
    state['edit_ver'] = state.get('edit_ver', 0) + 1
    state.pop('add_dates', None)
    for kind, _, p in items:
        if kind == 'write_day':
            kept.pop(f'edit:{p["name"]}', None)
        if kind == 'save_day':
            for k in [k for k in kept if f'_{p["date"]}_' in k]:
                del kept[k]
            for k in [k for k in state if isinstance(k, str) and f'_{p["date"]}_' in k and k.endswith(('_base', '_back'))]:
                del state[k]


# The CSV text of a day: its rows, then the malformed ones as they were (never dropped).
def day_csv(df, malformed=()):
    out = io.StringIO()
    csv.writer(out, lineterminator='\n').writerows(f + [''] * (len(f) == len(df.columns)) for f in malformed)
    return df.to_csv(index=False) + out.getvalue()


# The choices around those tables (which dates, which day, which issue): kept while their page isn't drawn.
def keep_choices():
    s = st.session_state
    for k in list(s):
        if isinstance(k, str) and (k in ('add_dates', 'add_way', 'view_day', 'issue_fix', 'issue_patient') or k.endswith('_start')
                                   or k.startswith('issue_edit_')):
            s[k] = s[k]


# Every roster change goes through maker/checker (approvals.py): it is saved now when it only touches rows
# entered today, and otherwise sent for approval by a second person (nothing is saved until then).
def roster_change(kind, summary, saved_msg, **payload):
    coverage_gate_needed([(kind, summary, payload)], saved_msg=saved_msg)
    try:
        how, out = approvals.change(kind, payload, summary, auth.user())
    except ValueError as e:
        st.error(str(e))
        return
    saved_rows([(kind, summary, payload)])
    if how == 'saved':
        changed(saved_msg.format(out=out))
    flash(f'{summary}: this changes rows entered before today, so it was sent for approval by an '
          f'{approvals.approver_label(auth.user()["role"])} (request {out}). Nothing is saved until it is approved; '
          'follow it on **Approvals**.', 'info')
    st.rerun()


# Several roster changes at once (several days): each is saved or sent for approval on its own.
def roster_changes(items, what):
    coverage_gate_needed(items, what=what)
    saved, sent, failed = [], [], []
    for kind, summary, payload in items:
        try:
            how, out = approvals.change(kind, payload, summary, auth.user())
        except ValueError as e:
            failed.append(f'{summary}: {e}')
            continue
        saved_rows([(kind, summary, payload)])
        (saved if how == 'saved' else sent).append(f'{summary} ({out})')
    msg = (f'{what}: saved {len(saved)}' + (': ' + ', '.join(saved) if saved else '')
           + (f'. Sent for approval by an {approvals.approver_label(auth.user()["role"])}: ' + ', '.join(sent) if sent else '')
           + (f'. Not saved: ' + '; '.join(failed) if failed else '') + '.')
    if saved:
        changed(msg, 'success' if not failed else 'warning')
    flash(msg, 'info' if not failed else 'warning')
    st.rerun()


# A roster save that changes a patient's coverage stops here first: the page asks for the Health Insurance Change Form of
# each change (coverage_gate). Forms that aren't ready can come later: everything is saved, and only the rows whose form is
# missing are held. Nothing typed is ever thrown away. Returns normally when no coverage changes.
def coverage_gate_needed(items, saved_msg=None, what=None):
    found = coverage_cases.detect([(k, p) for k, _, p in items])
    if found:
        auth.drafts()['coverage_gate'] = {'items': items, 'saved_msg': saved_msg, 'what': what, 'changes': found, 'forms': {}}
        st.rerun()


def coverage_gate():
    g = auth.drafts().get('coverage_gate')
    if not g:
        return
    st.warning(f'**Coverage changed for {len(g["changes"])} patient row(s).** Each change needs a Health Insurance Change Form for the '
               'Insurance Verifier, and its row is held until they verify it. Add the forms now, or save now and add them later. '
               '**Every other row goes through either way.** Nothing has been saved yet' + ('.' if any('upload' in str(p.get('source')) for _, _, p in g['items'])
                                                             else ', and your rows are kept.'))
    for j, (i, c) in enumerate(g['changes']):
        with st.container(border=True):
            n = coverage_cases.change_count(c['patient_id'])
            st.markdown(f'**{j + 1}. {c["patient_id"]}: {c["old_value"]} → {c["new_value"]}** from {c["changed_on"]} '
                        f'({g["items"][i][1]})')
            if n >= 1:
                st.warning(f'⚠️ {c["patient_id"]}\'s coverage has already changed {n} time(s); this makes {n + 1}. '
                           'The Insurance Verifier will be told.')
            have = g['forms'].get(j)
            if have:
                st.success(f'Form ready: {have[0]}')
                if st.button('Replace this form', key=f'gate_redo_{j}'):
                    g['forms'].pop(j)
                    st.rerun()
                continue
            how = st.radio('Form', ['Fill out the form here', 'Upload a completed PDF'], horizontal=True, key=f'gate_how_{j}')
            if how.startswith('Fill'):
                got = form_inputs(c, f'gate_{j}', 'Use this form', row=c)
                if got:
                    g['forms'][j] = got
                    st.rerun()
            else:
                up = st.file_uploader('Completed form (PDF)', type=['pdf'], key=f'gate_file_{j}')
                if st.button('Use this PDF', key=f'gate_use_{j}', disabled=up is None) and upload_ok(c, up.getvalue(), row=c):
                    g['forms'][j] = (up.name, up.getvalue(), 'Uploaded with the coverage change', 'uploaded')
                    st.rerun()
    missing = [c['patient_id'] for j, (_, c) in enumerate(g['changes']) if j not in g['forms']]
    with st.container(horizontal=True):
        if st.button('Save the change and send it to the Insurance Verifier', type='primary', disabled=bool(missing), key='gate_save'):
            finish_coverage_gate(g)
        if missing and st.button(f'Save now, add the form later (holds only {tasks.names(missing)})', key='gate_later'):
            finish_coverage_gate(g)
        files = any('upload' in str(p.get('source')) for _, _, p in g['items'])
        if st.button('Back to the upload' if files else 'Back to my rows', key='gate_back',
                     help='Saves nothing yet. ' + ('Choose the files again there.' if files else 'What you typed is still there.')):
            auth.drafts().pop('coverage_gate')
            p = g['items'][0][2]
            jump_to('daily_tab', DAILY_TABS[2] if str(p.get('source')).startswith('historical') else
                    DAILY_TABS[1] if g['items'][0][0] == 'save_day' else DAILY_TABS[3])
            st.rerun()
    if missing:
        st.caption(f'{len(g["forms"])} of {len(g["changes"])} form(s) ready.')
    st.stop()


# Save the roster change(s) (maker/checker still applies), and open a case for each coverage change: with its form it goes
# to the Insurance Verifier, without one it waits for the form. Either way the changed row is held.
def finish_coverage_gate(g):
    auth.require('daily.edit')
    me = auth.user()
    results, saved, sent, failed = {}, [], [], []
    for i, (kind, summary, payload) in enumerate(g['items']):
        try:
            results[i] = approvals.change(kind, payload, summary, me)
        except ValueError as e:
            failed.append(f'{summary}: {e}')
            continue
        saved_rows([g['items'][i]])
        how, out = results[i]
        (saved if how == 'saved' else sent).append(f'{summary} ({out})')
    case_ids, later = [], []
    for j, (i, c) in enumerate(g['changes']):
        if i not in results:
            continue
        form = None
        if j in g['forms']:
            name, data, note, source = g['forms'][j]
            try:
                form = coverage_forms.check(c, name, data, note, source)
            except ValueError:
                form = None
        how, out = results[i]
        case_id = coverage_cases.submit(c, form, me, out if how == 'requested' else None, later=j not in g['forms'])
        (case_ids if j in g['forms'] else later).append(case_id if j in g['forms'] else c['patient_id'])
    auth.drafts().pop('coverage_gate', None)
    if g['saved_msg'] and len(saved) == 1 and not sent and not failed:
        msg = g['saved_msg'].format(out=results[0][1])
    else:
        msg = (f'{g["what"] or "Change"}: saved {len(saved)}' + (': ' + ', '.join(saved) if saved else '')
               + (f'. Sent for approval by an {approvals.approver_label(me["role"])}: ' + ', '.join(sent) if sent else '')
               + (f'. Not saved, and still on the page: ' + '; '.join(failed) if failed else '') + '.')
    msg += (f' Coverage change(s) sent to the Insurance Verifier: {", ".join(case_ids)}.' if case_ids else '')
    msg += (f' Held until its insurance form is added: {tasks.names(later)}. Add it under Insurance changes.' if later else '')
    if saved:
        changed(msg, 'success' if not failed else 'warning')
    flash(msg, 'info' if not failed else 'warning')
    st.rerun()


def show_flash():
    for kind, msg in st.session_state.pop('flash', []):
        getattr(st, kind)(msg)


def facility_ids():
    df = pipeline.read_csv('data/bronze/facilities.csv')
    return sorted(df['facility_id'].unique().tolist()) if 'facility_id' in df else []


# Dropdowns for the coded columns, keeping any value already in the file so nothing is hidden.
def column_config(df):
    cfg = {}
    for c, opts in dict(ALLOWED, city=ALL_CITIES, facility_id=facility_ids()).items():
        if c in df.columns:
            extra = sorted({v for v in df[c].dropna() if v and v not in opts})
            cfg[c] = st.column_config.SelectboxColumn(c, options=opts + extra)
    for c in ui.DATE_COLUMNS:
        if c in df.columns:
            cfg[c] = st.column_config.TextColumn(c, help='Month/day/year, e.g. 03/22/1949. 03/22/49 and 1949-03-22 work too.', validate=ui.MDY_PATTERN)
    return cfg


def clean(df, drop=()):
    return ui.from_entry(df.drop(columns=list(drop), errors='ignore').fillna('').astype(str))


# Editable table of one day file. Change a value in its cell: the row is changed in place, never copied. Tick
# delete to remove a row. mark(row) -> text puts a read-only flag column in front, so the rows that need fixing
# stand out. run_date is read-only: saving keeps it for rows already there and gives a new row today's date, so
# a row added late to an earlier day shows when it was entered. Before saving, the edits are listed one per
# changed value (old → new), each deleted or added row once. Saving replaces the day in the database; the old
# version goes to its history. only: a patient ID; the table then shows only that patient's rows, and saving puts
# them back where they were in the day, every other row unchanged.
def day_editor(name, key, add_columns=(), mark=None, source='edited in app', only=None):
    # What the table starts from: the stored day, or this day's unsaved edits when the page was left and is open again.
    stored, kept = store.day_text(name), typed().get(f'edit:{name}')
    key = f'{key}_{st.session_state.get("edit_ver", 0)}'
    live = key in st.session_state
    start = (kept['base'] if live else kept['raw']) if kept else stored
    if kept:
        kept['back'] = kept.get('back') or not live
        kept['base'] = start        # now, not after the table: a page run can be cut off in between
    full, malformed = store.parse_csv(start)
    columns = list(full.columns)
    if kept and kept['back']:
        c = st.columns([4, 1.2], vertical_alignment='center')
        c[0].info('Your unsaved changes to this day are shown.' if kept['of'] == stored else
                  'Your unsaved changes to this day are shown. Someone saved this day after you started, so check the list of '
                  'changes below before you save.')
        if c[1].button('Undo my changes', key=f'{key}_undo'):
            typed().pop(f'edit:{name}')
            st.session_state['edit_ver'] = st.session_state.get('edit_ver', 0) + 1
            st.rerun()
    for c in add_columns:
        if c not in full.columns:
            full[c] = ''
    if 'city' not in full.columns and 'region' in full.columns:      # a day from before city was recorded
        full.insert(full.columns.get_loc('region') + 1, 'city', '')
    mine = full['patient_id'].fillna('').str.strip() == only if only and 'patient_id' in full.columns else None
    df = (full[mine] if mine is not None else full).reset_index(drop=True)
    # Rows with the wrong number of values are shown too, so they can be completed here: missing values blank, extra
    # ones left off. One that isn't touched is written back exactly as it was (and stays held).
    at, width = columns.index('patient_id') if 'patient_id' in columns else 0, len(columns)
    shown = [f for f in malformed if mine is None or f[at:at + 1] == [only]]
    others = [f for f in malformed if f not in shown]
    broken = {len(df) + n: f for n, f in enumerate(shown)}
    for n, f in broken.items():
        df.loc[n] = pd.Series(dict(zip(columns, f))).reindex(df.columns).fillna('')
    df = df.reset_index(drop=True)
    flag, drop = '⚠ needs fixing', 'delete'
    if mark:
        df.insert(0, flag, [mark(r) for _, r in df.iterrows()])
    df.insert(0, drop, False)
    if malformed:
        st.warning(f'{len(malformed)} row(s) in {name} have the wrong number of values: '
                   + ' | '.join(','.join(f) for f in malformed)
                   + ('. Complete them in the table below: one you leave alone is kept as it is, and stays held.' if broken
                      else '. They are kept, and stay held.'))
    df = ui.to_entry(df)
    cfg = column_config(df)
    cfg[drop] = st.column_config.CheckboxColumn('delete', default=False, width='small',
                                                help='Tick to remove this row when you save.')
    if 'run_date' in df.columns:
        cfg['run_date'] = st.column_config.TextColumn('run_date', disabled=True,
                                                     help='When the row was entered. A new row gets today\'s date on save.')
    if mark:
        cfg[flag] = st.column_config.TextColumn(flag, disabled=True)
    st.caption((f'Only {only}\'s rows are shown; the rest of {name} stays as it is. ' if mine is not None else '')
               + 'Click a cell to change its value. Tick **delete** to remove a row. Add a row at the bottom of the table.')
    edited = st.data_editor(df, key=key, num_rows='dynamic', width='stretch', hide_index=True,
                            column_config=ui.fit_editor(df, cfg))
    day = store.query('SELECT batch_date FROM day_files WHERE file_name = ?', [name])['batch_date']
    records = entry_checks.patient_records(day.iloc[0]) if len(day) and day.iloc[0] != MISSING else {}
    as_shown = any(len(f) > width and any(f[width:]) for f in broken.values()) and st.checkbox(
        'The rows with too many values are right as shown in the table', key=f'{key}_asis')
    same = [n for n in broken if n in edited.index and not edited.loc[n, drop] and not as_shown
            and list(clean(edited.loc[[n]], [flag, drop]).iloc[0]) == list(clean(df.loc[[n]], [flag, drop]).iloc[0])]
    malformed = others + [broken[n] for n in same]
    edited = edited.drop(index=same)
    edited = clean(entry_checks.record_years(edited[~edited[drop].fillna(False).astype(bool)], records), [flag, drop])
    if mine is not None:
        edited = tasks.put_back(clean(full), mine.to_numpy(), edited)
    raw = day_csv(edited, malformed)
    wrong = ui.bad_dates(edited)
    if wrong:
        st.warning('Not real dates, so only these rows are held for review if you save: ' + '; '.join(wrong))
    mixups = entry_checks.identity_conflicts(edited, records)
    if mixups:
        st.warning('**Possible patient ID mix-up.** Give each of these rows a new patient ID (a different patient) or the '
                   'record\'s birth date and sex. Saved as they are, only these rows are held for review:\n\n'
                   + '\n'.join(f'- {entry_checks.conflict_text(c)}' for c in mixups))
    diff = approvals.field_diff(approvals.edit_preview(name, raw))
    if diff:
        typed()[f'edit:{name}'] = {'raw': raw, 'base': start, 'of': kept['of'] if kept else stored,
                                       'back': bool(kept and kept['back'])}
        st.markdown(f'**Changes to save** ({len(diff)})')
        ui.diff_table(diff, after='After saving')
    else:
        typed().pop(f'edit:{name}', None)
    date = store.query('SELECT batch_date FROM day_files WHERE file_name = ?', [name])['batch_date']
    waiting = approvals.pending_for(date.iloc[0]) if len(date) else []
    if waiting:
        st.info(f'A change to this day is waiting for approval ({waiting[0]["request_id"]}, requested by '
                f'{waiting[0]["requested_name"]}), so it can\'t be saved until that is decided. See **Approvals**.')
    elif approvals.locked_rows(name):
        st.caption(f'{approvals.locked_rows(name)} row(s) here were entered before today ({approvals.today()}) and are '
                   'locked: changing or removing one sends the change for approval (Receptionist → Admin, Admin → '
                   'Audit Reviewer). Rows entered today, and new rows, are saved straight away.')
    if st.button(f'Save {name}', key=f'{key}_save', type='primary', disabled=bool(waiting)):
        auth.require('daily.edit')
        roster_change('write_day', f'Edit {name}', f'Saved {name}. The previous version is kept in its history.',
                      name=name, raw=raw, source=source)


# A patient_id that appears more than once in a day: tick copies, then merge, delete or re-ID them. What fits
# depends on how the copies differ (run_date, when a row was entered, isn't compared): identical copies are
# merged into one; copies that differ in one column hold a mistyped value, so the wrong copy is deleted;
# copies that share only the ID are different people, so one gets a new patient ID. Anything in between
# offers both. At least one copy always stays. Saving replaces the day; the old version goes to its history.
# For duplicate copies that disagree on coverage: the coverage already recorded for the patient before this day,
# and which copy can be kept without a coverage change (a Health Insurance Change Form). Keeping the copy that
# matches the record changes nothing; a new patient has no record, so either copy can go without a form.
# Returns markdown, or None when the copies agree on coverage.
def duplicate_coverage_note(name, pid, rows):
    if 'coverage_type' not in rows.columns:
        return None
    covs = [c for c in dict.fromkeys(rows['coverage_type'].fillna('').str.strip()) if c]
    if len(covs) < 2:
        return None
    date = next((d for d, names in store.files_by_date().items() if name in names), None)
    rec = coverage_cases.recorded_coverage(pid, date) if date else None
    if rec is None:
        return (f'**{pid} is a new patient:** no coverage is recorded for them before {date}, so keeping either copy '
                '(' + ' or '.join(covs) + ') is not a coverage change and needs no insurance change form.')
    cov, seen = rec
    others = [c for c in covs if c != cov]
    text = f'**Coverage already recorded for {pid}: {cov}** (their row on {seen}). '
    if cov in covs:
        return text + (f'Keeping the {cov} copy changes nothing. Keeping the ' + ' or '.join(others) + ' copy is a '
                       'coverage change: it needs an insurance change form and is held until the Insurance Verifier '
                       'verifies it.')
    return text + ('Neither copy matches it, so keeping either one is a coverage change that needs an insurance '
                   'change form.')


def duplicate_fixer(name, pid, key):
    df, malformed = store.read_day(name)
    rows = df[df['patient_id'].fillna('').str.strip() == pid]
    if len(rows) < 2:
        return
    cols = [c for c in df.columns if c not in ('patient_id', 'run_date')]
    differ = [c for c in cols if rows[c].fillna('').str.strip().nunique() > 1]
    if not differ:
        actions, how = ['merge'], 'The copies are identical. Tick them and merge to keep one.'
    elif len(differ) == 1:
        actions, how = ['delete'], f'The copies differ only in **{differ[0]}**. Tick the wrong copy and delete it.'
    elif set(cols) - {'extract_date'} <= set(differ):
        actions, how = ['new_id'], ('Only the patient ID is the same, so these look like two different people. '
                                    'Tick the copy that is someone else and give it a new patient ID.')
    else:
        actions, how = ['delete', 'new_id'], (f'The copies differ in {", ".join(differ)}. Delete the wrong copy, or if '
                                              'it is a different person, give it a new patient ID.')
    st.markdown(f'**Resolve duplicate** · {how}')
    note = duplicate_coverage_note(name, pid, rows)
    if note:
        st.info(note)
    if malformed:
        st.caption(f'{len(malformed)} malformed row(s) in {name} are kept as they are.')
    pick_df = rows.assign(select=False)[['select'] + list(df.columns)]
    picked = st.data_editor(pick_df, key=f'{key}_pick', hide_index=True, width='stretch', disabled=list(df.columns),
                            column_config=ui.fit_editor(pick_df, {'select': st.column_config.CheckboxColumn(
                                'select', default=False)}))
    chosen = list(picked.index[picked['select']])
    keeps_one = 0 < len(chosen) < len(rows)

    def save(out, what):
        auth.require('daily.edit')
        roster_change('write_day', f'Fix duplicate {pid} in {name} ({what})', f'Saved {name}: {what}.',
                      name=name, raw=day_csv(clean(out), malformed), source=f'duplicate {pid} fixed in app ({what})')

    c = st.columns(len(actions))
    for col, action in zip(c, actions):
        if action == 'merge' and col.button(f'Merge selected (keep one)', key=f'{key}_merge',
                                            disabled=len(chosen) < 2, type='primary'):
            save(df.drop(index=chosen[1:]), f'merged {len(chosen)} identical copies of {pid} into one')
        if action == 'delete' and col.button(f'Delete selected', key=f'{key}_delete', disabled=not keeps_one,
                                             type='primary'):
            save(df.drop(index=chosen), f'deleted {len(chosen)} cop{"y" if len(chosen) == 1 else "ies"} of {pid}')
        if action == 'new_id' and col.button(f'Give selected a new patient ID', key=f'{key}_newid',
                                             disabled=not keeps_one, type='primary'):
            out, new = df.copy(), []
            for i in chosen:
                new.append(store.next_patient_id() if not new else f'P{int(new[-1][1:]) + 1:03d}')
                out.loc[i, 'patient_id'] = new[-1]
            save(out, f'{len(new)} cop{"y" if len(new) == 1 else "ies"} of {pid} now {", ".join(new)}')
    if chosen and not keeps_one and actions != ['merge']:
        st.caption('Leave at least one copy unticked: it stays as the row for ' + pid + '.')


def plan_note(plan, key):
    st.caption(f'Will be saved in the database as **{plan["file_name"]}**.')
    if plan['error']:
        st.error(plan['error'])
        return None
    replace = renumber = False
    if plan['existing']:
        replace = st.checkbox(f'{plan["existing"]} already holds this date. Replace it', key=f'{key}_replace')
    if plan['shift']:
        renumber = st.checkbox(f'This date is before day 1. Rename every day file by +{plan["shift"]} '
                               f'(day1 → day{1 + plan["shift"]} …) so this date becomes day1', key=f'{key}_renumber')
    ok = (not plan['existing'] or replace) and (not plan['shift'] or renumber)
    return {'replace': replace, 'renumber': renumber} if ok else None


def save_text(text, date, source, opts):
    auth.require('daily.edit')
    roster_change('save_day', f'Save {date}', 'Saved ' + str(date) + ' as {out}.', raw=text,
                  date=pd.Timestamp(date).date().isoformat(), source=source, **opts)


# One day's rows entered on the page, prefilled from the day before when there is one: a stored day,
# or (when several days are entered together) the table entered just above. extract_date is set to the
# date for every row. Typing a known patient ID fills the row with that patient's details from their last
# visit (entry_checks.patient_records), which can then be edited. A row left empty is ignored. A row whose birth
# date or sex doesn't match its patient ID's record can be put right here (identity_gate). A row left wrong never stops
# Save: the pipeline holds that row, and the rest of the day goes through. Returns the rows as they will be saved.
def day_table(date, key, prev=None, prev_label='', default_prefill=True):
    choices = ([f'Copy patients from the day before ({prev_label})'] if prev is not None else []) + ['Start empty']
    if st.session_state.get(f'{key}_start') not in choices:
        st.session_state[f'{key}_start'] = choices[0 if default_prefill else -1]
    pick = st.radio('Start from', choices, key=f'{key}_start', horizontal=True)
    skey = f'{key}_{date}_{pick[:4]}'
    if f'{skey}_base' not in st.session_state:
        if prev is not None and pick.startswith('Copy'):
            base = prev.reindex(columns=ENTERED_COLUMNS).fillna('')
        else:
            base = pd.DataFrame(columns=ENTERED_COLUMNS)
        base['extract_date'] = pd.Timestamp(date).date().isoformat()
        st.session_state[f'{skey}_base'] = ui.to_entry(base).reset_index(drop=True)
    if prev is not None and pick.startswith('Copy'):
        st.caption('Prefilled from the day before — edit it to match the real census for this day '
                   '(remove discharged patients, add admissions).')
    st.caption('Type a returning patient\'s ID and the rest of the row fills in from their last visit; change anything '
               'that is different today. A row left empty is ignored.')
    records = entry_checks.patient_records(date)
    ekey = f'{skey}_v{st.session_state.get(f"{skey}_ver", 0)}'
    if ekey not in st.session_state and skey in typed():       # the page was left with rows typed here: bring them back
        st.session_state[f'{skey}_back'] = not st.session_state[f'{skey}_base'].equals(typed()[skey])
        st.session_state[f'{skey}_base'] = typed()[skey]
    if st.session_state.get(f'{skey}_back'):
        c = st.columns([4, 1.2], vertical_alignment='center')
        c[0].info('The rows you typed for this day are still here. They are not saved yet.')
        if c[1].button('Start over', key=f'{skey}_over', help='Takes out everything typed for this day.'):
            typed().pop(skey, None)
            for k in ('_base', '_back'):
                st.session_state.pop(skey + k, None)
            st.session_state[f'{skey}_ver'] = st.session_state.get(f'{skey}_ver', 0) + 1
            st.rerun()
    base = st.session_state[f'{skey}_base']
    edited = st.data_editor(base, key=ekey, num_rows='dynamic', width='stretch', hide_index=True,
                            column_config=ui.fit_editor(base, column_config(base)),
                            on_change=_prefill_rows, args=(skey, ekey, records))
    state = st.session_state.get(ekey) or {}
    if skey in typed() or st.session_state.get(f'{skey}_ver') or any(state.get(k) for k in ('edited_rows', 'added_rows', 'deleted_rows')):
        typed()[skey] = edited.fillna('').reset_index(drop=True)
    df = clean(entry_checks.record_years(edited, records))
    df['extract_date'] = pd.Timestamp(date).date().isoformat()
    filled = df.drop(columns=['extract_date', 'run_date'], errors='ignore')
    keep = [any(str(v).strip() for v in r) for r in filled.itertuples(index=False)]
    positions = [i for i, k in enumerate(keep) if k]
    df = df[keep] if len(df) else df
    wrong = ui.bad_dates(df)
    if wrong:
        st.warning('Not real dates, so only these rows are held for review if you save: ' + '; '.join(wrong))
    conflicts = entry_checks.identity_conflicts(df, records)
    for c in conflicts:
        c['pos'] = positions[c['pos']]      # back to the row's place in the table
    identity_gate(conflicts, f'{skey}_gate', lambda ids: _fix_entry_row(skey, ekey, ids), df['patient_id'])
    likely_duplicates(df, records)
    df.attrs['mixups'] = len(conflicts)
    return df


# How each new patient scores against the patients already on record: said while the row is being entered, when it is
# easiest to put right. It never blocks Save, because two people can share every detail.
def likely_duplicates(df, records):
    found = duplicate_patients.check_new(store.connect, df.to_dict('records'), records)
    todo = 'Check before saving. If it is the same person, use their existing patient ID. If not, save as usual.'
    for level, box, what in (('high', st.error, todo), ('possible', st.warning, todo),
                             ('unlikely', st.info, 'Nothing to do. The closest patient on record is shown.')):
        at_level = [p for p in found if p['level'] == level]
        if at_level:
            box(f'**{duplicate_patients.LEVELS[level]} (score {duplicate_patients.SCORES[level]}).** {what}\n\n'
                + '\n'.join(f'- {duplicate_patients.sentence(p)}' for p in at_level))


# The table as the person sees it now: the stored base plus the edits the editor holds (st.data_editor state).
def _current_rows(skey, ekey):
    base = st.session_state[f'{skey}_base']
    state = st.session_state.get(ekey) or {}
    rows = base.to_dict('records')
    for i, ch in state.get('edited_rows', {}).items():
        rows[int(i)].update(ch)
    touched = {int(i) for i, ch in state.get('edited_rows', {}).items() if 'patient_id' in ch}
    for r in state.get('added_rows', []):
        if r.get('patient_id'):
            touched.add(len(rows))
        rows.append({c: r.get(c, '') for c in base.columns})
    edited = {int(i): set(ch) for i, ch in state.get('edited_rows', {}).items()}
    edited |= {len(base) + j: set(r) for j, r in enumerate(state.get('added_rows', []))}
    gone = {int(i) for i in state.get('deleted_rows', [])}
    return rows, touched, edited, gone


def _store_rows(skey, rows, gone):
    base = st.session_state[f'{skey}_base']
    st.session_state[f'{skey}_base'] = pd.DataFrame([r for i, r in enumerate(rows) if i not in gone],
                                                     columns=base.columns).fillna('').reset_index(drop=True)
    typed()[skey] = st.session_state[f'{skey}_base']       # the copy that comes back when the page is left
    st.session_state[f'{skey}_ver'] = st.session_state.get(f'{skey}_ver', 0) + 1


def _record_values(rec):
    return {c: (dates.shown(rec[c]) if c == 'birth_date' else rec[c]) for c in entry_checks.DETAIL_COLUMNS}


# on_change of the entry table: a row whose patient ID was just typed gets that patient's last-visit details, in
# every cell the person hasn't typed in themselves.
def _prefill_rows(skey, ekey, records):
    rows, touched, edited, gone = _current_rows(skey, ekey)
    filled = False
    for i in touched - gone:
        rec = records.get(str(rows[i].get('patient_id') or '').strip())
        if not rec:
            continue
        for c, v in _record_values(rec).items():
            if c not in edited.get(i, set()) - {'patient_id'} and v and rows[i].get(c) != v:
                rows[i][c], filled = v, True
    if filled:
        _store_rows(skey, rows, gone)


# Give rows new patient IDs ({row position: patient_id}); everything else in the rows stays as entered.
def _fix_entry_row(skey, ekey, ids):
    rows, _, _, gone = _current_rows(skey, ekey)
    live = [r for i, r in enumerate(rows) if i not in gone]
    for pos, pid in ids.items():
        live[pos]['patient_id'] = pid
    _store_rows(skey, live, set())


_DIALOG_OPEN = []    # one pop-up per page run (Streamlit allows only one open at a time)


# Rows whose birth date or sex don't match their patient ID's record. A pop-up asks what each one is: a
# different patient (gets a new patient ID; the details entered are kept), the wrong ID typed (another existing
# patient ID, checked again against that patient's record), or left as entered and held for review. The entered details are never
# replaced with the record's. fix({row position: new patient_id}) applies the answers.
def identity_gate(conflicts, key, fix, taken=()):
    if not conflicts:
        return
    sig = '|'.join(f'{c["pos"]}:{c["patient_id"]}:{c["entered"]}' for c in conflicts)
    with st.container(border=True):
        st.warning(f'**Possible patient ID mix-up** · {len(conflicts)} row(s) don\'t match the patient on record. '
                   'Put them right now, or save: only these rows are held for review, the rest of the day goes through.')
        for c in conflicts:
            st.markdown('- ' + entry_checks.conflict_text(c))
        reopen = st.button('Choose what to do', key=f'{key}_open', type='primary')
    if reopen or st.session_state.get(f'{key}_seen') != sig:
        st.session_state[f'{key}_seen'], st.session_state[f'{key}_ask'] = sig, True
    if st.session_state.get(f'{key}_ask') and not _DIALOG_OPEN:     # stays open until Apply or Close
        _DIALOG_OPEN.append(key)
        mixup_dialog(conflicts, key, fix, set(taken))


@st.dialog('Possible patient ID mix-up', width='large', dismissible=False)
def mixup_dialog(conflicts, key, fix, taken):
    auth.resume()       # a pop-up reruns on its own: answering it is activity too
    st.write('These rows were entered under a patient ID whose record has a different birth date or sex. Choose what '
             'each one is. The details entered are kept as they are.')
    ids, fresh = {}, entry_checks.new_patient_ids(len(conflicts), taken)
    for n, c in enumerate(conflicts):
        with st.container(border=True):
            st.markdown(entry_checks.conflict_text(c))
            new, other, later = (f'A different patient: give this row a new patient ID ({fresh[n]})',
                                 'The wrong patient ID was typed: use another existing patient ID',
                                 'Not sure: leave it as entered, and hold only this row for review')
            pick = st.radio('This row is', [new, other, later], key=f'{key}_pick_{n}', label_visibility='collapsed')
            if pick == new:
                ids[c['pos']] = fresh[n]
            elif pick == other:
                pid = st.text_input('Patient ID', key=f'{key}_pid_{n}', placeholder='e.g. P012').strip().upper()
                if pid and not entry_checks.PATIENT_ID.fullmatch(pid):
                    st.error(f'{pid} is not P followed by digits.')
                elif pid == c['patient_id']:
                    st.error(f'That is the ID already on the row.')
                elif pid:
                    ids[c['pos']] = pid
    b = st.columns(2)
    if b[0].button('Apply', type='primary', key=f'{key}_apply'):
        st.session_state.pop(f'{key}_ask', None)
        if ids:
            fix(ids)
        st.rerun()
    if b[1].button('Close: leave the rows as entered', key=f'{key}_later'):
        st.session_state.pop(f'{key}_ask', None)
        st.rerun()


def stored_day_before(date):
    prev = store.files_by_date().get((pd.Timestamp(date) - timedelta(days=1)).date().isoformat())
    return (store.read_day(prev[0])[0], prev[0]) if prev else (None, '')


# New day entered row by row (also used to fill a missing day on Gates & run).
def entry_form(date, key, default_prefill=True):
    prev, label = stored_day_before(date)
    df = day_table(date, key, prev, label, default_prefill)
    opts = plan_note(store.plan_day(date), key)
    if len(df):
        core_check(df.to_csv(index=False), pd.Timestamp(date).date().isoformat(), df.attrs.get('mixups', 0))
    if st.button(f'Save {pd.Timestamp(date).date()}', key=f'{key}_save', type='primary',
                 disabled=opts is None):
        save_text(df.to_csv(index=False), date, 'entered in app', opts)


# Save several days in date order. opts per date come from plan_note; a day that can't be saved is
# reported and the others are still saved.
def save_days(texts, source, opts):
    auth.require('daily.edit')
    roster_changes([('save_day', f'Save {date}', dict(raw=text, date=pd.Timestamp(date).date().isoformat(),
                                                      source=source[date], **opts[date]))
                    for date, text in sorted(texts.items())], f'{len(texts)} day(s)')


MAX_DAYS = 7


# Several consecutive days entered on the page at once: one table per day, saved together.
def multi_entry_form(dates, key):
    tables, opts = {}, {}
    prev, label = stored_day_before(dates[0])
    for d in dates:
        day = d.isoformat()
        with st.container(border=True):
            st.markdown(f'**{day}**')
            tables[day] = day_table(d, f'{key}_{day}', prev, label)
            opts[day] = plan_note(store.plan_day(d), f'{key}_{day}')
        prev, label = tables[day], f'{day}, entered above'
    blocked = [d for d, o in opts.items() if o is None]
    if blocked:
        st.caption('Confirm or fix ' + ', '.join(blocked) + ' above to save.')
    if st.button(f'Save {len(dates)} days', key=f'{key}_save', type='primary', disabled=bool(blocked)):
        save_days({d: t.to_csv(index=False) for d, t in tables.items()}, dict.fromkeys(tables, 'entered in app'), opts)


# ---------------------------------------------------------------- charts
# Wrap a long category name onto short lines so vertical bars can stay narrow.
def wrap(label, width=12):
    lines = ['']
    for word in str(label).split():
        if lines[-1] and len(lines[-1]) + len(word) >= width:
            lines.append('')
        lines[-1] = f'{lines[-1]} {word}'.strip()
    return '<br>'.join(lines)


def bar_chart(labels, values, unit):
    fig = go.Figure(go.Bar(x=[wrap(l) for l in labels], y=values, marker=dict(color=SERIES[0], cornerradius=4),
                           text=values, textposition='outside', cliponaxis=False, customdata=labels,
                           hovertemplate='%{customdata}: %{y} ' + unit + '<extra></extra>'))
    fig.update_layout(height=135, margin=dict(l=0, r=0, t=14, b=0), bargap=0.45,
                      yaxis=dict(visible=False), xaxis=dict(showgrid=False, tickfont=dict(size=10)))
    st.plotly_chart(fig, width='stretch', config={'displayModeBar': False})


# Counts as words, e.g. "12 Male · 10 Female", for a card that shows each group's number rather than a ratio.
def counts_text(counts):
    return ' · '.join(f'{int(n)} {label}' for label, n in counts.items())


# Inline styles: Streamlit's markdown drops class attributes, so a stylesheet can't target them.
def hero(title, value, sub='', color=None, size='2rem'):
    center = 'text-align:center;margin:0;'
    st.markdown(f'<p style="{center}font-size:.95rem;font-weight:600">{title}</p>'
                f'<p style="{center}font-size:{size};font-weight:700;line-height:1.15;{f"color:{color};" if color else ""}">{value}</p>'
                + (f'<p style="{center}font-size:.78rem;opacity:.7">{sub}</p>' if sub else ''), unsafe_allow_html=True)


# ---------------------------------------------------------------- time period (top of every page)
# One period for the whole app. The choice is kept in keys of its own ('period_kept', 'period_dates'), as Streamlit
# drops a widget's value whenever a page run ends before drawing it (as opening another page from a button does).
def current_period():
    s = st.session_state
    choice = s.get('period_kept', period.ALL)
    return period.make(choice, snapshot.available_dates(), approvals.today(), s.get('period_dates'),
                       store.recent_dates() if choice == 'Last 7 days' else ())


def set_period(choice):
    st.session_state['period_kept'] = choice
    st.session_state.pop('period_pick', None)


def period_bar(key):
    s, now = st.session_state, CTX['period']

    def choose():
        # Picking dates starts from the period on screen, so nothing changes until a date is clicked.
        if s['period_pick'] == period.CUSTOM:
            s['period_dates'] = (date_type.fromisoformat(now.first), date_type.fromisoformat(now.last))
            s.pop('period_range', None)
        s['period_kept'] = s['period_pick']

    # After the first click the calendar holds one date; the period changes once the end date is clicked too.
    def choose_dates():
        if len(s['period_range']) == 2:
            s['period_dates'] = tuple(s['period_range'])

    with st.container(border=True, key='card_period'):
        with st.container(horizontal=True, vertical_alignment='center'):
            s.setdefault('period_pick', now.choice)
            st.segmented_control('Time period', period.CHOICES, key='period_pick', required=True, on_change=choose,
                                 label_visibility='collapsed', width='content')
            if now.choice == period.CUSTOM:
                s.setdefault('period_range', s['period_dates'])
                st.date_input('Dates', key='period_range', on_change=choose_dates, format='MM/DD/YYYY', width=250,
                              label_visibility='collapsed',
                              help='Click a start date, then an end date (the same date twice for one day).')
        if now.choice == period.CUSTOM and len(s['period_range']) == 1:
            st.caption('Now click an end date.')
        else:
            st.caption(f'Showing **{now.first}**' + (f' to **{now.last}**' if now.last != now.first else '')
                       + f' · {len(now.days)} stored day(s). ' + PERIOD_NOTES.get(key, ''))


# The day "as of" figures are for: the last stored day in the period.
def app_date():
    return CTX['period'].day


# How many items the period leaves out of a list of things to act on, with a way to see them.
def hidden_note(n, what, key):
    if n:
        st.warning(f'{n} {what} outside the chosen dates.')
        st.button('Show all dates', key=key, on_click=set_period, args=(period.ALL,))


# ---------------------------------------------------------------- pages
# Each patient's coverage and region on their latest released daily row up to the date (rows the latest
# run held are skipped). Patients without one keep their silver values.
def as_of(pat, date, run):
    rows = store.query("SELECT patient_id, batch_date, coverage_type, region FROM stored_rows "
                       "WHERE batch_date <> 'MISSING' AND batch_date <= ? ORDER BY batch_date, row_num", [date])
    held = {(r['batch_date'], r['patient_id']) for r in (run or {}).get('review', {}).get('held_rows', [])}
    rows = rows[[(d, p) not in held for d, p in zip(rows['batch_date'], rows['patient_id'])]]
    latest = rows.drop_duplicates('patient_id', keep='last').set_index('patient_id')
    pat = pat.copy()
    for col in ('coverage_type', 'region'):
        pat[col] = [latest[col].get(p) or v if p in latest.index else v for p, v in zip(pat['patient_id'], pat[col])]
    return pat


# Gold admissions up to the date, and each stay's length (blank while the stay is still open on the date: a
# stay counts as discharged only if it ended before it, as discharge_date is the last day in hospital).
def stays_as_of(adm, date):
    adm = adm[adm['admit_date'] <= date].copy()
    ended = (adm['discharge_date'].fillna('') != '') & (adm['discharge_date'].fillna('') < date)
    adm.loc[~ended, 'length_of_stay'] = ''
    return adm, pd.to_numeric(adm['length_of_stay'], errors='coerce')


SUMMARY_CARD_HEIGHT = 270  # every Summary card, number or chart, is this tall


def page_summary():
    run = store.latest_run()
    source = st.radio('Show', ['Latest pipeline run', 'Last released gold (database)'], horizontal=True, key='summary_src')
    if source.startswith('Latest'):
        adm, pat, fac = (store.released(t) for t in ('decision_ready_admissions', 'patients', 'facilities'))
        status = run['status'] if run else None
        when = run['finished_at'] if run else None
    else:
        try:
            adm = store.query('SELECT * FROM gold_decision_ready_admissions')
            pat = store.query('SELECT * FROM gold_patients')
            fac = store.query('SELECT * FROM gold_facilities')
            info = store.query("SELECT run_id, started_at, status FROM pipeline_runs WHERE released ORDER BY started_at DESC LIMIT 1")
            status, when = info['status'][0], str(info['started_at'][0])
        except store.DbError:
            st.info('Nothing has been released yet. A GREEN or YELLOW run releases gold into the database.')
            return
    if run is None and source.startswith('Latest'):
        st.info('No pipeline run from the app yet; the cards show the gold files currently on disk. '
                'Run the pipeline on **Gates & pipeline run** to refresh them.')
    elif status == 'FAILED' and source.startswith('Latest'):
        st.warning(f'⛔ The latest run did not rebuild gold ({run["stopped_at"]} did not succeed), so these cards show the '
                   'gold from before it. See **Rows to review**.')
    elif status == 'RED' and source.startswith('Latest'):
        st.error('⛔ The latest run is **RED**: nothing was released, so these cards show the last GREEN/YELLOW '
                 'release. Review the run on **Rows to review**.')
    if adm.empty:
        st.warning('No gold admissions yet. Run the pipeline on **Gates & pipeline run**.')
        return

    # The period at the top of the page: admissions that started in it, stays that ended in it for the average length,
    # and who was in hospital on its last stored day whenever they came in. A stay counts as discharged only if it
    # ended before that day (discharge_date is the last day in hospital). Coverage / region are as of that day too.
    p, date = CTX['period'], app_date()
    every, stay = stays_as_of(adm, date)
    open_stays = int(stay.isna().sum())
    ended = every['discharge_date'].map(lambda d: bool(d) and p.has(d)).astype(bool)
    done, los = every[ended & stay.notna()], stay[ended & stay.notna()]
    adm = p.rows(every, 'admit_date')
    pat = as_of(pat[pat['patient_id'].isin(adm['patient_id'])], date, run)
    names = dict(zip(fac.get('facility_id', []), fac.get('facility_name', [])))
    st.caption(f'Admissions that started {p.text}. In hospital, coverage and region are as of **{date}**. '
               'Release status is from the latest run.')

    # Eleven cards of one size in a three-column grid: five headline numbers, then six charts. A number card has
    # no chart, so its content is centred in the card.
    def release():
        hero('Release status', f'{STATUS_ICON.get(status, "")} {status or "—"}',
             f'run finished {str(when).replace("T", " ")[:16]}' if when else 'no app run yet', STATUS_COLOR.get(status),
             size='2.6rem')

    def avg_stay():
        hero('Avg length of stay', f'{los.mean():.1f} days' if los.notna().any() else '—',
             f'{int(los.notna().sum())} stay(s) ended · min {los.min():.0f} · max {los.max():.0f} · by type below'
             if los.notna().any() else 'no stays ended in this period')
        by_type = done.assign(los=los).groupby('admission_type')['los'].mean().round(1)
        if len(by_type):
            bar_chart(by_type.index.tolist(), by_type.tolist(), 'days avg')

    def coverage():
        cov = pat['coverage_type'].value_counts().reindex(ALLOWED['coverage_type']).fillna(0).astype(int)
        changed = changes.build(run, ['coverage_type'], period=p)['patient_id'].nunique() if run else None
        hero('Coverage', f'{cov.idxmax()}', f'most common · {changed} changed coverage' if changed is not None else 'most common')
        bar_chart(cov.index.tolist(), cov.tolist(), 'patients')

    def admission_type():
        types = adm['admission_type'].value_counts().reindex(ALLOWED['admission_type']).fillna(0).astype(int)
        hero('Admission type', counts_text(types), 'admissions by type', size='1.1rem')
        bar_chart(types.index.tolist(), types.tolist(), 'admissions')

    def sex():
        n = pat['sex'].value_counts().reindex(['M', 'F']).fillna(0).astype(int).rename({'M': 'Male', 'F': 'Female'})
        hero('Sex', counts_text(n), 'patients with a gold admission', size='1.3rem')
        bar_chart(n.index.tolist(), n.tolist(), 'patients')

    def facility():
        f = adm['facility_id'].map(lambda x: f'{x} {names.get(x, "")}'.strip() if x else 'blank').value_counts()
        hero('Facility', f'{len(f)}', 'facilities · admissions per facility')
        bar_chart(f.index.tolist(), f.tolist(), 'admissions')

    def region():
        reg = pat['region'].value_counts().reindex(ALLOWED['region']).fillna(0).astype(int)
        hero('Region', f'{reg.idxmax()}', 'most patients · patients per region')
        bar_chart(reg.index.tolist(), reg.tolist(), 'patients')

    number = lambda title, value, sub: lambda: hero(title, value, sub, size='2.6rem')
    cards = [(release, True), (number('Gold admissions', len(adm), f'admitted {p.text}'), True),
             (number('Patients', pat['patient_id'].nunique(), 'with a gold admission'), True),
             (number('Facilities', adm['facility_id'].replace('', None).nunique(), 'with a gold admission'), True),
             (number('In hospital', open_stays, f'on {date}'), True),
             (avg_stay, False), (coverage, False), (admission_type, False), (sex, False), (facility, False),
             (region, False)]
    if adm.empty:
        cards = [c for c in cards if c[0] not in (coverage, admission_type, sex, facility, region)]
        st.info(f'No admissions started {p.text}, so there are no admission charts to show.')
    for start in range(0, len(cards), 3):
        cols = st.columns(3)
        for col, (draw, centred) in zip(cols, cards[start:start + 3]):
            with col.container(border=True, height=SUMMARY_CARD_HEIGHT,
                               vertical_alignment='center' if centred else 'top'):
                draw()

    if run:
        st.divider()
        day_changes(run, p.last, p.first)



# Who is in hospital on one date, using only the days up to it. No file names or paths here.
def daily_snapshot():
    dates = snapshot.available_dates()
    if not dates:
        st.info('No days yet. Add one on **Add a day** or **Historical ingest**.')
        return
    p = CTX['period']
    if not p.days:
        st.info(f'No day is stored {p.text}. Pick other dates at the top of the page.')
        return
    date = p.day    # the last stored day in the period picked at the top of the page
    st.markdown(f'**Who is in hospital on {date}**')
    run = store.latest_run()
    fac = pipeline.read_csv('data/bronze/facilities.csv')
    names = dict(zip(fac.get('facility_id', []), fac.get('facility_name', [])))
    df, m = snapshot.build(date, run, names)
    c = st.columns(4)
    c[0].metric('Patients present', m['present'])
    c[1].metric('First-time admissions', m['first'])
    c[2].metric('Readmissions', m['readmissions'])
    c[3].metric('Held or not checked', m['held'] + m['unchecked'])
    if m['transfers']:
        st.caption(f'{m["transfers"]} patient(s) started a new stay today without leaving hospital (new facility or admission type).')
    if m['no_id']:
        st.warning(f'{m["no_id"]} row(s) on this date have no patient ID, so they can\'t be shown or counted.')
    if df.empty:
        st.caption('No patients on this date.')
    else:
        ui.show(df, hide_index=True, width='stretch',
                     column_config={'Age': st.column_config.NumberColumn('Age', help='Age on the date shown'),
                                    'Previous admissions': st.column_config.NumberColumn(
                                        'Previous admissions', help='Earlier stays up to the date shown')})
        # Built in memory from the table above; nothing is written on the server. utf-8-sig so Excel
        # shows the status symbols correctly.
        st.download_button('Download daily snapshot (CSV)', df.to_csv(index=False).encode('utf-8-sig'),
                           file_name=f'patient_snapshot_{date}.csv', mime='text/csv', key='snapshot_download')
    st.caption('Counts and history use only days up to the date shown. ✅ Checked: the latest pipeline run released '
               'this row. ⛔ Held: the row failed a check, so the last checked values are shown instead (see **Rows to '
               'review**). ⏳ Not checked yet: added or changed after the latest pipeline run.')


DAILY_TABS = ['Days', 'Add a day', 'Historical ingest', 'View / edit a day']


# Tabs that keep the one a person picked across reruns, and that a button elsewhere can open on a given tab
# (jump_to). The browser keeps the picked tab while the tabs stay the same widget; jumping gives them a new key,
# so they are drawn again starting on the wanted tab.
def jump_tabs(labels, name, default):
    want = st.session_state.get(f'{name}_want')
    return st.tabs(labels, default=want if want in labels else default, key=f'{name}_{st.session_state.get(f"{name}_jump", 0)}')


def jump_to(name, label):
    st.session_state[f'{name}_want'] = label
    st.session_state[f'{name}_jump'] = st.session_state.get(f'{name}_jump', 0) + 1


# ---------------------------------------------------------------- core database (app/core_sync.py)
def day_text(v):
    return '' if v is None or pd.isna(v) else str(v)[:10]


# Saved days are applied to the core schema too. This panel shows its census, the prefilled next-day CSV, the
# "were they discharged?" question and its rows to review.
def core_panel(days):
    s = core_sync.status()
    with st.container(border=True, key='card_core'):
        st.markdown(f'**Core database** · {s["backend"]}')
        if 'error' in s:
            st.warning('The core database can\'t be reached, so saved days only go to the app for now: ' + s['error'])
            return
        if not s['ready']:
            st.info('The core database isn\'t built yet. Building it loads the facilities from '
                    '`data/bronze/facilities.csv`, then takes the days the latest GREEN or YELLOW pipeline run checked, '
                    'without the rows that run held (those wait on **Rows to review**). After that it follows every '
                    'pipeline run by itself.')
            if ME['role'] == 'admin' and st.button('Build the core database', key='core_setup', type='primary'):
                core_build()
            return
        census = s['census']
        cols = st.columns(max(len(census), 1))
        for col, r in zip(cols, census.itertuples()):
            col.metric(f'{r.facility_id} · {r.facility_name}', int(r.patients_now), help='Patients admitted now')
        last = pd.to_datetime(days['batch_date'], errors='coerce').max() if len(days) else None
        nxt = (last + timedelta(days=1)).date() if last is not None and not pd.isna(last) else None
        if nxt and len(s['prefill']):
            st.download_button(f'Download prefilled CSV for {nxt}', core_sync.prefill_csv(s['prefill'], nxt),
                               file_name=f'prefilled_{nxt}.csv', mime='text/csv', key='core_prefill',
                               help='One row per patient still admitted, with admission_id filled in. Take out anyone '
                                    'who left, add new arrivals, then upload it below.')
        pending = s['pending']
        if len(pending) and auth.can('daily.edit'):
            c = st.columns([4, 1], vertical_alignment='center')
            c[0].warning(f'Still admitted but missing from {dates.shown(day_text(pending["missing_on"].iloc[0]))}: '
                         f'**{tasks.names(pending["patient_id"], 12)}**. Did they leave?')
            if c[1].button('Answer', key='core_answer'):
                st.session_state['core_ask_discharge'] = True
                st.rerun()
        if ME['role'] == 'admin':
            with st.popover('Rebuild from the last released run'):
                st.write('The core follows every pipeline run by itself: after a GREEN or YELLOW run it takes the rows '
                         'that run let through. Use this if it looks out of step. Review decisions, discharge answers '
                         'and the facilities list are kept.')
                if st.button('Rebuild', key='core_rebuild'):
                    core_build()
        if len(s['reviews']):
            c = st.columns([4, 1], vertical_alignment='center')
            c[0].info(f'{len(s["reviews"])} row(s) the pipeline let through were held by the core\'s own checks.')
            if c[1].button('Review', key='core_to_review'):
                open_page('issues')


# Patients still admitted but missing from the latest day, on Rows to review: the welcome page counts them as an issue.
def unconfirmed_discharges():
    s = core_sync.status()
    if not s.get('ready') or not len(s['pending']):
        return
    pending = s['pending']
    with st.container(border=True, key='card_discharges'):
        st.markdown(f'### Discharge not confirmed ({len(pending)})')
        st.caption(f'Still admitted, but not in the list for {day_text(pending["missing_on"].iloc[0])}. Someone has to say whether '
                   'they left.')
        ui.show([{'Patient': r.patient_id, 'Admission': r.admission_id, 'Hospital': r.facility_id,
                  'Last seen': day_text(r.last_seen) or '—'} for r in pending.itertuples()])
        if auth.can('daily.edit') and st.button('Answer', key='issues_discharges'):
            st.session_state['core_ask_discharge'] = True
            st.rerun()


# Rows the pipeline let through but the core's own checks held (core.review_items), on Rows to review after the
# pipeline's issues. Accept applies the change (the row becomes that day's row, moving the admission if the
# facility changed, or the details go into the patient record); Reject keeps what is stored.
def core_reviews():
    s = core_sync.status()
    if not s.get('ready') or not len(s['reviews']):
        return
    reviews = s['reviews']
    with st.container(border=True, key='card_core_reviews'):
        st.markdown(f'### Caught by the core database ({len(reviews)})')
        st.caption('The pipeline let these rows through, but the core database\'s own checks held them, so they are '
                   'not in the core tables yet.')
        ui.show(reviews[['review_id', 'extract_date', 'patient_id', 'kind', 'fields_differ', 'stored_values',
                         'incoming_values', 'suggested_fix', 'detail']], hide_index=True, width='stretch')
        if not auth.can('daily.edit'):
            return
        st.caption('**Accept** applies the change. **Reject** keeps what is stored. The decision is kept when the core '
                   'is rebuilt after the next pipeline run.')
        labels = {r.review_id: f'#{r.review_id} · {r.patient_id or "—"} · {r.kind} ({r.stage})'
                  for r in reviews.itertuples()}
        pick = st.selectbox('Review', list(labels), format_func=labels.get, key='core_review_pick')
        chosen = reviews[reviews['review_id'] == pick].iloc[0]
        use_row = None
        if chosen['stage'] == 'in_file':
            copies = core_sync.held_copies(int(chosen['upload_id']), chosen['patient_id'])
            ui.show(copies, hide_index=True, width='stretch')
            if len(copies):
                use_row = st.radio('Use row', copies['row_num'].tolist(), horizontal=True, key=f'core_use_row_{pick}')
        c = st.columns(2)
        for col, accept, text in ((c[0], True, 'Accept'), (c[1], False, 'Reject')):
            if col.button(text, key=f'core_review_{text}', width='stretch'):
                try:
                    done = core_sync.resolve(int(pick), accept, None if use_row is None else int(use_row))
                except ValueError as e:
                    st.error(str(e))
                else:
                    flash(f'Review #{pick} {text.lower()}ed: {done}.')
                    st.rerun()


# Pairs of patient IDs that may be one person (engineering/duplicate_patients.py), for a person to decide. Nothing is
# merged or held: saying "same person" keeps the pair listed until the day files use one ID.
def duplicate_review():
    every = CTX['duplicates']
    waiting, confirmed, apart = ([p for p in every if p['status'] == s] for s in duplicate_patients.STATUSES)
    with st.container(border=True, key='card_duplicates'):
        st.markdown(f'### Duplicate patients to check ({len(waiting)})')
        points = ', '.join(f'{duplicate_patients.LABEL[f]} {n}' for f, n in duplicate_patients.POINTS.items())
        st.caption(f'Two patient IDs that may be the same person, whatever the dates above. Points for each matching detail: {points}. '
                   'Even a score of 100 is not proof: two people can share all of these details.')
        ui.show([{'Score': duplicate_patients.SCORES[k].capitalize(), 'Result': name, 'Waiting for a decision':
                  str(sum(p['level'] == k for p in waiting)) if k != 'unlikely' else 'No decision needed'}
                 for k, name in duplicate_patients.LEVELS.items()])
        if waiting:
            ui.show([{'New patient': p['new_id'], 'Existing patient': p['existing_id'], 'Score': p['score'],
                      'Result': duplicate_patients.LEVELS[p['level']], 'Same': duplicate_patients.words(p['same']),
                      'Different': duplicate_patients.words(p['different']) or '—'} for p in waiting])
        else:
            st.success('No pairs waiting for a decision.')
        if waiting and auth.can('daily.edit'):
            _decide_duplicate(waiting)
        if confirmed:
            st.markdown('**Confirmed as the same person, still to correct**')
            st.caption('Change the wrong patient ID to the right one in the day files (Daily patients). The pair leaves this '
                       'list once the pipeline has run and only one ID is left.')
            _decided_duplicates(confirmed, 'same')
        if apart:
            with st.expander(f'Checked: different people ({len(apart)})'):
                _decided_duplicates(apart, 'apart')
        if st.toggle(f'Show unlikely duplicates (score {duplicate_patients.SCORES["unlikely"]})', key='dup_unlikely'):
            with store.connect() as con:
                unlikely = [p for p in duplicate_patients.closest(con) if p['level'] == 'unlikely']
            st.caption(f'{len(unlikely)} patient(s) whose closest match among the patients registered before them scores '
                       f'{duplicate_patients.SCORES["unlikely"]}. Only the closest match is shown.')
            ui.show([{'Patient': p['new_id'], 'Closest existing patient': p['existing_id'], 'Score': p['score'],
                      'Result': duplicate_patients.LEVELS[p['level']], 'Same': duplicate_patients.words(p['same']) or '—'}
                     for p in unlikely])


# The list is part of the key: once a pair leaves it the browser would go on showing that pair's name over the next
# pair's details, so a changed list gets a new picker. The same for the picker in _decided_duplicates.
def _decide_duplicate(waiting):
    by_key = {f'{p["new_id"]}|{p["existing_id"]}': p for p in waiting}
    k = st.selectbox('Pair to check', list(by_key), key=f'dup_pick_{",".join(by_key)}', format_func=lambda k: (
        f'{by_key[k]["new_id"]} and {by_key[k]["existing_id"]} · score {by_key[k]["score"]}'))
    p = by_key[k]
    ui.show([{'Detail': duplicate_patients.LABEL[f].capitalize(), p['new_id']: dates.shown(p['new'][f]) or '—',
              p['existing_id']: dates.shown(p['existing'][f]) or '—', 'Points': n if f in p['same'] else 0}
             for f, n in duplicate_patients.POINTS.items()])
    note = st.text_input('What did you check?', key=f'dup_note_{k}', placeholder='e.g. called the patient, compared ID cards')
    c = st.columns(2)
    for col, decision, text in ((c[0], 'same_person', 'Same person'), (c[1], 'different_people', 'Different people')):
        if col.button(text, key=f'dup_{decision}', width='stretch', disabled=not note.strip()):
            auth.require('daily.edit')
            with store.connect() as con:
                duplicate_patients.decide(con, p, decision, note, auth.user())
            flash(f'{p["new_id"]} and {p["existing_id"]}: saved as {text.lower()}.')
            st.rerun()


def _decided_duplicates(pairs, key):
    ui.show([{'Patients': f'{p["new_id"]} and {p["existing_id"]}', 'Score': p['score'], 'Checked': p['review']['note'],
              'By': p['review']['decided_name'], 'When': str(p['review']['decided_at'])[:16]} for p in pairs])
    if auth.can('daily.edit'):
        names = {f'{p["new_id"]} and {p["existing_id"]}': p for p in pairs}
        c = st.columns([3, 1], vertical_alignment='bottom')
        pick = c[0].selectbox('Change a decision', list(names), key=f'dup_undo_pick_{key}_{",".join(names)}')
        if c[1].button('Check again', key=f'dup_undo_{key}', width='stretch'):
            auth.require('daily.edit')
            with store.connect() as con:
                duplicate_patients.reopen(con, names[pick], auth.user())
            st.rerun()


def core_build():
    with st.spinner('Replaying the released days…'):
        try:
            msg = core_sync.build_from_app_days()
        except (ValueError, PermissionError) as e:
            st.error(str(e))
            return
    flash(f'Core database built: {msg}.')
    st.rerun()


# What the core database will do with a day, shown before Save (core_rules.preview: nothing is kept). Bad values
# and duplicates are held for review and never loaded into the core tables.
# mixups: rows that don't match their patient's record. The pipeline holds them before the core sees them, so they are counted
# as held here too.
def core_check(text, date, mixups=0):
    stored = [d for d in store.files_by_date() if d != MISSING]
    with st.container(border=True):
        if stored and date < max(stored):
            st.caption(f'**Checks before saving** · {date} is before the latest day ({max(stored)}). After you save, the '
                       'pipeline checks every day again and the core follows its verdict.')
            return
        pv = core_sync.preview_day(text, store.plan_day(date)['file_name'])
        if pv is None:
            st.caption('**Checks before saving** · the core database isn\'t built yet.')
            return
        if 'error' in pv:
            st.error(f'**Checks before saving** · the core database can\'t read this file: {pv["error"]}')
            return
        res, reviews = pv['result'], pv['reviews']
        if res.status == 'no_change':
            st.caption('**Checks before saving** · this exact file is already loaded for this day: nothing will change.')
            return
        c = res.counts
        st.markdown('**Checks before saving** · after you save, the pipeline checks the day first: rows it holds wait on '
                    '**Rows to review**; the rest go through the core database\'s own checks.')
        cols = st.columns(4)
        cols[0].metric('Rows that load', max(0, c.get('loaded', 0) + c.get('unchanged', 0) - mixups))
        cols[1].metric('Held for review', c.get('held', 0) + len(reviews[reviews['kind'] == 'invalid_row']) + mixups)
        cols[2].metric('New patients', len(pv['new_patients']))
        cols[3].metric('Transfers', len(res.transferred))
        if len(reviews):
            st.warning(f'{len(reviews)} problem(s) in this file. Those rows will wait for a person and are **not** '
                       'loaded into the core tables until a fix is accepted.')
            ui.show(reviews[['patient_id', 'kind', 'fields_differ', 'stored_values', 'incoming_values', 'detail']],
                    hide_index=True, width='stretch')
        if len(pv['missing']):
            st.caption('Missing from this day (you\'ll be asked whether they were discharged): '
                       + ', '.join(f'{r.patient_id} ({r.admission_id})' for r in pv['missing'].itertuples()))


@st.dialog('Were these patients discharged?', width='large')
def discharge_dialog(pending):
    auth.resume()
    auth.require('daily.edit')
    st.write(f'These patients are still admitted but are not on the patient list for '
             f'**{day_text(pending["missing_on"].iloc[0])}**. **Discharged** closes the admission on the last day they '
             'were seen. **Still admitted** keeps it open and logs that they were missing from the day.')
    answers = {}
    for r in pending.itertuples():
        seen = day_text(r.last_seen) or f'admitted {day_text(r.admit_date)}'
        answers[r.admission_id] = st.radio(f'{r.patient_id} · {r.admission_id} at {r.facility_id} · last seen {seen}',
                                           ['Discharged', 'Still admitted'], index=None, horizontal=True,
                                           key=f'core_dis_{r.admission_id}')
    c = st.columns(2)
    if c[0].button('Save answers', type='primary', disabled=not any(answers.values()), key='core_dis_save'):
        done = []
        for aid, answer in answers.items():
            if answer:
                try:
                    core_sync.answer_discharge(aid, answer == 'Discharged')
                    done.append(f'{aid} {answer.lower()}')
                except ValueError as e:
                    done.append(f'{aid} not saved ({e})')
        st.session_state.pop('core_ask_discharge', None)
        flash('Core database: ' + ', '.join(done) + '.')
        st.rerun()
    if c[1].button('Ask me later', key='core_dis_later'):
        st.session_state.pop('core_ask_discharge', None)
        st.rerun()


# Opens the pop-up after the core was updated and left admitted patients out (core_sync sets the flag), or when
# Answer is clicked on the core panel.
def discharge_prompt():
    if not st.session_state.get('core_ask_discharge') or not auth.can('daily.edit'):
        return
    s = core_sync.status()
    if s.get('ready') and len(s['pending']):
        discharge_dialog(s['pending'])
    else:
        st.session_state.pop('core_ask_discharge', None)


def page_daily():
    days = store.list_days()
    picked_days = CTX['period'].rows(days, 'batch_date')    # what is shown; adding a day always goes by every stored day
    c = st.columns(4)
    c[0].metric('Days stored', len(picked_days))
    c[1].metric('First date', picked_days['batch_date'].min() if len(picked_days) else '—')
    c[2].metric('Last date', picked_days['batch_date'].max() if len(picked_days) else '—')
    c[3].metric('Patient rows', int(picked_days['row_count'].sum()) if len(picked_days) else 0)
    tabs = jump_tabs(DAILY_TABS, 'daily_tab', DAILY_TABS[0])
    with tabs[0]:
        daily_snapshot()
    with tabs[1]:
        st.caption(f'Days are stored in the database ({store.backend_label()}), which every pipeline step '
                   'reads. No CSV copy is kept; a replaced day\'s earlier version stays in its history (Admin).')
        core_panel(days)
        csv_on = csv_backup_switch('add')
        ways = ['Enter rows on the page'] + (['Upload CSVs (backup)'] if csv_on else [])
        if st.session_state.get('add_way') not in ways:
            st.session_state.pop('add_way', None)
        how = st.radio('How', ways, horizontal=True, key='add_way') if len(ways) > 1 else ways[0]
        if how.startswith('Upload'):
            csv_upload()
        else:
            last = pd.to_datetime(days['batch_date'], errors='coerce').max() if len(days) else pd.Timestamp.today()
            nxt = (last + timedelta(days=1)).date()
            st.session_state.setdefault('add_dates', (nxt, nxt))
            picked = st.date_input('Dates', key='add_dates', format='MM/DD/YYYY',
                                   help='Pick one date, or click a start and an end date to enter several days at once.')
            picked = [d for d in (picked if isinstance(picked, (tuple, list)) else [picked]) if d]
            if picked:
                start, end = picked[0], picked[-1]
                dates = [(pd.Timestamp(start) + timedelta(days=i)).date() for i in range((end - start).days + 1)]
                if len(dates) == 1:
                    entry_form(start, 'add_manual')
                elif len(dates) > MAX_DAYS:
                    st.warning(f'Pick at most {MAX_DAYS} days at a time here; use **Historical ingest** for more.')
                else:
                    multi_entry_form(dates, 'add_multi')
    with tabs[2]:
        page_historical()
    with tabs[3]:
        # A day opened from a button elsewhere (open_page) stays in the list even when it is outside the period.
        listed = days[days['file_name'].isin([*picked_days['file_name'], st.session_state.get('view_day_opened')])]
        if listed.empty:
            st.info(f'No day is stored {CTX["period"].text}. Pick other dates at the top of the page.')
        else:
            by_name = listed.set_index('file_name')['batch_date']
            if st.session_state.get('view_day') not in set(listed['file_name']):
                st.session_state.pop('view_day', None)
            name = st.selectbox('Day file', listed['file_name'], key='view_day',
                                format_func=lambda n: f'{n} · {by_name[n]}')
            if auth.can('daily.edit'):
                day_editor(name, f'view_{name}')
            else:
                ui.show(store.read_day(name)[0], hide_index=True, width='stretch')
            run = store.latest_run()
            if run and auth.can('changes.view'):
                st.divider()
                day_changes(run, by_name[name])
            if auth.can('day.archive'):
                with st.popover('Archive this day'):
                    st.write(f'Takes {name} out of the pipeline. It is kept in the archived days and can be restored for '
                             f'{store.storage_limits.DAYS_ARCHIVED} days, then it is deleted for good.')
                    if st.button('Archive', key=f'arch_{name}'):
                        auth.require('day.archive')
                        roster_change('archive_day', f'Archive {name}',
                                      f'Archived {name}. Restore it below under Archived days.',
                                      name=name, reason='archived from Daily patients')
        if auth.can('day.archive'):
            archived_days()


# Several past days at once: many day files, or one file holding many extract_dates.
# Entering rows on the page is the way days are added. CSV upload is a backup for when that isn't working: it is
# off until an admin switches it on, and then only admins can upload. Returns whether this user may upload now.
# The switch is shown in two tabs of Daily patients (Add and Historical), which Streamlit draws in the same run, so
# each copy has its own key (where). Both always show the stored setting, and changing either one saves it.
def csv_backup_switch(where):
    on = store.setting('csv_upload') == 'on'
    if (auth.user() or {}).get('role') != 'admin':
        return False
    key = f'csv_backup_{where}'
    st.session_state[key] = on
    st.toggle('Backup CSV upload', key=key, on_change=_set_csv_backup, args=(key,),
              help='Turn on only while entering rows on the page isn\'t working. Only admins can upload. A row '
                   'with an error is held for review; the other rows go through.')
    return on


def _set_csv_backup(key):
    store.set_setting('csv_upload', 'on' if st.session_state[key] else 'off', auth.user()['username'])


def _fix_csv_row(fkey, ids):
    df, malformed = store.parse_csv(st.session_state[fkey])
    for pos, pid in ids.items():
        df.loc[df.index[pos], 'patient_id'] = pid
    st.session_state[fkey] = df.to_csv(index=False) + ''.join(','.join(f) + '\n' for f in malformed)


# Backup CSV upload (admins, while csv_backup_switch is on). Dates in any readable format are converted. A row with
# an error is saved and held for review, and the other rows go through. Only a file with a missing column or no valid
# date can't be saved; the other files still can.
def csv_upload():
    ups = st.file_uploader('Day files, one per day (CSV with ' + ', '.join(DAY_COLUMNS) + '; city and run_date optional, '
                           'today if left out). Pick several files to add several days at once.',
                           type='csv', accept_multiple_files=True, key='add_upload')
    texts, source, opts, names, blocked = {}, {}, {}, {}, []
    for n, up in enumerate(ups or []):
        fkey = f'csv_text_{up.file_id}'
        if fkey not in st.session_state:
            st.session_state[fkey] = entry_checks.read_upload(up.getvalue().decode('utf-8-sig'))
        uploaded = st.session_state[fkey]
        text = core_sync.without_admission_id(uploaded)
        df, malformed = store.parse_csv(text)
        date = store.batch_date(df)
        with st.container(border=True):
            st.markdown(f'**{up.name}**')
            ui.show(df, hide_index=True, width='stretch')
            if date == MISSING:
                st.error('No valid extract_date in this file, so it can\'t be placed on a day. Add extract_date '
                         'and upload again. The other files can still be saved.')
                blocked.append(up.name)
                continue
            st.write(f'Batch date (most common extract_date): **{date}** · {len(df)} rows'
                     + (f' · {len(malformed)} malformed' if malformed else ''))
            if date in texts:
                st.error(f'{date} is also in {names[date]}; only that file is used. Remove one of them.')
                continue
            gone = entry_checks.missing_columns(df)
            if gone:
                st.error(f'Missing column(s): {", ".join(gone)}, so this file can\'t be saved. Add them and upload it again. The '
                         'other files can still be saved.')
                blocked.append(up.name)
                continue
            conflicts = entry_checks.identity_conflicts(df, entry_checks.patient_records(date))
            identity_gate(conflicts, f'csv_gate_{n}', lambda ids, fkey=fkey: _fix_csv_row(fkey, ids), df['patient_id'])
            errors = entry_checks.row_errors(df, malformed)
            if errors:
                st.warning(f'**{len(errors)} row(s) with an error.** Only these are held for review; the rest of the day goes '
                           'through:\n\n' + '\n'.join(f'- {e}' for e in errors))
            texts[date], source[date], names[date] = text, f'upload {up.name}', up.name
            if uploaded != text:
                st.caption('admission_id is left out of the saved day: day files keep their usual columns.')
            core_check(uploaded, date, len(conflicts))
            opts[date] = plan_note(store.plan_day(date), f'add_up_{n}')
    if blocked:
        st.caption('Not saved: ' + ', '.join(blocked) + '.')
    if texts:
        waiting = [d for d, o in opts.items() if o is None]
        if waiting:
            st.caption('Confirm or fix ' + ', '.join(waiting) + ' above to save.')
        if st.button(f'Save {len(texts)} day(s)', type='primary', disabled=bool(waiting), key='add_up_btn'):
            save_days(texts, source, opts)


def page_historical():
    st.write('Load past days in one go. Each day is saved as its own `dayN_patients.csv` (N counted from day 1) and in the database.')
    mode = st.radio('Files are', ['One day per file', 'One file with many days (split by extract_date)'], key='hist_mode')
    if not csv_backup_switch('historical'):
        st.info('Uploading CSVs is a backup for when entering rows on the page isn\'t working. It is off; an admin can '
                'switch on **Backup CSV upload** here or under **Add a day**.')
        return
    ups = st.file_uploader('CSV files', type='csv', accept_multiple_files=True, key='hist_up')
    if not ups:
        return
    batches, problems = [], []
    for up in ups:
        text = entry_checks.read_upload(up.getvalue().decode('utf-8-sig'))
        df, malformed = store.parse_csv(text)
        if mode.startswith('One day'):
            date = store.batch_date(df)
            if date == MISSING:
                problems.append(f'{up.name}: no valid extract_date')
            else:
                batches.append((date, text, up.name, len(df)))
        else:
            if 'extract_date' not in df.columns:
                problems.append(f'{up.name}: no extract_date column')
                continue
            split, moved = entry_checks.split_days(text)
            if not split:
                problems.append(f'{up.name}: no row has a valid extract_date, so none can be placed on a day')
            if moved:
                problems.append(f'{up.name}: {moved} row(s) without a valid extract_date, or with the wrong number of columns, go with the '
                                'day of the row above them, where they are held for review')
            batches += [(date, raw, up.name, n) for date, (raw, n) in split.items()]
    seen = {}
    for date, _, name, _ in batches:
        seen.setdefault(date, []).append(name)
    for date, names in seen.items():
        if len(names) > 1:
            problems.append(f'{date} appears in more than one upload ({", ".join(names)}); only the first is used')
    batches = sorted({b[0]: b for b in reversed(batches)}.values())
    errors, ready = [], []
    for date, text, name, n in batches:
        df, malformed = store.parse_csv(text)
        gone = entry_checks.missing_columns(df)
        if gone:
            problems.append(f'{name} · {date}: missing column(s) {", ".join(gone)}, so this day is left out')
            continue
        ready.append((date, text, name, n))
        errors += [f'{name} · {date} · {e}' for e in entry_checks.row_errors(df, malformed)]
        errors += [f'{name} · {date} · possible patient ID mix-up: ' + entry_checks.conflict_text(c).replace('**', '')
                   for c in entry_checks.identity_conflicts(df, entry_checks.patient_records(date))]
    batches = ready
    for p in problems:
        st.warning(p)
    if not batches:
        return
    if errors:
        st.warning(f'**{len(errors)} row problem(s).** Only these rows are held for review; everything else goes through:\n\n'
                   + '\n'.join(f'- {e}' for e in errors))
    plan = []
    for date, _, name, n in batches:
        p = store.plan_day(date)
        plan.append({'date': date, 'rows': n, 'from': name, 'saved as': p['file_name'],
                     'action': p['error'] or ('replaces existing' if p['existing'] else
                                              f'before day 1: renumber +{p["shift"]}' if p['shift'] else 'new')})
    ui.show(pd.DataFrame(plan), hide_index=True, width='stretch')
    replace = st.checkbox('Replace days that already exist', key='hist_replace')
    renumber = st.checkbox('Allow renaming every day file when a date is before day 1', key='hist_renum')
    if st.button(f'Ingest {len(batches)} day(s)', type='primary', key='hist_go'):
        auth.require('daily.edit')
        roster_changes([('save_day', f'Save {date}', dict(raw=text, date=pd.Timestamp(date).date().isoformat(),
                                                          source=f'historical upload {name}', replace=replace,
                                                          renumber=renumber))
                        for date, text, name, _ in batches], f'Historical ingest of {len(batches)} day(s)')


def fix_dates(g):
    for d in g.data['missing']:
        st.markdown(f'**Missing {d}** — enter it here, or upload it on Daily patients → Add a day.')
        entry_form(d, f'fix_missing_{d}')
    for date, names in g.data['duplicates'].items():
        st.markdown(f'**{date} is in {len(names)} days.** Keep one; the others are archived (they can be restored for {store.storage_limits.DAYS_ARCHIVED} days).')
        cols = st.columns(len(names))
        for col, n in zip(cols, names):
            col.caption(n)
            ui.show(store.read_day(n)[0], hide_index=True, where=col)
        if not auth.can('day.archive'):
            st.info('Archiving a whole day needs an Admin. Ask an Admin to keep the right day and archive the other.')
            continue
        keep = st.radio('Keep', names, key=f'dup_keep_{date}', horizontal=True)
        if st.button(f'Archive the other file(s) for {date}', key=f'dup_go_{date}'):
            auth.require('day.archive')
            roster_changes([('archive_day', f'Archive {n}', dict(name=n, reason=f'duplicate of {keep} for {date}'))
                            for n in names if n != keep], f'Kept {keep} for {date}')
    for n in g.data['no_date']:
        st.markdown(f'**{n} has no valid extract_date.** Set it for every row, or edit the cells below.')
        c1, c2 = st.columns([2, 1])
        date = c1.date_input('extract_date for every row', key=f'nodate_{n}', format='MM/DD/YYYY', max_value='today')
        if c2.button('Apply to all rows', key=f'nodate_go_{n}'):
            auth.require('daily.edit')
            df = store.read_day(n)[0]
            df['extract_date'] = date.isoformat()
            roster_change('write_day', f'Set extract_date of {n} to {date}', f'Set extract_date of {n} to {date}.',
                          name=n, raw=df.to_csv(index=False), source='extract_date set in app')
        day_editor(n, f'nodate_ed_{n}', add_columns=['extract_date'])


# Days taken out of the pipeline, with a restore button.
def archived_days():
    arch = CTX['period'].rows(store.archived(), 'batch_date')
    with st.expander(f'Archived days ({len(arch)})'):
        st.caption(f'An archived day can be restored for {store.storage_limits.DAYS_ARCHIVED} days, then it is deleted for good.')
        if arch.empty:
            st.caption('none')
            return
        ui.show(arch.drop(columns=['archive_id']).assign(deleted_on=(
            arch['archived_at'] + pd.Timedelta(days=store.storage_limits.DAYS_ARCHIVED)).dt.date), hide_index=True, width='stretch')
        pick = st.selectbox('Restore', arch['archive_id'], key='restore_pick',
                            format_func=lambda a: f'{arch.set_index("archive_id").loc[a, "file_name"]} · '
                                                  f'{arch.set_index("archive_id").loc[a, "batch_date"]}')
        row = arch.set_index('archive_id').loc[pick]
        opts = plan_note(store.plan_day(row['batch_date']), f'restore_{pick}') \
            if row['batch_date'] != MISSING else None
        if st.button('Restore this day', key='restore_go', disabled=opts is None):
            auth.require('day.archive')
            roster_change('restore_day', f'Restore {row["batch_date"]} ({row["file_name"]})',
                          'Restored ' + str(row['batch_date']) + ' as {out}.', archive_id=pick, **opts)


def page_gates():
    results = gates.run_gates()
    blocking = [g for g in results if g.blocking and not g.passed]
    st.subheader('Gates')
    st.caption('Every blocking gate has to pass before the full pipeline can run. Fix a failure here and the gates re-run.')
    for g in results:
        label = ('✅ PASS' if g.passed else ('⛔ FAIL' if g.blocking else '⚠️ WARN')) + f' — {g.title}'
        with st.expander(label, expanded=not g.passed):
            st.write(f'**Checks:** {g.checks}')
            if g.passed:
                if g.output:
                    st.code(g.output, language=None)
                continue
            for p in g.problems:
                st.markdown(f'- `{p}`')
            st.write(f'**Why it failed / why it matters:** {g.why}')
            st.write(f'**To make it pass:** {g.fix}')
            if g.output:
                st.code(g.output, language=None)
            if g.key == 'dates':
                fix_dates(g)
            elif g.key == 'columns':
                for n, gone in g.data['missing'].items():
                    st.markdown(f'**{n}** — fill in {", ".join(gone)}')
                    day_editor(n, f'cols_{n}', add_columns=gone, source='missing columns added in app')

    st.divider()
    how_runs_check()
    st.subheader('Run the full pipeline')
    ui.show(pd.DataFrame([{'step': n, 'script': s, 'does': w, 'needs': ', '.join(nd), 'builds gold': core}
                               for n, s, w, nd, core in pipeline.STEPS]), hide_index=True, width='stretch')
    st.caption('If a step fails, only the steps that need it are skipped; the rest still run so you get as much output as possible. '
               'Gold is released only when every "builds gold" step succeeds.')
    if blocking:
        st.error('Blocked by: ' + '; '.join(g.title for g in blocking) + '. Fix them above to enable the run.')
    if not auth.can('pipeline.run'):
        st.caption(f'Only an Admin can run the pipeline manually. As {auth.role_label()}, your roster saves still '
                   'run it automatically.')
    if st.button('▶ Run full pipeline', type='primary', disabled=bool(blocking) or not auth.can('pipeline.run')):
        auth.require('pipeline.run')
        start_run('Running the full pipeline', how='full', goto='issues')
        st.rerun()


# The admin's choice between the full run and the quick check, with what comparing the two has shown so far. The page only
# ever changes it from this button.
CHECK_NAMES = {'full': 'Full run', 'quick': 'Quick check'}


def how_runs_check():
    st.subheader('How automatic runs check the data')
    how, seen = pipeline.how_to_check(), pipeline.comparisons()
    st.markdown(f'**In use now: {CHECK_NAMES[how]}.** A run starts by itself after every saved change.\n'
                '- **Full run**: checks every row of every day again.\n'
                '- **Quick check**: checks only patients with a new or edited row, against their own earlier rows and the '
                'day before. Everyone else keeps their result from the last run. If it can\'t be used, a full run is '
                'done instead.\n\n'
                '**▶ Run full pipeline** below always checks everything, and compares the two.')
    differ = [c for c in seen if not c['same']]
    if not seen:
        st.info('Not compared yet. From the second full run on, the quick check runs next to it and the result is shown here.')
    elif differ:
        st.warning(f'{len(seen)} run(s) compared: {len(seen) - len(differ)} the same, {len(differ)} different (below).')
        ui.show(pd.DataFrame([{
            'run': c['run_id'], 'only the full run found': _found(c['only_full']),
            'only the quick check found': _found(c['only_quick']),
            'other differences': c.get('error') and f'the quick check failed: {c["error"]}' or ', '.join(c['files']) or '—',
        } for c in differ]), hide_index=True, width='stretch')
    else:
        st.success(f'{len(seen)} run(s) compared, all the same. In {sum(bool(c["patients"]) for c in seen)} of them the '
                   'quick check had new or edited rows to check.')
    if not auth.can('pipeline.run'):
        st.caption('Only an Admin can change this.')
        return
    other = 'quick' if how == 'full' else 'full'
    if st.button(f'Switch to the {CHECK_NAMES[other].lower()}', key='switch_check'):
        auth.require('pipeline.run')
        pipeline.choose_check(other, auth.user()['username'])
        flash(f'Automatic runs now use the {CHECK_NAMES[other].lower()}.')
        st.rerun()


def _found(rows):
    return '; '.join(f'{pid} {date} {issues.issue_label(rule)}' for pid, date, rule in rows) or '—'


# What a finished run checked, in the status box: how much, who is gone since the day before, and whether the quick
# check next to a full run agreed.
def _say_check(box, record):
    c = record.get('check', {})
    if c.get('how') == 'quick':
        box.write(f'Quick check: {c["patients"]} patient(s) checked, for {c["edits"]} new or edited row(s).')
        if c['left']:
            box.write(f'There the day before, not on the new day: {", ".join(c["left"])}.')
    elif c.get('why'):
        box.write(f'Full run instead of the quick check: {c["why"]}.')
    compared = c.get('compared')
    if compared and not compared['same'] and auth.can('pipeline.run'):
        flash('The quick check and the full run did not agree on this run. The full run\'s results are used. See '
              '**Gates & pipeline run**.', 'warning')


# how: 'full' for a run that checks every day; by default what the admin chose (how_runs_check).
# The run goes on in the background (checks.py); this page follows it from its next run on. goto: the page to open once it
# has finished.
def start_run(label, how=None, then=None, goto=None):
    st.session_state['run_job'] = checks.start(label, auth.user(), how, then).id
    if goto:
        st.session_state['run_goto'] = goto


# At the top of every page: the run this person started, with how much of it is done, until it has finished. Then its result,
# which names the rows that were fixed and the ones still held. Also after a reload or opening another page while it runs.
def watch_run():
    s = st.session_state
    job = runner.get(s.get('run_job')) or runner.of_user(ME['username'])
    if not job:
        s.pop('run_job', None)
        return
    s['run_job'] = job.id
    with st.container(border=True, key='card_run'):
        st.markdown(f'**{plain(job.label)}**')
        bar = st.progress(0)
        while not job.finished:
            bar.progress(job.percent, text=f'{job.percent}% · {job.step}')
            auth.resume()       # watching a run isn't being away
            time.sleep(0.15)
        bar.progress(100, text='100% · Finished')
    job.seen = True
    s.pop('run_job', None)
    if job.record:
        _say_check(st.container(), job.record)
    flash(job.message, job.kind)
    for kind, text in job.notes:
        flash(text, kind)
    if job.ask_discharge:
        s['core_ask_discharge'] = True
    if s.get('run_goto'):
        s['goto'] = s.pop('run_goto')
    st.rerun()


# Saved days the latest run didn't check (the app was restarted while it ran): said on every page until they are.
def unchecked_note():
    if not auth.can('daily.edit') or runner.running():
        return
    days = checks.unchecked_days()
    if days:
        c = st.columns([4, 1.2], vertical_alignment='center')
        c[0].warning(f'Saved but not checked yet: {tasks.names(days)}. The last run stopped before it finished.')
        if c[1].button('Run the checks', key='check_now', type='primary'):
            start_checks('Checking the saved days')
            st.rerun()


# A patient back the day after a discharge: ticking the box records it as a real readmission and runs
# the full pipeline again, which then doesn't flag it. The tick is one-shot (cleared by the callback),
# so a later rerun of the page doesn't run the pipeline again. Blocked like the Gates & run button.
def readmission_check(i, n):
    if not auth.can('readmission.confirm'):
        st.caption('Only an Admin can confirm a readmission.')
        return
    pid, date, key = i['patient_id'], i['date'], f'readmit_{n}_{i["patient_id"]}_{i["date"]}'

    def confirm():
        st.session_state[key] = False
        st.session_state['readmit_pending'] = (pid, date)
    st.checkbox(f'✅ This is a real readmission ({pid} on {date}): confirm and run the full pipeline again',
                key=key, on_change=confirm)


# A held row whose values are valid but suspicious (a sex or birth-date change, a possible ID mix-up, coverage that
# changed back) can be accepted as it is. The pipeline then releases it (incremental_load.py reads accepted_rows),
# so it reaches bronze, gold and, through the core's own checks, the core. Invalid or blank values, duplicates and
# wrong-day rows have to be corrected instead. Editing the row afterwards needs a fresh accept.
def accept_check(i, n):
    if not auth.can('readmission.confirm'):
        st.caption('An Admin can accept this row as it is if it is right.')
        return
    pid, date, rule = i['patient_id'], i['date'], i['rule']
    first = coverage_cases.coverage_to_send(pid, date, (i['values'][0] if i['values'] else {}).get('coverage_type')) \
        if rule in coverage_cases.IDENTITY_RULES else ''
    if first:
        st.info(first)
        return
    with st.popover('✅ The row is right: accept it as is'):
        st.write(f'{pid} on {date}: the pipeline will release this row instead of holding it ({issues.issue_label(rule)}), '
                 'and the core database takes it after the run, through its own checks.')
        note = st.text_input('Why is it right? (required)', key=f'accept_note_{n}',
                             placeholder='e.g. checked the ID card at the front desk')
        if st.button('Accept and run the pipeline again', key=f'accept_go_{n}', type='primary', disabled=not note.strip()):
            auth.require('readmission.confirm')
            values = dict(i['values'][0] if i['values'] else {}, patient_id=pid)
            try:
                store.daily_inputs.accept_row(pid, date, rule, values, auth.user(), note)
            except ValueError as e:
                st.error(str(e))
                return
            changed(f'Accepted {pid} on {date} as is ({issues.issue_label(rule)}).')


def run_confirmed_readmission():
    pid, date = st.session_state.pop('readmit_pending')
    auth.require('readmission.confirm')
    blocking = [g.title for g in gates.run_gates() if g.blocking and not g.passed]
    if blocking:
        st.error(f'{pid} on {date} was not confirmed: the pipeline can\'t run yet. Blocked by: '
                 + '; '.join(blocking) + '. Fix them on **Gates & pipeline run**.')
        return
    store.confirm_readmission(pid, date)
    flash(f'{pid} on {date} confirmed as a real readmission.')
    start_run(f'Checking {pid}\'s readmission on {date}')
    st.rerun()


# Check what was saved: after a change, or from an issue's button. Blocked like the Gates & run button.
def start_checks(label):
    blocking = [g.title for g in gates.run_gates() if g.blocking and not g.passed]
    if blocking:
        flash('Saved, but the pipeline can\'t run yet. Blocked by: ' + '; '.join(blocking)
              + '. Fix them on **Gates & pipeline run**; the pipeline runs again after the next change.', 'warning')
        return
    start_run(label)


def table(rows, note=None):
    df = pd.DataFrame(rows)
    if df.empty:
        st.caption('none')
        return df
    if note:
        meaning = df[note].map(lambda r: pipeline.explain(r)[0])
        todo = df[note].map(lambda r: pipeline.explain(r)[1])
        df = df.assign(meaning=meaning, what_to_do=todo)
    ui.show(df, hide_index=True, width='stretch')
    return df


# Every patient issue of the run (held rows and human-review flags merged) in one table: one line per field the
# issue is about, with the last trusted date and value next to the incoming one. Picking a patient narrows the whole
# page to them. The fix actions for one issue are under the table. The underlying records are at the bottom.
def rows_to_review(run):
    if 'readmit_pending' in st.session_state:
        run_confirmed_readmission()
    rv = run['review']
    found = issues.build(rv, store.files_by_date(), run.get('audit', {}).get('scd', []))
    tracked = flags.by_key()
    # Days saved since this run (sha differs from the one the run checked): their issues may already be fixed.
    ran = run.get('day_files') or {}
    now = {d: (sha, at) for d, sha, at in store.query('SELECT batch_date, sha256, ingested_at FROM day_files').values.tolist()}
    edited = {d: at for d, (sha, at) in now.items() if d in ran and ran[d] != sha}
    st.markdown(
        'Each issue below is **one daily row** for one patient. A held row is kept out of bronze and gold, '
        'but the patient\'s other valid daily rows and admissions are still included, and the held day still '
        'counts toward their stay. A row marked *released* only needs a look; nothing was held. A coverage-history '
        'issue is about the patient\'s whole history (*all days*).')
    pick, p = 'All patients', CTX['period']
    in_period = {n for n, i in enumerate(found) if p.has(i['date'])}
    hidden_note(len(found) - len(in_period), 'issue(s) from this run are', 'issues_all_dates')
    if not in_period:
        st.success('No patient issues in this run.' if not found else f'No patient issues {p.text}.')
    else:
        patients = sorted({found[n]['patient_id'] for n in in_period})
        if st.session_state.get('issue_patient') not in ['All patients'] + patients:
            st.session_state.pop('issue_patient', None)
        if len(patients) > 1:
            pick = st.selectbox('Patient', ['All patients'] + patients, key='issue_patient',
                                help='Show only this patient\'s issues, comparisons, flags and records.')
        # n stays each issue's index in found, so widget keys don't change when the patient filter does.
        mine = [(n, i) for n, i in enumerate(found)
                if n in in_period and (pick == 'All patients' or i['patient_id'] == pick)]
        c = st.columns(3)
        c[0].metric('Issues', len(mine))
        c[1].metric('Rows held', sum(i['held'] for _, i in mine))
        c[2].metric('Patients', len({i['patient_id'] for _, i in mine}))
        review_table([i for _, i in mine])
        fix_panel(mine, tracked, edited)

    def ours(rows, col='patient_id'):
        return [r for r in rows if (pick == 'All patients' or r.get(col) == pick) and p.has(r.get('batch_date'))]
    # Unresolved flags this run didn't raise: waiting for a person (no evidence they were fixed), or not
    # re-checked because the run didn't re-run their check over every day. Both stay visible here.
    shown = {flags.key(i['patient_id'], i['date'], i['rule']) for i in found}
    waiting = ours([f for k, f in tracked.items() if f['status'] == 'needs_review'])
    stale = ours([f for k, f in tracked.items() if f['status'] == 'open' and k not in shown])
    if waiting:
        st.warning(f'{len(waiting)} flag(s) are no longer raised, but nothing shows they were fixed, so they still '
                   'need review. An Admin resolves them on **Flags & history** once checked.')
        ui.show(pd.DataFrame([{'patient': f['patient_id'], 'data date': f['batch_date'], 'issue': f['rule'],
                                'first flagged': str(f['first_flagged_at'])[:16],
                                'open for': flags.open_for_text(f['opened_at']), 'why': f['review_note']}
                               for f in waiting]), hide_index=True)
    if stale:
        st.warning(f'{len(stale)} open flag(s) from earlier runs were not re-checked by this run (it did not re-run '
                   'their check over every day), so they stay open. See **Run logs & file changes**.')
        ui.show(pd.DataFrame([{'patient': f['patient_id'], 'data date': f['batch_date'], 'issue': f['rule'],
                                'first flagged': str(f['first_flagged_at'])[:16],
                                'open for': flags.open_for_text(f['opened_at'])} for f in stale]),
                 hide_index=True)
    held_stays, queue = ours(rv['held_stays']), ours(rv['review_queue'])
    days_not_green = {n: d for n, d in run['days_not_green'].items()
                      if p.has(store.file_dates().get(n))} if pick == 'All patients' else {}
    if days_not_green or held_stays or queue:
        st.divider()
    if held_stays:
        st.markdown('**Stays held whole** — every day of these stays was held, so the stay is not in bronze or gold yet')
        table(held_stays)
    if queue:
        st.markdown('**Medallion review queue** (`data/gold/review_queue.csv`)')
        table(queue, 'rule')
    with st.expander('Underlying records (unchanged)' + (f' — {pick} only' if pick != 'All patients' else '')):
        if days_not_green:
            st.markdown('**Days that were not GREEN at intake**')
            ui.show(pd.DataFrame(days_not_green).T.rename_axis('Day file'), width='stretch')
        st.markdown('**Held rows** (`outputs/quarantine.csv`)')
        table(ours(rv['held_rows']), 'reason')
        st.markdown('**Needs a person** (`outputs/human_review.csv`)')
        table(ours(rv['human_review']), 'event')
        st.markdown('**Medallion quarantine** (`data/silver/quarantine.csv`)')
        table(ours(rv['silver_quarantine']))
        st.markdown('**SCD quarantine** (`data/gold/scd2_coverage_history_quarantine.csv`)')
        table(ours(rv['scd_quarantine']))


# The review queue as one compact table: a line per field an issue is about (a mix-up has two, sex and birth
# date), read only from that issue, so no other patient from the same day file appears.
def review_table(shown):
    fbd = store.files_by_date()
    rows = []
    for i in shown:
        status = ('⛔' if i['held'] or i['check'] == 'scd' else '⚠️')
        for field, since, old, new in issues.comparison(i, fbd):
            rows.append({'Patient': i['patient_id'], 'Date': i['date'],
                         'Issue': f'{status} {issues.issue_label(i["rule"])}', 'Field': field,
                         'Last trusted': since, 'Trusted value': old, 'Incoming': new})
    # st.table wraps long text in its cells; st.dataframe would cut it off.
    ui.show(rows)
    note = ('⛔ held (or kept out of coverage history) · ⚠️ released, check only · *Last trusted*: date of the record '
            'the incoming row was compared with.')
    if any(r['Last trusted'] == issues.NO_TRUSTED for r in rows):
        note += (f' *{issues.NO_TRUSTED}*: this check looked at the row on its own (or the patient is new), so there '
                 'was no earlier trusted record to compare with.')
    st.caption(note)


# Explanation, flag history and fix actions for one issue picked from the table (the only one when a patient
# has a single issue). The actions are the same ones each issue card had.
def fix_panel(mine, tracked, edited):
    if not mine:
        return
    names = {n: f'{i["patient_id"]} · {i["date"]} · {issues.issue_label(i["rule"])}' for n, i in mine}
    if st.session_state.get('issue_fix') not in names:
        st.session_state.pop('issue_fix', None)
    st.markdown('**Fix an issue**')
    n = st.selectbox('Issue', list(names), format_func=names.get, key='issue_fix', label_visibility='collapsed')
    i = dict(mine)[n]
    with st.container(border=True):
        badge = ('⛔ Kept out of coverage history' if i['check'] == 'scd' else
                 f'⛔ Row held' + (f' ({i["held_copies"]} copies)' if i['held_copies'] > 1 else '')
                 if i['held'] else '⚠️ Released — check only')
        st.markdown(f'**{i["patient_id"]} · {i["date"]}** · {badge} · `{i["rule"]}`'
                    + (f' · {i["file"]}' if i['file'] else ''))
        f = tracked.get(flags.key(i['patient_id'], i['date'], i['rule']))
        if f:
            st.caption(f'🕒 First flagged {str(f["first_flagged_at"])[:16]} · '
                       + (f'reopened {str(f["opened_at"])[:16]} · ' if f['opened_at'] != f['first_flagged_at'] else '')
                       + 'open for ' + flags.open_for_text(f['opened_at']))
        saved = edited.get(i['date'])
        if saved is not None:
            st.info(f'✏️ {i["file"] or "This day"} was changed at {str(saved)[:16]}, after this run. The issue stays '
                    'listed until the pipeline checks the day again; if the change fixed it, the flag is then resolved.')
            if (auth.can('pipeline.run') or auth.can('daily.edit')) and st.button('Check it again now', key=f'recheck_{n}',
                                                                                type='primary'):
                start_checks(f'Checking {i["file"]} again')
                st.rerun()
        st.markdown(i['explanation'])
        st.markdown(f'**To correct:** {i["correction"]}')
        if i['values']:
            st.caption('Values in the held row: ' + ' · '.join(
                f'{k} {v or "(blank)"}' for k, v in i['values'][0].items()))
        if i['rule'] == 're-added' and i['patient_id'] != 'whole day':
            readmission_check(i, n)
        if i['held'] and i['rule'] in store.daily_inputs.ACCEPTABLE_RULES and i['patient_id'] != 'whole day':
            accept_check(i, n)
        if auth.can('daily.edit') and i['rule'] == 'duplicate_patient_id' and i['file'] and store.has_day(i['file']):
            duplicate_panel(i)
            with st.expander('Choose the copies yourself'):
                duplicate_fixer(i['file'], i['patient_id'], f'dupfix_{n}_{i["file"]}')
        if i['rule'] == 'coverage_unverified' and auth.can('forms.attach') and \
                (CTX['cases'][CTX['cases']['status'] == 'form_needed']['patient_id'] == i['patient_id']).any() and \
                st.button('Add the insurance form', key=f'addform_{n}', type='primary'):
            open_page('cases', cases_tab='1 · Submit a form', form_patient=i['patient_id'])
        if f'edit:{i["file"]}' in typed():            # unsaved changes to this day: show them straight away
            st.session_state.setdefault(f'issue_edit_{n}', True)
        if auth.can('daily.edit') and i['file'] and store.has_day(i['file']) and \
                st.toggle(f'Edit {i["file"]}', key=f'issue_edit_{n}'):
            pid, rule = i['patient_id'], i['rule']
            label = issues.issue_label(rule) + (' · re-check pending' if saved is not None else '')
            day_editor(i['file'], f'issuefix_{n}_{i["file"]}', source=f'issue fixed in app ({rule})',
                       mark=lambda row: label if row.get('patient_id') == pid else '',
                       only=pid if pid != 'whole day' else None)
            st.caption('Saving checks the row again by itself. If it passes, it goes through and leaves this list.')


def run_events(run):
    if 'patient_events' in run:
        return run['patient_events']
    st.caption('This run is older than the patient-event view, so events are built from the released gold.')
    return events.build(run)


# What a validation issue is about, from its rule name (possible_patient_id_mixup is about sex and birth date).
ISSUE_FIELDS = ['Sex', 'Birth date', 'Coverage', 'Region', 'Facility', 'Admission type', 'Patient ID', 'Other']
_FIELD_WORDS = [('sex', 'Sex'), ('birth', 'Birth date'), ('coverage', 'Coverage'), ('region', 'Region'),
                ('facility', 'Facility'), ('admission', 'Admission type'), ('duplicate', 'Patient ID')]


# changes.build()'s field names as the same labels, so one Change type filter covers changes and issues.
CHANGE_TYPE = {'coverage_type': 'Coverage', 'region': 'Region', 'facility_id': 'Facility',
               'admission_type': 'Admission type', 'sex': 'Sex', 'birth_date': 'Birth date'}


def issue_fields(rule):
    r = str(rule).lower()
    if 'mixup' in r:
        return ['Sex', 'Birth date']
    return [label for word, label in _FIELD_WORDS if word in r] or ['Other']


# Genuine validation issues only; normal patient movements are shown per date under What changed. The raw audit
# records stay available, unchanged, at the bottom.
def audit_tab(run):
    evs = run_events(run)
    medallion, scd = run['audit'].get('medallion', []), run['audit'].get('scd', [])
    gate = next((a for a in medallion if a.get('rule') == 'RELEASE_GATE'), None)
    if gate:
        st.markdown(f'**Medallion release gate:** {STATUS_ICON.get(gate["status"], "")} {gate["status"]}')
    movements, scd_issues = events.split_audit(scd, evs)
    found = [{'source': 'Medallion', 'patient_id': '', 'date': '', 'rule': a['rule'], 'detail': a['detail']}
             for a in medallion if a.get('stage') == 'VALIDATION']
    found += [{'source': 'SCD', 'patient_id': a['record_key'], 'date': events.file_date(a['dataset']),
               'rule': a['rule'], 'detail': issues.short_paths(a['detail'])} for a in scd_issues]
    issues_df = pd.DataFrame(found, columns=['source', 'patient_id', 'date', 'rule', 'detail'])
    # Every value change over the stored days, held rows included (a held sex change is still a change to audit).
    p = CTX['period']
    issues_df = p.rows(issues_df, 'date')
    changed = changes.build(run, trusted_only=False, period=p)
    changed['type'] = changed['field'].map(CHANGE_TYPE).fillna('Other')

    # One set of filters for both lists below: what kind of change, whose, and when.
    types = [f for f in ISSUE_FIELDS if f in set(changed['type'])
             or issues_df['rule'].map(lambda r: f in issue_fields(r)).any()]
    picked = st.pills('Change type', types, selection_mode='multi', key='audit_type',
                      help='Show only changes and issues of these types, e.g. Coverage or Sex. Pick none to show all.')
    c = st.columns(2)
    patients = sorted({p for p in list(changed['patient_id']) + list(issues_df['patient_id']) if p})
    dates = sorted({d for d in list(changed['changed_on']) + list(issues_df['date']) if d}, reverse=True)
    for k, options in (('audit_patient', patients), ('audit_date', dates)):      # gone from the list in a new period
        if st.session_state.get(k) not in options:
            st.session_state.pop(k, None)
    pid = c[0].selectbox('Patient', ['All patients'] + patients, key='audit_patient')
    date = c[1].selectbox('Date', ['All dates'] + dates, key='audit_date')

    st.markdown('**Patient changes**')
    shown = changed[changed['type'].map(lambda t: not picked or t in picked)]
    if pid != 'All patients':
        shown = shown[shown['patient_id'] == pid]
    if date != 'All dates':
        shown = shown[shown['changed_on'] == date]
    if len(changed):
        st.caption(f'Showing {len(shown)} of {len(changed)} change(s): every time a patient\'s value differed from their '
                   'previous row, across a discharge and readmission too. *Held* rows were kept out of bronze and gold.')
        ui.show(pd.DataFrame({
            'Patient': shown['patient_id'], 'Change type': shown['type'], 'Old value': shown['old_value'],
            'New value': shown['new_value'], 'Old value last seen': shown['old_value_last_seen'],
            'Changed on': shown['changed_on'],
            'Row': shown['row_status'].map({'checked': 'Released', 'held': 'Held'}).fillna(shown['row_status'])}),
            hide_index=True, width='stretch')
    else:
        st.caption(f'No patient values changed {p.text}.')

    st.markdown('**Validation issues**')
    if len(issues_df):
        df = issues_df.copy()
        df.insert(3, 'issue about', df['rule'].map(lambda r: ', '.join(issue_fields(r))))
        df.insert(5, 'what it means', df['rule'].map(lambda r: pipeline.explain(r)[0]))
        source = st.selectbox('Check', ['All checks'] + sorted(df['source'].unique()), key='audit_source',
                              help='Medallion: the release checks. SCD: the coverage-history checks.')
        shown = df[df['rule'].map(lambda r: not picked or bool(set(picked) & set(issue_fields(r))))]
        if pid != 'All patients':
            shown = shown[shown['patient_id'] == pid]
        if date != 'All dates':
            shown = shown[shown['date'] == date]
        if source != 'All checks':
            shown = shown[shown['source'] == source]
        st.caption(f'Showing {len(shown)} of {len(df)} issue(s).')
        ui.show(shown, hide_index=True, width='stretch')
        st.caption('Intake\'s held rows are explained one by one on *Rows to review*.')
    else:
        st.success('No validation issues in the audit trail.' if not found else f'No validation issues {p.text}.')
    if movements:
        st.caption(f'{len(movements)} patient(s) were not in every day file. That is normal between stays, not a data '
                   'problem; pick a date under *What changed* to see who moved that day.')
    with st.expander('Underlying audit records (unchanged)'):
        st.markdown('**Medallion audit trail** (`data/gold/audit_trail.csv`, validation + release gate)')
        table(medallion, 'rule')
        st.markdown('**SCD audit trail** (written by `coverage_history.py` before medallion overwrites the file)')
        table(scd, 'rule')


# Short text for one event in the change column of the day's data.
def change_text(e):
    if e['event'] in ('Coverage changed', 'Region changed'):
        return f'{e["event"]}: {e["previous"]} → {e["new"]}'
    if e['event'] == 'Transferred':
        return f'Transferred: {e["previous"]} → {e["new"]}'
    if e['event'] == 'Discharged':
        return f'Discharged (last day in hospital {e["date"]})'
    return e['event']


# One day (picked on Daily patients), or every day from start to date (Summary): first the patients with a change that day (admitted, readmitted,
# transferred, coverage / region changed, discharged, or a held row), then all of that day's rows. A
# discharge is dated the last day in hospital, so it shows on the next day, the first one the patient
# is missing from, as a row with their last values. Rows sit on their extract_date (the day they
# describe); run_date shows when each was entered.
def day_changes(run, date, start=None):
    start = start or date
    span, when = start != date, f'on {date}' if start == date else f'from {start} to {date}'
    evs = run_events(run)
    days = snapshot.available_dates()
    if not days:
        st.caption('No days yet.')
        return
    stored = [d for d in days if start <= d <= date]
    day_evs, change = [], {}
    for e in evs:
        d = e['date']
        if e['event'] == 'Discharged':
            d = next((x for x in days if x > d), None)
        if d and start <= d <= date:
            day_evs.append((d, e))
            change.setdefault((d, e['patient_id']), []).append(change_text(e))
    held = {(r['batch_date'], r['patient_id']): r['reason'] for r in run['review'].get('held_rows', [])}

    def with_change(rows, on):
        data = rows[[c for c in ENTERED_COLUMNS + ['run_date'] if c in rows.columns]].copy()
        data.insert(0, 'change', ['; '.join(change.get((day, p), []) + ([f'⛔ Held: {snapshot.label(held[(d, p)])}']
                                                                    if (d, p) in held else []))
                                  for day, d, p in zip(on, rows['batch_date'], rows['patient_id'].fillna(''))])
        if span:
            data.insert(0, 'date', list(on))
        return data

    rows = store.day_rows(start, date)
    gone = [(d, e) for d, e in day_evs if e['event'] == 'Discharged']
    left = []
    if gone:
        left_on = [e['date'] for _, e in gone]
        last_rows = store.day_rows(min(left_on), max(left_on)).drop_duplicates(['patient_id', 'batch_date'], keep='last')
        # The discharge is only known from the next day's file (the patient is missing from it), so the row is dated
        # that day and entered when that day's data was. The other values are the patient's last ones.
        for d, e in gone:
            mine = last_rows[(last_rows['patient_id'] == e['patient_id']) & (last_rows['batch_date'] == e['date'])].copy()
            entered = rows.loc[rows['batch_date'] == d, 'run_date'].replace('', pd.NA).dropna() \
                if 'run_date' in rows else pd.Series(dtype=str)
            mine['extract_date'], mine['run_date'] = d, entered.max() if len(entered) else d
            left.append(with_change(mine, [d] * len(mine)))
    today = with_change(rows, rows['batch_date']) if len(rows) else pd.DataFrame()
    parts = [x[x['change'] != ''] for x in (today, *left) if len(x)]
    changed = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()
    if span and len(changed):
        changed = changed.sort_values('date', kind='stable')

    st.markdown(f'**Changes {when}** — ' + (f'{len(changed)} change(s), ' if span else '')
                + f'{changed["patient_id"].nunique() if len(changed) else 0} patient(s)')
    if not stored:
        st.caption(f'There is no day file {"for" if not span else ""} {date if not span else when}.')
    elif len(changed):
        ui.show(changed, hide_index=True, width='stretch')
    elif evs:
        st.caption(f'No admissions, discharges, transfers, coverage or region changes, or held rows {when}.')
    else:
        st.caption('No patient events in this run (bronze was not rebuilt).')

    if stored:
        st.markdown(f'**All data {when}** — ' + (f'{len(today)} daily row(s), ' if span else '')
                    + f'{today["patient_id"].nunique() if span and len(today) else len(today)} patient(s) in hospital')
        ui.show(today, hide_index=True, width='stretch')
        if gone and not span:
            st.caption(f'{", ".join(e["patient_id"] for _, e in gone)} left hospital the day before, so not in this day\'s data '
                       '(their last row is under Changes).')


def latest_run_or_note():
    run = store.latest_run()
    if not run:
        st.info('No pipeline run yet. Run it from **Gates & pipeline run**.')
    return run


def page_issues():
    run = latest_run_or_note()
    if run:
        if auth.can('run.status'):
            run_status(run)
        rows_to_review(run)
    unconfirmed_discharges()
    duplicate_review()
    core_reviews()


def page_audit():
    run = latest_run_or_note()
    if run:
        audit_tab(run)


def page_report():
    run = latest_run_or_note()
    if run:
        change_report(run)


# The latest run's release status as one line with a pill, its counts, and the details under More information.
def run_status(run):
    status = run['status']
    kind, what = ui.RUN_PILL.get(status, ('off', ''))
    finished = str(run['finished_at']).replace('T', ' ')[:16]
    held = pipeline.held_count(run['review']['held_rows'])
    short = {'GREEN': 'Every row passed: gold rows were written and released.',
             'YELLOW': (f'{held} row(s) held for review: gold was released with the rows that passed. Fix the held rows '
                        'below to get to GREEN.' if held else
                        'Only MEDIUM issues: gold rows were built and released. Check the rows below.'),
             'RED': ('Every row was held, so there is nothing to release. Fix the rows below and the pipeline runs again.'
                     if run.get('gold', {}).get('release_status') != 'RED' else
                     'A HIGH issue held gold back: no gold rows were written. Fix the rows below and the pipeline runs again.'),
             }.get(status, f'{run.get("stopped_at") or "A step"} did not succeed, so gold was not rebuilt.')
    with st.container(border=True, key='card_runstatus'):
        st.html(f'<div class="pp-row">{ui.pill(kind, f"Last run: {status}, {what}")}'
                f'<span class="pp-muted pp-small">{escape(run["run_id"])} · finished {finished}</span></div>'
                f'<p style="margin:8px 0 0">{escape(short)}</p>')
        intake, gold = run.get('intake', {}), run.get('gold', {})
        c = st.columns(4)
        c[0].metric('Run status', status)
        c[1].metric('Rows held', held)
        c[2].metric('Gold rows', gold.get('gold_rows', '—'))
        c[3].metric('Gold release gate', gold.get('release_status', '—'),
                    help='Medallion\'s own check on the rows that reached gold. Intake (held rows): '
                         + intake.get('release_status', '—') + '.')
        with st.expander('More information'):
            run_status_details(run)


def run_status_details(run):
    status = run['status']
    head = f'{STATUS_ICON[status]} **{status}** · {run["run_id"]} · finished {run["finished_at"]}'
    if status == 'GREEN':
        st.markdown(head + '\n\nEvery row passed and the medallion release gate passed. Gold rows were written and **released** to the database. '
                    'Any changes compared with the previous run are listed under *What changed* on Daily patients.')
    elif status == 'YELLOW':
        st.markdown(head + '\n\nSome rows were held, or there are MEDIUM issues. Gold rows were built from the rows that '
                    'passed and **released**. Review the rows below.'
                    + (f'\n\nThese extra steps failed (gold itself is fine): **{", ".join(run["failed"])}** — see their '
                       'logs on **Run logs & file changes**.' if run.get('failed') else ''))
    elif status == 'RED':
        st.markdown(head + '\n\nEvery row was held, or the medallion release gate found a HIGH issue, so **nothing was released**: '
                    'the last GREEN/YELLOW release stays in the database. The review queue, audit trail and rows to review below are from this run. Fix the source and run again.')
    else:
        st.markdown(head + f'\n\n**{run["stopped_at"]}** did not succeed, so gold was not rebuilt and nothing was released. '
                    'Every step that didn\'t depend on it still ran: its results are below and each step\'s log is on '
                    '**Run logs & file changes**.'
                    + (f'\n\nFailed: {", ".join(run.get("failed", []))}.' if run.get('failed') else '')
                    + (f' Skipped: {", ".join(run.get("skipped", []))}.' if run.get('skipped') else ''))
    st.markdown('**What RED / YELLOW / GREEN mean**\n\n'
                '- ⛔ **RED** — every row was held, or the medallion release gate found a HIGH issue. Nothing is '
                'released; review and fix.\n'
                '- ⚠️ **YELLOW** — some rows were held (identity change, duplicate, bad value…), or there are MEDIUM issues '
                '(re-admitted next day, facility missingness drift). Gold is built and released from the rows that '
                'passed; the held rows wait under *Rows to review*.\n'
                '- ✅ **GREEN** — every row passed and nothing needs review.\n'
                '- **Gold release gate** is the medallion check alone (`data/gold/release_summary.json`): it decides '
                'whether gold rows are written. Held rows are already kept out of bronze, so they make the run YELLOW '
                'without stopping gold.')
    held = run['review']['held_rows']
    if held:
        st.markdown(f'{pipeline.held_count(held)} row(s) from the day files were held and kept out of bronze; '
                    'resolve them under *Rows to review* below.')


# Every change to each patient's values over every stored day, with when it happened (during a stay or after a
# readmission) and how many times that field changed, in one table that is both shown and downloaded as CSV
# (built in memory; nothing is written). changes.report_table() sets the columns.
def change_report(run):
    st.markdown('Every time a patient\'s values changed in the chosen dates, one row per change. A change is a '
                'value that differs from the patient\'s previous row. **After readmission**: the patient was discharged '
                'and came back between the two rows (**Discharged on** is their last day in hospital, **Readmitted on** '
                'the day they came back). **During the same stay**: they were in hospital every day in between.')
    c1, c2 = st.columns([3, 2])
    # The Insurance Verifier sees coverage only, on screen and in the download (both use this table).
    if auth.can('report.all'):
        fields = c1.multiselect('Fields', changes.FIELDS, default=changes.FIELDS, key='chg_fields',
                                format_func=changes.LABELS.get) or changes.FIELDS
    else:
        auth.require('report.coverage')
        fields = ['coverage_type']
        c1.info(f'Coverage type changes only ({auth.role_label()}).')
    trusted = not c2.toggle('Include held rows and days not checked yet', key='chg_all',
                            help='Off: only rows the latest run checked and released are compared, so a held (wrong) '
                                 'value doesn\'t count as a change and a change back.')
    everyone = auth.can('report.all') and c2.toggle('Show patients with no changes', key='chg_everyone')
    df = changes.build(run, fields, trusted, everyone, period=CTX['period'])
    found = df[df['field'] != '']
    m = st.columns(len(fields))
    for col, f in zip(m, fields):
        n = int((found['field'] == f).sum())
        col.metric(changes.LABELS[f], n,
                   help=f'{n} change(s) for {found.loc[found["field"] == f, "patient_id"].nunique()} patient(s)')
    if df.empty:
        st.caption(f'No changes in these fields {CTX["period"].text}.')
        return
    if st.session_state.get('chg_patient') not in set(df['patient_id']):
        st.session_state.pop('chg_patient', None)
    pick = st.selectbox('Patient', ['All patients'] + sorted(df['patient_id'].unique()), key='chg_patient')
    shown = changes.report_table(df if pick == 'All patients' else df[df['patient_id'] == pick])
    help_ = {'Old value last seen': 'Last day with the old value', 'New value first seen': 'First day with the new value',
             'When it changed': 'After readmission: discharged and readmitted between the two rows. '
                                'During the same stay: in hospital every day in between.',
             'Discharged on': 'Last day in hospital before leaving (as discharge_date in admissions)',
             'Readmitted on': 'First day back in hospital (as admit_date of the next stay)',
             'Times this field changed': 'How many times this field changed for this patient'}
    ui.show(shown, hide_index=True, width='stretch',
                 column_config={c: st.column_config.Column(c, help=h) for c, h in help_.items()})
    st.download_button('Download change report (CSV)', shown.to_csv(index=False).encode('utf-8-sig'),
                       file_name=f'change_report_{run["run_id"]}{"" if pick == "All patients" else "_" + pick}.csv',
                       mime='text/csv', key='chg_dl')
    st.caption(('Only rows the latest run checked and released are compared.' if trusted else
                'Held rows and days not checked yet are compared too.')
               + ' A held row still counts as a day in hospital for the discharge and readmission dates. Sex and '
               'birth date changes are usually held as errors, so they mostly show with the toggle on.')


def _form_list(forms, key):
    for f in forms.itertuples():
        c = st.columns([4, 1])
        c[0].markdown(f'📄 **{f.file_name}** · {f.patient_id}: {f.old_value} → {f.new_value} on {f.changed_on} · '
                      f'uploaded {str(f.uploaded_at)[:16]} · {f.size_bytes / 1024:.0f} KB'
                      + (f'  \n_{f.note}_' if f.note else ''))
        if auth.can('forms.open'):
            c[1].download_button('Open PDF', coverage_forms.pdf(f.case_id), file_name=f.file_name, mime='application/pdf',
                                 key=f'{key}_{f.case_id}')


# Attach a completed Health Insurance Change Form (PDF) to one coverage change, and open stored forms. The
# upload is only stored with the change: nothing in the daily data, coverage history or outputs changes,
# and the pipeline doesn't run.
# Values on the form that come from the patient's record and are locked: facility, date of birth, patient ID,
# and previous and new coverage. row: the patient's values when the day isn't saved yet; otherwise their stored
# row on the day of the change. Fields with no value in the record are left out.
def record_values(change, row=None):
    pid = change['patient_id']
    if row is None:
        row = store.day_rows(change['changed_on'], change['changed_on'])
        row = row[row['patient_id'] == pid]
        row = row.iloc[0].to_dict() if len(row) else {}
    names = pipeline.read_csv('data/bronze/facilities.csv')
    names = dict(zip(names['facility_id'], names['facility_name'])) if 'facility_name' in names else {}
    as_day = lambda v: (lambda t: None if pd.isna(t) else t.date())(pd.to_datetime(v, format='%Y-%m-%d', errors='coerce'))
    rec = {'hospital': names.get(row.get('facility_id'), row.get('facility_id')), 'patient_dob': as_day(row.get('birth_date')),
           'patient_id': pid, 'old_type': change['old_value'], 'new_type': change['new_value']}
    return {k: v for k, v in rec.items() if v not in (None, '')}


FIELD_LABELS = {f: lbl for fields in fill_coverage_pdf.SECTIONS.values() for f, lbl, _ in fields}


# Prefilled values that the form doesn't keep: ['Date of birth: the record says ..., the form says ...'].
# given holds the form's values (dates, or MM/DD/YYYY text as read from a PDF).
def record_mismatches(record, given):
    out = []
    for f, want in record.items():
        a, b = fill_coverage_pdf.as_form_date(want).strip(), fill_coverage_pdf.as_form_date(given.get(f)).strip()
        if a.lower() != b.lower():
            out.append(f'{FIELD_LABELS.get(f, f)}: the record says **{a}**, the form says **{b or "(blank)"}**')
    return out


# The new coverage can't overlap the previous one: it has to start after the previous coverage's end date (when
# the form gives one) and after the last day the roster shows the patient on the previous coverage (before the
# change). new_start / old_end: dates, or MM/DD/YYYY text as read from a PDF. Returns the problems found.
def date_problems(change, new_start, old_end):
    day = lambda v: v if isinstance(v, date_type) else (lambda t: None if pd.isna(t) else t.date())(
        pd.to_datetime(str(v or '').strip() or None, format='%m/%d/%Y', errors='coerce'))
    start, end, out = day(new_start), day(old_end), []
    if start is None:
        return ['Enter the new coverage effective date.']
    fmt = fill_coverage_pdf.as_form_date
    if end and start <= end:
        out.append(f'The new coverage starts on **{fmt(start)}**, but the previous coverage ends on **{fmt(end)}**: they '
                   'overlap. The new coverage has to start after the previous coverage ends.')
    last = store.query('SELECT max(batch_date) AS d FROM stored_rows WHERE patient_id = ? AND trim(coverage_type) = ? '
                       'AND batch_date < ? AND batch_date <> \'MISSING\'',
                       [change['patient_id'], change['old_value'], change['changed_on']])['d'].iloc[0]
    if last and not pd.isna(last) and start <= pd.Timestamp(last).date():
        out.append(f'The roster shows {change["patient_id"]} on **{change["old_value"]}** until **{fmt(pd.Timestamp(last).date())}**, '
                   'so the new coverage can\'t start on or before that day.')
    return out


# When the policyholder is the patient ("Self"), their date of birth has to be the patient's.
def holder_problems(values):
    rel = str(values.get('relationship') or '').strip().lower()
    a, b = fill_coverage_pdf.as_form_date(values.get('patient_dob')), fill_coverage_pdf.as_form_date(values.get('holder_dob'))
    if rel == 'self' and b.strip() and a.strip() != b.strip():
        return [f'The policyholder is the patient ("Self"), so their date of birth has to be the patient\'s '
                f'(**{a}**), not **{b}**. Fix it, or change the relationship.']
    return []


# An uploaded form must keep the record's values too. A PDF without the template's fields (a scan) can't be
# read, so it is accepted with a warning. Returns False (after showing why) when it can't be used.
def upload_ok(change, data, row=None):
    if not data.lstrip()[:5] == b'%PDF-':
        st.error('That file is not a PDF.')
        return False
    try:
        given = fill_coverage_pdf.read(data)
    except Exception:
        given = {}
    if not set(given) & set(FIELD_LABELS):
        st.warning('This PDF has no fillable fields (a scan?), so its values could not be checked against the record. '
                   'The Insurance Verifier will check it.')
        return True
    bad = (record_mismatches(record_values(change, row), given) + date_problems(change, given.get('new_start'), given.get('old_end'))
           + holder_problems(given))
    if bad:
        st.error('This form can\'t be used: it doesn\'t match the patient record (values that come from the record '
                 'can\'t be changed), or its dates overlap the previous coverage.\n\n' + '\n'.join(f'- {m}' for m in bad)
                 + '\n\nCorrect the form, or if the record is wrong, correct it on **Daily patients** first.')
        return False
    return True


# The Health Insurance Change Form as inputs, section by section like the PDF. Values the patient's record holds
# (record_values) are prefilled and marked 🔒: changing one stops the form from being submitted, with an error
# saying which. Section 5 is never shown: the Insurance Verifier completes it by deciding the case on Insurance
# changes. Returns (file name, PDF bytes, note, 'filled') once submitted with the patient's full name (the only
# required field the record can't fill); else None.
def form_inputs(change, key, label, row=None):
    pid = change['patient_id']
    record = record_values(change, row)
    today = pd.Timestamp.now().date()
    # The effective date starts as the day the new coverage first appears in the roster, but isn't locked: the
    # insurer's date can differ.
    # The policyholder is the patient ("Self") until someone says otherwise, so their date of birth starts as the
    # patient's; it isn't locked, since the policyholder can be someone else (a parent, a spouse).
    prefill = {**record, 'submitted': today, 'relationship': 'Self', 'signed_date': today,
               'new_start': pd.to_datetime(change['changed_on'], format='%Y-%m-%d', errors='coerce').date(),
               'holder_dob': record.get('patient_dob')}
    locked = '🔒 From the patient record; it can\'t be changed here. If it is wrong, correct the record on Daily patients.'
    st.caption('Fields marked 🔒 come from the patient record and can\'t be changed. Complete the rest. Dates are '
               'MM/DD/YYYY, as on the paper form.')
    with st.form(f'change_form_{key}'):
        values, docs = {}, set()
        for section, fields in fill_coverage_pdf.SECTIONS.items():
            if section.startswith('5.'):
                st.caption('Section 5 (hospital use only) is completed by the Insurance Verifier.')
                continue
            st.markdown(f'**{section}**')
            if section.startswith('4.'):
                c = st.columns(3)
                docs = {f for col, (f, lbl) in zip(c, fill_coverage_pdf.DOCUMENTS.items())
                        if col.checkbox(lbl, key=f'cf_{key}_{f}')}
                st.caption('I confirm that the information provided is accurate to the best of my knowledge. I request '
                           'that the hospital update my insurance record using these details and the supporting documents.')
            cols = st.columns(3)
            for n, (f, lbl, kind) in enumerate(fields):
                col = cols[n % 3]
                shown, tip = (f'{lbl} 🔒', locked) if f in record else (lbl, None)
                if kind == 'date':
                    values[f] = col.date_input(shown, value=prefill.get(f), format='MM/DD/YYYY', key=f'cf_{key}_{f}',
                                               min_value=pd.Timestamp('1900-01-01').date(),
                                               max_value=pd.Timestamp('2100-12-31').date(), help=tip)
                else:
                    values[f] = col.text_input(shown, value=str(prefill.get(f, '')), key=f'cf_{key}_{f}', help=tip,
                                               placeholder='required' if f == 'patient_name' else '')
        note = st.text_input('Note for the app (optional, not on the form)', key=f'cf_{key}_note')
        done = st.form_submit_button(label, type='primary')
    if not done:
        return None
    bad = record_mismatches(record, values)
    if bad:
        st.error('The form wasn\'t submitted: values marked 🔒 come from the patient record and can\'t be changed.\n\n'
                 + '\n'.join(f'- {m}' for m in bad)
                 + '\n\nPut them back, or if the record is wrong, correct it on **Daily patients** first.')
        return None
    overlap = date_problems(change, values.get('new_start'), values.get('old_end'))
    if overlap:
        st.error('The form wasn\'t submitted: the dates overlap the previous coverage.\n\n'
                 + '\n'.join(f'- {m}' for m in overlap))
        return None
    holder = holder_problems(values)
    if holder:
        st.error('The form wasn\'t submitted.\n\n' + '\n'.join(f'- {m}' for m in holder))
        return None
    if not (values['patient_name'] or '').strip():
        st.error('Enter the patient\'s full name.')
        return None
    data = fill_coverage_pdf.fill(values, docs)
    name = (f'{pid}_{change["old_value"]}_to_{change["new_value"]}_{change["changed_on"]}_filled_'
            f'{pd.Timestamp.now():%Y%m%d_%H%M%S}.pdf')
    return name, data, 'Filled in the app' + (f': {note.strip()}' if note.strip() else ''), 'filled'


# Fill out a form for a change already in the data (Coverage forms tab): it is stored with the change and sent
# to the Insurance Verifier as a case. The coverage record is not changed.
def fill_change_form(change, key):
    got = form_inputs(change, key, 'Create the form and send it to the Insurance Verifier')
    if got:
        auth.require('forms.attach')
        attach_and_submit(change, *got)


def attach_and_submit(change, name, data, note, source):
    try:
        form = coverage_forms.check(change, name, data, note, source)
    except ValueError as e:
        st.error(str(e))
        return
    case_id = coverage_cases.submit(change, form, auth.user())
    flash(f'Attached {name} to {change["patient_id"]}: {change["old_value"]} → {change["new_value"]} on '
          f'{change["changed_on"]} and sent it to the Insurance Verifier ({case_id}). The coverage record was not changed.')
    st.rerun()


def coverage_form_upload(run):
    st.markdown('Fill out a **Health Insurance Change Form** here, or upload a completed one (PDF), for the coverage '
                'change it is about, so it can be opened later for manual review. Adding a form **does not change the '
                'coverage record**.')
    found = coverage_forms.coverage_changes(run)
    forms = coverage_forms.all_forms()
    attached = forms.groupby(coverage_forms.KEY).size().to_dict() if len(forms) else {}
    if found.empty:
        st.info('No patient has a coverage change in the stored days, so there is nothing to attach a form to.')
    else:
        shown = CTX['period'].rows(found, 'changed_on')
    if len(found) and shown.empty:
        st.info(f'No coverage changed {CTX["period"].text}. Pick other dates at the top of the page.')
    elif len(found):
        if st.session_state.get('form_patient') not in set(shown['patient_id']):
            st.session_state.pop('form_patient', None)
        pid = st.selectbox('Patient', sorted(shown['patient_id'].unique()), key='form_patient',
                           format_func=lambda p: f'{p} · {int((shown["patient_id"] == p).sum())} coverage change(s)')
        # Numbered before the period is applied, so a half-filled form (keyed by number) stays with its own change.
        mine = CTX['period'].rows(found[found['patient_id'] == pid].reset_index(drop=True), 'changed_on')

        def describe(i):
            c = mine.loc[i]
            away = f' · discharged {c.discharged_on}, readmitted {c.readmitted_on}' if c.discharged_on else ''
            n = attached.get(coverage_forms.change_key(c), 0)
            return (f'{c.old_value} → {c.new_value} · changed on {c.changed_on} (last {c.old_value} {c.old_value_last_seen}){away}'
                    + (f' · {c.row_status}' if c.row_status != 'checked' else '') + (' · 📄 form attached' if n else ''))
        i = st.radio('Coverage change this form is for', list(mine.index), format_func=describe, key=f'form_change_{pid}')
        change = mine.loc[i]
        ui.show(pd.DataFrame([{'patient': pid, 'old coverage': change.old_value, 'new coverage': change.new_value,
                                    'last day with old coverage': change.old_value_last_seen,
                                    'date of change': change.changed_on, 'row status': change.row_status}]),
                     hide_index=True, width='stretch')
        key = f'{pid}_{i}'
        how = st.radio('Add a form', ['Fill out the form here', 'Upload a completed PDF'], horizontal=True,
                       key=f'form_how_{key}') if auth.can('forms.attach') else None
        if how is None:
            pass
        elif how == 'Fill out the form here':
            fill_change_form(change, key)
        else:
            up = st.file_uploader('Completed form (PDF)', type=['pdf'], key=f'form_file_{key}')
            note = st.text_input('Note (optional)', key=f'form_note_{key}', placeholder='e.g. received at front desk')
            if st.button('Attach form to this change', type='primary', disabled=up is None, key=f'form_go_{key}'):
                auth.require('forms.attach')
                if upload_ok(change, up.getvalue()):
                    st.session_state.pop(f'form_note_{key}', None)
                    attach_and_submit(change, up.name, up.getvalue(), note, 'uploaded')
        here = forms[[coverage_forms.change_key(f) == coverage_forms.change_key(change) for _, f in forms.iterrows()]] \
            if len(forms) else forms
        st.markdown('**Newest form for this change**')
        if here.empty:
            st.caption('none yet')
        _form_list(here, 'form_open')
        if auth.can('cases.verify'):
            st.caption('Verify a form, or send it back with a reason, on **Insurance changes → 2 · Review**.')
    if len(forms) and auth.can('forms.open'):
        st.divider()
        live = {coverage_forms.change_key(c) for _, c in found.iterrows()}
        gone = forms[[coverage_forms.change_key(f) not in live for _, f in forms.iterrows()]]
        with st.expander(f'All forms, the newest of each case ({len(forms)})'):
            ui.show(forms.assign(change_still_in_data=[coverage_forms.change_key(f) in live for _, f in forms.iterrows()]),
                         hide_index=True, width='stretch')
        if len(gone):
            st.warning(f'{len(gone)} form(s) are for a coverage change that is no longer in the daily data (the days '
                       'were edited or archived). They are kept and can still be opened:')
            _form_list(gone, 'form_gone')


def step_result(step):
    if step.get('skipped'):
        return '⏭️ Skipped'
    return '✅ Passed' if step['returncode'] == 0 else '⛔ Failed'


# Every issue the pipeline has flagged since flag tracking started: open ones with how long they have been
# open, resolved ones with when they were flagged, fixed and resolved, and each flag's history.
def flag_tracking():
    df = flags.all_flags()
    sync = flags.last_sync()
    if sync is None:
        st.info('No flags tracked yet. Flags are recorded from the next pipeline run on **Gates & pipeline run**.')
        return
    done = [c for c in str(sync.get('checks_rerun') or '').split(', ') if c]
    st.caption(f'Last compared with run {sync["run_id"]} · '
               + ('re-checked: ' + ' and '.join({'intake': 'intake', 'scd': 'coverage history (SCD)'}[c] for c in done)
                  if done else '⚠️ nothing re-checked: that run changed no flag\'s state'))
    if df.empty:
        st.success('No issue has been flagged since flag tracking started.')
        return
    every, df = len(df), CTX['period'].rows(df, 'batch_date')
    if len(df) < every:
        st.caption(f'{every - len(df)} flag(s) for other dates are not shown.')
    patients = sorted(df['patient_id'].unique())
    if st.session_state.get('flag_patient') not in patients:
        st.session_state.pop('flag_patient', None)
    pick = st.selectbox('Patient', ['All patients'] + patients, key='flag_patient')
    if pick != 'All patients':
        df = df[df['patient_id'] == pick]
    open_, waiting, done_ = (df[df['status'] == s] for s in ('open', 'needs_review', 'resolved'))
    c = st.columns(3)
    c[0].metric('Open', len(open_))
    c[1].metric('Needs review', len(waiting))
    c[2].metric('Resolved', len(done_))
    when = lambda v: '' if v is None or pd.isna(v) else str(v)[:16]
    base = lambda r: {'patient': r.patient_id, 'data date': r.batch_date, 'issue': r.rule,
                      'first flagged': when(r.first_flagged_at)}

    st.markdown('**Open issues** — still raised by the latest run that re-checked them')
    if open_.empty:
        st.caption('none')
    else:
        ui.show(pd.DataFrame([dict(base(r), **{
            'what it means': pipeline.explain(r.rule)[0], 'row held': 'yes' if r.held else 'no',
            'open for': flags.open_for_text(r.opened_at), 'last seen': when(r.last_seen_at)})
            for r in open_.itertuples()]), hide_index=True, width='stretch')

    st.markdown('**Needs review** — no longer raised, but nothing shows they were fixed; still unresolved')
    if waiting.empty:
        st.caption('none')
    else:
        ui.show(pd.DataFrame([dict(base(r), **{'open for': flags.open_for_text(r.opened_at), 'why': r.review_note})
                                   for r in waiting.itertuples()]), hide_index=True, width='stretch')
        if not auth.can('flags.resolve'):
            st.caption(f'Read-only: only an Admin can resolve a flag ({auth.role_label()}).')
        else:
            with st.form('flag_resolve'):
                fid = st.selectbox('Flag', waiting['flag_id'].tolist(), key='flag_resolve_pick')
                note = st.text_input('What did you check? (required)', key='flag_resolve_note')
                if st.form_submit_button('Mark resolved'):
                    auth.require('flags.resolve')
                    try:
                        flags.resolve_manually(fid, note, auth.user()['name'])
                        flash(f'Resolved {fid}.')
                        st.rerun()
                    except ValueError as e:
                        st.error(str(e))

    st.markdown('**Resolved issues**')
    if done_.empty:
        st.caption('none')
    else:
        method = {'correction': 'Correction verified', 'readmission_confirmed': 'Readmission confirmed',
                  'coverage_verified': 'Coverage verified',
                  'manual': 'Resolved by review'}
        ui.show(pd.DataFrame([dict(base(r), **{
            'how': method.get(r.resolution_method, r.resolution_method or ''),
            'correction saved at': when(r.correction_saved_at) or '—',
            'resolution verified at': when(r.verified_at) or '—',
            'resolved at': when(r.resolved_at),
            'open for': flags.open_for_text(r.opened_at, r.resolved_at),
            'details': r.resolution}) for r in done_.itertuples()]), hide_index=True, width='stretch')
    st.caption('**Correction saved at**: when the saved version holding the correction (the first save after the flag was '
               'last seen in which this patient\'s rows took their corrected values) or the readmission confirmation was '
               'saved. It is not necessarily when someone started fixing it. **Resolution verified at**: when the pipeline run '
               'that re-checked every day found the issue gone. **Resolved at** is that run, or the time a person marked a '
               'reviewed flag resolved. "Open for" counts hours up to the resolution (or up to now), rounded to the nearest hour, half an hour up. No deadline is set.')
    with st.expander('Flag history (one row per flag: when it was flagged, and when it was resolved or that it is still open)'):
        reopened = df.set_index('flag_id')['times_reopened'].fillna(0).astype(int)
        label = {'open': 'Still open', 'needs_review': 'Needs review (unresolved)', 'resolved': 'Resolved'}
        method = {'correction': 'Correction verified', 'readmission_confirmed': 'Readmission confirmed',
                  'coverage_verified': 'Coverage verified',
                  'manual': 'Resolved by review'}
        ui.show(pd.DataFrame([{
            'patient': r.patient_id, 'data date': r.batch_date, 'issue': r.rule, 'status': label.get(r.status, r.status),
            'flagged at': when(r.first_flagged_at),
            'resolved at': when(r.resolved_at) if r.status == 'resolved' else '— ' + label[r.status].lower(),
            'how resolved': method.get(r.resolution_method, r.resolution_method or '') if r.status == 'resolved' else '',
            'open for': flags.open_for_text(r.opened_at, r.resolved_at),
            'reopened': int(reopened.get(r.flag_id, 0)),
            'last reopened at': when(r.opened_at) if reopened.get(r.flag_id, 0) else ''}
            for r in df.sort_values('first_flagged_at').itertuples()]), hide_index=True, width='stretch')
        st.caption('**Open for** counts from the last time the flag was opened. A flag resolved and then raised again '
                   'keeps one row: **reopened** says how many times, and **flagged at** stays the first time.')
        if st.toggle('Show every event (raw log)', key='flag_raw_log'):
            ui.show(h, hide_index=True, width='stretch')


# Pipeline steps, run history, ingest log and database queries, for troubleshooting.
# Row and summary-value differences in the output files, for troubleshooting (Admin only).
def file_changes(run):
    ch = run['changes']
    st.markdown(f'**Table-level changes** since the files before {run["run_id"]}')
    if ch.get('not_compared'):
        st.caption('Not compared, because the app had restarted and the earlier files were gone: ' + ', '.join(ch['not_compared']))
    if not ch['tables'] and not ch['values']:
        st.success('Nothing changed compared with the files before this run.')
    for rel, d in ch['tables'].items():
        with st.expander(f'{rel} — +{len(d["added"])} added · −{len(d["removed"])} removed · ~{len(d["changed"])} changed values'):
            for part in ('added', 'removed', 'changed'):
                if d[part]:
                    st.caption(part)
                    ui.show(pd.DataFrame(d[part]), hide_index=True, width='stretch')
    if ch['values']:
        st.markdown('**Summary values that changed**')
        ui.show(pd.DataFrame([dict(file=f, **v) for f, vs in ch['values'].items() for v in vs]),
                     hide_index=True, width='stretch')


def page_runlogs():
    if not latest_run_or_note():
        return
    p = CTX['period']
    run = store.latest_run() if p.everything else store.latest_run(p.first, p.last)
    if not run:
        st.info(f'The pipeline did not run {p.text}. Pick other dates at the top of the page.')
        return
    tabs = st.tabs(['Pipeline steps', 'File changes'])
    with tabs[0]:
        st.caption(f'Latest run in the chosen dates: {run["run_id"]} · {STATUS_ICON.get(run["status"], "")} {run["status"]} · '
                   f'finished {run["finished_at"].replace("T", " ")}')
        ui.show(pd.DataFrame([{'step': s['name'], 'result': step_result(s),
                                    'duration': '—' if s.get('skipped') else f'{s["seconds"]:.2f} s'}
                                   for s in run['steps']]), hide_index=True, width='content')
        short = store.storage_limits.SHORT in run
        if short:
            st.caption(f'The logs and file changes of a run are kept for {store.storage_limits.DAYS_REPORT} days. This one is '
                       'older, so only this summary is left.')
        with st.expander('Detailed logs (for troubleshooting)'):
            for s in [] if short else run['steps']:
                st.markdown(f'**{step_result(s)} · {s["name"]}** — `{s["script"]}`')
                if s.get('skipped'):
                    st.caption(f'Skipped: {s["skipped"]}')
                    continue
                # In a failed step, pull out the lines that say why (bronze self-checks, missing columns).
                if s['returncode'] != 0:
                    for line in (s['stdout'] + s['stderr']).splitlines():
                        if 'CHECK FAILED' in line or 'MISSING' in line:
                            st.error(line)
                st.code((s['stdout'] + ('\n' + s['stderr'] if s['stderr'] else '')).strip() or '(no output)', language=None)
    with tabs[1]:
        if short:
            st.caption('No longer kept for this run.')
        else:
            file_changes(run)


# Flags for the Admin (with resolving) and, read-only, for the Audit Reviewer, with every pipeline run.
def page_flags():
    names = [n for n, perm in [('Flags', 'flags.view'), ('Run history', 'runs.view')] if auth.can(perm)]
    tabs = dict(zip(names, st.tabs(names)))
    if 'Flags' in tabs:
        with tabs['Flags']:
            flag_tracking()
    if 'Run history' in tabs:
        with tabs['Run history']:
            ui.show(CTX['period'].rows(store.runs(), 'started_at'), hide_index=True, width='stretch')


def page_ingest():
    tabs = st.tabs(['Ingest log', 'Day history', 'Core integrity'])
    with tabs[2]:
        st.caption('Checks that nothing bad reached the core tables: one open admission per patient, no overlapping '
                   'stays, daily rows inside their admission, known facilities, and only allowed values.')
        found = core_sync.audit()
        if found is None:
            st.info('The core database isn\'t built yet.')
        elif not found:
            st.success('All checks pass: no bad values or duplicates in the core tables.')
        else:
            for check, rows in found.items():
                st.error(f'{check}: {rows[:10]}')
    with tabs[0]:
        p = CTX['period']      # the log is capped at 200 lines, so a shorter period reads it whole first
        ui.show(p.rows(store.ingest_log(200 if p.everything else 1_000_000), 'logged_at'), hide_index=True, width='stretch')
    with tabs[1]:
        st.caption('Earlier versions of each day, kept whenever a day is replaced, edited or a migration conflict is resolved.')
        ui.show(CTX['period'].rows(store.versions(), 'batch_date'), hide_index=True, width='stretch')


def page_query():
    sql = st.text_area('SQL (read-only)', 'SELECT batch_date, count(*) AS patients, count(DISTINCT facility_id) AS facilities\n'
                       'FROM stored_rows GROUP BY 1 ORDER BY 1', height=110)
    st.caption(f'{store.backend_label()} SQL. Tables: day_files, stored_rows, archived_days, ingest_log, pipeline_runs, '
               'flags, coverage_cases, and gold_* once a run is released.')
    st.caption(f'To keep to the chosen dates, add: `WHERE batch_date BETWEEN \'{CTX["period"].first}\' AND \'{CTX["period"].last}\'`')
    if st.button('Run query'):
        auth.require('admin.tools')
        try:
            # The admin login is public on the demo site, so the database itself refuses anything but one read-only query.
            with store.connect() as con:
                rows = con.read_only(sql)
            ui.show(rows, hide_index=True, width='stretch')
        except store.DbError as e:
            st.error(str(e))


# ---------------------------------------------------------------- ask the data
# Plain questions answered from the core tables (gold only for coverage history, which core doesn't keep). A model
# (ask_ai.py, on Groq or Ollama) turns the question into SQL, which is checked and run read-only. When the model doesn't answer or
# its query fails, the built-in rules (ask_rules.py) answer the questions they know, and say so.
# Two tabs: Ask has the search bar, with the suggested questions in its dropdown, and only the answer to the question
# just asked; History lists every question asked this session (the last 50, newest first), each opening to its answer.
ASK_PILL = {'answer': 'info', 'missing': 'wait', 'cant': 'off'}


def ask_bars(rows, ids):
    top = rows[0][1]
    return '<ul class="ask-bars">' + ''.join(
        f'<li class="{"top" if n == top else ""}"><span class="k">{ask_rules.mono(k) if ids else escape(k)}</span>'
        f'<span class="track"><span class="bar" style="width:{round(n / top * 100)}%"></span></span>'
        f'<span class="n">{n}</span></li>' for k, n in rows) + '</ul>'


# Count by: each patient's current coverage or coverage at admit. Every copy of the same question (on Ask and in
# History) shows the same choice.
def ask_set_by(entry, key):
    v = entry['by'] = st.session_state[key]
    for where in ('now', 'h'):
        st.session_state[f'ask_by_{where}_{entry["id"]}'] = v


# Something to open inside an answer card: an expander on the Ask tab, a toggle in History (a History answer is
# already inside an expander, and expanders can't be nested). Returns a container to draw in, or None when closed.
def ask_opener(label, entry, where, what):
    if where == 'h':
        return st.container() if st.toggle(label, key=f'ask_{what}_h_{entry["id"]}') else None
    return st.expander(label)


def ask_foot(data):
    run = data['run']
    st.caption(f'As of the last released run ({run.get("run_id", "—")}, {run.get("status", "—")}, '
               f'{len(data["adm"])} admissions, {len(data["pat"])} patients)'
               + ('.' if CTX['period'].everything else f', counting only admissions that started {CTX["period"].text}.'))


# One answer card. where: now (the Ask tab) or h (History), so each copy has its own widget keys. The model's answer
# when it has one; else the built-in rules' answer, with why the model didn't answer.
def ask_card(entry, data, where):
    b = entry.get('brain') or {}
    if b.get('status') == 'ok':
        return brain_card(entry, data, where)
    why = {'no_model': f'The model ({b.get("model")}) didn\'t answer', 'bad_reply': 'The model\'s reply had no query',
           'blocked': 'The model\'s query was refused by the safety check',
           'sql_error': 'The model\'s query didn\'t run'}.get(b.get('status'))
    rules_card(entry, data, where, why and f'{why} ({b.get("error", "")[:160]}), so this answer is from the built-in '
                                          'rules.', b.get('sql'))


# The SQL the model wrote, to open inside a card.
def ask_sql(sql, entry, where, label='Show the SQL'):
    if sql and (box := ask_opener(label, entry, where, 'sql')):
        with box:
            st.code(sql, language='sql')


# The model's answer: one number as a big figure, one row as label/value pairs, more rows as a table; what the model
# said the query returns; and the SQL it wrote.
def brain_card(entry, data, where):
    b, rows = entry['brain'], entry['brain']['rows']
    head = (f'<div class="ask-q"><p class="q">{escape(entry["q"])}</p>{ui.pill("info", "Answer from released data")}'
            '</div>' + (f'<p class="ask-read">Read as: {escape(b["explanation"])}</p>' if b['explanation'] else ''))
    source = 'core and gold coverage tables' if 'gold_' in b['sql'].lower() else 'core tables'
    with st.container(border=True, key=f'card_ask_{where}_{entry["id"]}'):
        if rows.empty:
            body = '<p class="ask-ans">No rows match.</p>'
        elif rows.shape[1] <= 4 and len(rows) == 1:
            body = ''.join(f'<div><span class="pp-lbl">{escape(str(c).replace("_", " "))}</span>'
                           f'<div class="ask-fig"><span class="v">{escape(f"{v:g}" if isinstance(v, float) else str(v))}'
                           '</span></div></div>' for c, v in zip(rows.columns, rows.iloc[0]))
        else:
            body = ''
        st.html(head + (f'<div class="ask-body">{body}</div>' if body else '')
                + f'<div class="ask-how">Query written by {escape(b["model"])} in {b["seconds"]} s, checked and run '
                  f'read-only on the {source}</div>')
        if not body:
            ui.show(rows, hide_index=True)
        ask_sql(b['sql'], entry, where)
        ask_foot(data)


# One line for History.
def ask_summary(entry, data):
    b = entry.get('brain') or {}
    if b.get('status') == 'ok':
        rows = b['rows']
        if rows.empty:
            return 'no rows match'
        if len(rows) == 1:
            return ', '.join(f'{str(c).replace("_", " ")}: {v}' for c, v in zip(rows.columns, rows.iloc[0]))
        return f'{len(rows)} rows'
    return ask_rules.summary(ask_rules.answer(entry['q'], data, entry.get('by')))


# The built-in rules' answer card (ask_rules.py). note: why the model didn't answer, shown at the top; sql: the query the
# model wrote, if any, to open in the card.
def rules_card(entry, data, where, note=None, sql=None):
    a = ask_rules.answer(entry['q'], data, entry.get('by'))
    head = (f'<div class="ask-q"><p class="q">{escape(entry["q"])}</p>{ui.pill(ASK_PILL[a["kind"]], a["pill"])}</div>'
            + (f'<p class="ask-read">{escape(note)}</p>' if note else ''))
    with st.container(border=True, key=f'card_ask_{where}_{entry["id"]}'):
        if a['kind'] != 'answer':
            st.html(head + f'<p class="ask-msg">{a["message"]}</p>')
            ask_sql(sql, entry, where, 'Show the model\'s SQL')
            return
        fac = (f' · facility {ask_rules.mono(a["facility"][0])} {escape(a["facility"][1])}' if a['facility'] else '')
        parts = ''.join(f'<div><span class="pp-lbl">{escape(p["label"])}</span><p class="ask-ans">{p["sentence"]}</p>'
                        f'<div class="ask-fig"><span class="v">{p["fig"]}</span><span class="s">{escape(p["of"])}</span></div>'
                        + (ask_bars(p['rows'], p['ids']) if p['rows'] else '') + '</div>' for p in a['parts'])
        st.html(head + f'<p class="ask-read">Read as: {a["read"]}{fac}</p><div class="ask-body">{parts}</div>'
                f'<div class="ask-how">{a["how"]}</div>')
        if a['switch']:
            key = f'ask_by_{where}_{entry["id"]}'
            entry.setdefault('by', a['by'])
            st.session_state.setdefault(key, entry['by'])
            st.segmented_control('Count coverage by', ask_rules.COUNT_BY, key=key, required=True, on_change=ask_set_by,
                                 args=(entry, key), help='Patients: each patient\'s current coverage. Admissions: the coverage each '
                                      'admission had when the patient was admitted.')
        n = len(a['rows'])
        if box := ask_opener(f'Show the {n} row' + ('' if n == 1 else 's'), entry, where, 'rows'):
            with box:
                ui.show(a['rows'], hide_index=True)
        ask_sql(sql, entry, where, 'Show the model\'s SQL')
        ask_foot(data)


def ask_asked():
    q = (st.session_state.get('ask_q') or '').strip()
    if not q:
        return
    past = st.session_state.setdefault('ask_history', [])
    n = st.session_state.get('ask_next_id', 0)
    st.session_state['ask_next_id'] = n + 1
    past.insert(0, {'id': n, 'q': q, 'at': pd.Timestamp.now().strftime('%H:%M')})
    del past[50:]


# Answers follow the period: when it changes, each question's query runs again on the new dates (the model isn't asked).
def ask_refresh(past):
    for entry in past:
        b = entry.get('brain') or {}
        if b.get('status') in ('ok', 'sql_error') and entry.get('period') != CTX['period']:
            entry['brain'], entry['period'] = ask_ai.run_answer(dict(b), CTX['period']), CTX['period']


# Text shown as itself in a markdown label (an expander's), with markdown characters escaped.
def plain(text):
    return re.sub(r'([\\`*_\[\]<>#|~$])', r'\\\1', str(text))


def page_ask():
    data = ask_rules.released()
    if data is not None and len(data['adm']):
        data = ask_rules.in_period(data, CTX['period'])
    elif data is None or data['adm'].empty:
        st.info('There\'s nothing in the core database yet. A GREEN or YELLOW run fills it once an Admin has built it (Daily '
                'patients); questions are answered from it.')
        return
    if 'search_question' in st.session_state:       # from the search bar
        st.session_state['ask_q'] = st.session_state.pop('search_question')
        ask_asked()
    past = st.session_state.setdefault('ask_history', [])
    ask_refresh(past)
    tab_ask, tab_hist = st.tabs(['Ask', f'History · {len(past)}' if past else 'History'])
    with tab_ask:
        with st.container(border=True, key='card_ask_box'):
            st.selectbox('Ask a question about the released data', ask_rules.SUGGESTED, index=None, key='ask_q',
                         placeholder='Type a question, or click to see suggested ones', accept_new_options=True,
                         on_change=ask_asked)
            if ask_ai.on_groq(ask_ai.DEFAULT_MODEL):
                st.caption('Your question is sent to Groq, an outside AI service, to write the query. Patient records are never '
                           'sent, and patient IDs and birth dates in your question are swapped for made-up ones first.')
        if past and past[0]['q'] == (st.session_state.get('ask_q') or '').strip():
            # The model is asked once per question; its answer is kept with the question for History.
            if 'brain' not in past[0]:
                with st.spinner(f'Asking {ask_ai.DEFAULT_MODEL} to write the query…'):
                    past[0]['brain'] = ask_ai.ask(past[0]['q'], period=CTX['period'])
                    past[0]['period'] = CTX['period']
            ask_card(past[0], data, 'now')
    with tab_hist:
        if not past:
            st.caption('No questions yet. Questions you ask in this session appear here, newest first.')
        for entry in past:
            with st.expander(f'**{plain(entry["q"])}**  ·  {plain(ask_summary(entry, data))}  \u00a0 {entry["at"]}',
                             key=f'ask_open_{entry["id"]}'):
                ask_card(entry, data, 'h')


# ---------------------------------------------------------------- insurance changes
# Insurance verification cases (coverage_cases.py) on one page, as three steps: 1 submit a form for a coverage
# change (reception), 2 review it (the Insurance Verifier verifies or sends it back; the person who sent it fixes
# what was sent back), 3 track every case and its log. Until a case is verified, the changed rows are held: kept
# out of bronze, gold and the coverage history.
CASE_TABS = ['1 · Submit a form', '2 · Review', '3 · Track status']
DECISION_LABEL = {'Verified': 'Verify', 'Correction needed': 'Send back for correction', 'Unable to verify': 'Can\'t verify'}
DECISION_HINT = {'Verified': 'Verifying fills in section 5 of a copy of the newest form, reruns the pipeline so the held '
                             'rows enter bronze and gold, and tells the person who sent it.',
                 'Correction needed': 'Sending back needs a reason. The person who sent it sees it on their Home page '
                                      'with a button to fix it.',
                 'Unable to verify': 'Can\'t verify needs a reason. The person who sent it is told, and the rows stay held.'}
CASE_PILL = {'form_needed': 'fix', 'awaiting_verification': 'wait', 'returned': 'fix', 'verified': 'ok', 'cancelled': 'off', 'draft': 'off'}


# The case's form, as a table of one row (or none).
def case_forms(case, forms=None):
    forms = coverage_forms.all_forms() if forms is None else forms
    return forms[forms['case_id'] == case['case_id']]


# The case's form and the values read from it: {} when the PDF
# has none of the template's fields (a scan), so it has to be checked by hand.
def submitted_form(forms):
    if forms.empty:
        return None, {}
    f = forms.iloc[0]
    try:
        given = fill_coverage_pdf.read(coverage_forms.pdf(f['case_id']))
    except Exception:
        given = {}
    return f, (given if set(given) & set(FIELD_LABELS) else {})


# The checks the form had to pass when it was sent (record_mismatches, date_problems, holder_problems), run again
# on the newest form, plus whether the patient's coverage changed before: [(pill kind, text)].
def case_checks(case, form, given):
    pid, out = case['patient_id'], []
    if form is None:
        out.append(('fix', 'No form is attached to this change.'))
    elif not given:
        out.append(('wait', 'Scanned form: its values can\'t be read, so check the patient details and dates by hand.'))
    else:
        bad = record_mismatches(record_values(case), given) + holder_problems(given)
        out.append(('fix', ' '.join(bad)) if bad else ('ok', 'Patient ID, date of birth and facility match the roster'))
        dates = date_problems(case, given.get('new_start'), given.get('old_end'))
        start, end = given.get('new_start', ''), given.get('old_end', '')
        out.append(('fix', ' '.join(dates)) if dates else
                   ('ok', f'Effective date ({start}) is after the old coverage ended' + (f' ({end})' if end else '')))
    n = int(case.get('change_count') or 1)
    out.append(('ok', 'First coverage change for this patient') if n <= 1 else
               ('wait', f'{pid}\'s coverage has changed {n} times: check the whole history on the change report'))
    return out


def form_pill(form, given):
    if form is None:
        return ui.pill('fix', 'No form')
    if (form.get('source') or 'uploaded') == 'uploaded':
        return ui.pill('fix', 'Scanned form: check by hand') if not given else ui.pill('info', 'Uploaded PDF')
    return ''


# The cases to choose from, one card each; the chosen one is highlighted. Returns the chosen case id.
def case_list(rows, key):
    ids = list(rows['case_id'])
    if st.session_state.get('case_pick') not in ids:
        st.session_state['case_pick'] = ids[0]
    forms = coverage_forms.all_forms()
    for r in rows.to_dict('records'):
        cid, on = r['case_id'], r['case_id'] == st.session_state['case_pick']
        form, given = submitted_form(case_forms(r, forms))
        waited = tasks.waited_text(tasks.days_waiting(r['updated_at']))
        status = (ui.pill('wait', waited) if r['status'] == 'awaiting_verification' else
                  ui.pill(CASE_PILL[r['status']], coverage_cases.STATUS_LABEL[r['status']]))
        with st.container(border=True, key=f'{"caseon" if on else "card"}_case_{cid}'):
            st.html(f'<div style="display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap">'
                    f'<span class="pp-mono" style="font-weight:600">{escape(cid)} · {escape(r["patient_id"])}</span>{status}</div>'
                    f'<div>{escape(r["old_value"])} → {escape(r["new_value"])}</div>'
                    f'<div class="pp-muted" style="font-size:13px">From {escape(r["submitted_name"])}</div>'
                    + (f'<div style="margin-top:6px">{form_pill(form, given)}</div>' if form_pill(form, given) else ''))
            if not on and st.button('Open', key=f'casepick_{key}_{cid}', type='tertiary'):
                st.session_state['case_pick'] = cid
                st.rerun()
    return st.session_state['case_pick']


def decided_recently(me):
    ev = coverage_cases.log()
    mine = ev[(ev['actor'] == me['username']) & ev['event'].isin(['verified', 'correction needed', 'unable to verify'])]
    mine = mine.sort_values('event_at', ascending=False).head(5)
    with st.expander(f'Decided by you recently ({len(mine)})'):
        if mine.empty:
            st.caption('none yet')
        for e in mine.itertuples():
            st.html(f'<p style="margin:0 0 4px"><span class="pp-mono">{escape(e.case_id)}</span> · '
                    f'{escape(e.event.capitalize())} · {str(e.event_at)[:10]}</p>')


def page_cases():
    me, run = auth.user(), store.latest_run()
    every = coverage_cases.cases()
    mine_open = every[(every['submitted_by'] == me['username']) & every['status'].isin(['returned', 'awaiting_verification'])]
    if auth.can('cases.verify'):
        waiting = every[every['status'] == 'awaiting_verification'].sort_values('updated_at')
        if len(waiting):
            oldest = waiting.iloc[0]
            n = tasks.days_waiting(oldest['updated_at'])
            if ui.task_banner(f'{len(waiting)} coverage change(s) to verify. '
                              + ('The oldest came in today.' if n == 0 else f'The oldest has waited {tasks.waited_text(n)}.'),
                              f'Start with {oldest["case_id"]}', key='cases_banner'):
                open_case(oldest['case_id'])
    elif auth.can('cases.resubmit'):
        back = every[(every['status'] == 'returned') & (every['submitted_by'] == me['username'])]
        if len(back) and ui.task_banner(f'{len(back)} of your form(s) were sent back for correction.',
                                        f'Fix {back.iloc[0]["case_id"]}', key='cases_banner'):
            open_case(back.iloc[0]['case_id'])
    else:
        st.caption('View only: you can read every case and its log, but only the Insurance Verifier records decisions.')
    default = ('2 · Review' if auth.can('cases.verify') or (auth.can('cases.resubmit') and len(mine_open)) else
               '1 · Submit a form' if auth.can('forms.attach') else '3 · Track status')
    tabs = jump_tabs(CASE_TABS, 'cases_tab', default)
    with tabs[0]:
        if auth.can('forms.attach') or auth.can('forms.open'):
            if not auth.can('forms.attach'):
                st.caption('Forms are submitted by reception (Receptionist or Admin). You can open them here.')
            if run:
                coverage_form_upload(run)
            else:
                st.info('No pipeline run yet, so no coverage changes are known.')
        else:
            st.info('Forms are submitted by reception (Receptionist or Admin).')
    with tabs[1]:
        review_tab(every, me)
    with tabs[2]:
        track_tab(every)


def open_case(case_id):
    st.session_state['case_pick'] = case_id
    jump_to('cases_tab', '2 · Review')
    st.rerun()


def review_tab(every, me):
    if auth.can('cases.verify'):
        rows, mode = every[every['status'] == 'awaiting_verification'].sort_values('updated_at'), 'verify'
        title, empty = 'Needs your decision (oldest first)', 'Nothing is waiting for verification.'
    elif auth.can('cases.resubmit'):
        rows = every[(every['submitted_by'] == me['username']) & every['status'].isin(['returned', 'awaiting_verification'])]
        rows = rows.assign(_o=(rows['status'] != 'returned').astype(int)).sort_values(['_o', 'updated_at']).drop(columns='_o')
        mode, title, empty = 'fix', 'Your forms (sent back first)', 'None of your forms is waiting or sent back.'
    else:
        rows, mode = every[~every['status'].isin(coverage_cases.CLOSED)].sort_values('updated_at'), 'view'
        title, empty = 'Open cases (view only)', 'No open cases.'
    left, right = st.columns([1, 2], gap='large')
    with left:
        st.markdown(f'**{title}**')
        pick = case_list(rows, mode) if len(rows) else None
        if pick is None:
            st.success(empty)
        if mode == 'verify':
            decided_recently(me)
        st.caption('Older cases and the full log are under **3 · Track status**.')
    if pick is not None:
        with right, st.container(border=True, key='card_casedetail'):
            case_detail(rows[rows['case_id'] == pick].iloc[0].to_dict(), mode)


def case_detail(case, mode):
    cid, pid = case['case_id'], case['patient_id']
    forms = case_forms(case)
    form, given = submitted_form(forms)
    top = st.columns([3, 1.4])
    top[0].html(f'<h3 style="margin:0;font-size:20px">{escape(cid)} · <span class="pp-mono" style="font-size:18px">'
                f'{escape(pid)}</span></h3><p style="margin:4px 0 0">{escape(case["old_value"])} → '
                f'<strong>{escape(case["new_value"])}</strong> from {escape(case["changed_on"])}</p>'
                f'<p class="pp-muted pp-small" style="margin:2px 0 6px">Sent by {escape(case["submitted_name"])} '
                f'({auth.role_label(case["submitted_role"])}) · {str(case["submitted_at"])[:16]}</p>'
                + ui.pill(CASE_PILL[case['status']], coverage_cases.STATUS_LABEL[case['status']]))
    if form is not None and auth.can('forms.open'):
        top[1].download_button('Open form (PDF)', coverage_forms.pdf(form['case_id']), file_name=form['file_name'],
                               mime='application/pdf', key=f'caseform_{cid}', icon=':material/description:')
    if case.get('request_id') and isinstance(case['request_id'], str):
        r = approvals.get(case['request_id'])
        st.caption(f'The roster change is {"waiting for approval" if r and r["status"] == "pending" else (r or {}).get("status", "")} '
                   f'({case["request_id"]}).')
    ev = coverage_cases.log(cid)
    returns = ev[ev['event'].isin(['correction needed', 'unable to verify'])]
    if case['status'] == 'returned' and len(returns):
        last = returns.iloc[-1]
        st.error(f'**{last["event"].capitalize()}** by {last["actor_name"]} on {str(last["event_at"])[:16]}  \n'
                 f'**Reason:** {last["reason"]}' + (f'  \n**Notes:** {last["detail"]}' if last['detail'] else ''))
        if mode == 'fix':
            st.html(f'<p style="margin:0"><strong>What to do:</strong> {fix_advice(case, last["reason"] or "")}</p>')
            files = store.files_by_date().get(case['changed_on'])
            if files and auth.can('daily.edit') and st.button('Correct the roster instead', key=f'case_roster_{cid}'):
                open_page('daily', daily_tab='View / edit a day', view_day=files[0], view_day_opened=files[0])
    ui.checks(case_checks(case, form, given))
    if mode == 'verify':
        verify_case(case, forms)
    elif mode == 'fix' and case['status'] == 'returned':
        fix_case(case)
    elif mode == 'fix':
        st.caption('With the Insurance Verifier. Nothing to do until they decide; you\'ll be told on your Home page.')
    with st.expander('More information'):
        st.markdown('Until it is verified, the changed rows stay in the roster but are **held**: kept out of bronze, gold '
                    'and the coverage history. Verifying reruns the pipeline, which releases them, and tells the person '
                    'who sent it. Sending back asks for a reason from the list; it is then fixed and sent back.')
        st.markdown('**Newest form:**' if len(forms) else '**No form.**')
        _form_list(forms, f'case_{cid}')
        st.markdown(f'**Case log ({len(ev)})**')
        ui.show(log_table(ev), hide_index=True, width='stretch')


def track_tab(every):
    every = CTX['period'].rows(every, 'changed_on')
    c = st.columns(4)
    c[0].metric('Waiting for verification', int((every['status'] == 'awaiting_verification').sum()))
    c[1].metric('Form needed or sent back', int(every['status'].isin(['returned', 'form_needed']).sum()))
    c[2].metric('Verified', int((every['status'] == 'verified').sum()))
    c[3].metric('Patients with 2+ coverage changes', every.loc[every['multiple_changes'].fillna(False).astype(bool), 'patient_id'].nunique())
    st.markdown('**All cases**')
    if every.empty:
        st.caption('none' + ('' if CTX['period'].everything else f' for coverage that changed {CTX["period"].text}')
                   + ': a case is opened when someone saves a coverage change with its form.')
        return
    ui.show(pd.DataFrame([{'case': r.case_id, 'patient': r.patient_id, 'change': f'{r.old_value} → {r.new_value}',
                                'from': r.changed_on, 'status': coverage_cases.STATUS_LABEL.get(r.status, r.status),
                                'coverage changes': ('⚠️ ' if r.multiple_changes else '') + str(r.change_count),
                                'submitted by': r.submitted_name, 'last update': str(r.updated_at)[:16]}
                               for r in every.itertuples()]), hide_index=True, width='stretch')
    st.markdown('**Verification log**')
    st.caption('Every submission, decision (with its reason), resubmission (with what was fixed) and pipeline rerun.')
    log = coverage_cases.log()
    ui.show(log_table(log[log['case_id'].isin(every['case_id'])]), hide_index=True, width='stretch')


def log_table(ev):
    return pd.DataFrame([{'when': str(e.event_at)[:16], 'case': e.case_id, 'who': f'{e.actor_name}' + (f' ({auth.role_label(e.actor_role)})' if e.actor_role else ''),
                          'event': e.event, 'reason': e.reason or '', 'details': e.detail or '',
                          'status after': coverage_cases.STATUS_LABEL.get(e.status, e.status)}
                         for e in ev.itertuples()])


# The verifier's decision: one of three choices, a reason when it isn't Verified, and a button that says what it
# records. Verified fills in section 5 of a copy of the newest form and reruns the pipeline.
def verify_case(case, forms):
    me, cid = auth.user(), case['case_id']
    if me['username'] == case['submitted_by']:
        st.caption('You sent this change, so another person has to verify it.')
        return
    st.html('<span class="pp-lbl">Your decision</span>')
    decision = st.segmented_control('Your decision', coverage_cases.DECISIONS, default='Verified', required=True,
                                    format_func=DECISION_LABEL.get, key=f'dec_{cid}', label_visibility='collapsed')
    st.caption(DECISION_HINT[decision])
    reason = notes = ''
    if decision != 'Verified':
        reason = st.selectbox('Reason (required)', coverage_cases.REASONS, index=None,
                              placeholder='Choose why it is not approved', key=f'dec_reason_{cid}') or ''
        notes = st.text_area('Notes for the person who sent it (required for "Other")', key=f'dec_notes_{cid}', height=68)
    source = st.text_input('Note (optional, written on the form as the verification source)', key=f'dec_source_{cid}',
                           placeholder='Called the insurer to confirm')
    if not st.button(f'Record decision: {DECISION_LABEL[decision]}', type='primary', key=f'dec_go_{cid}'):
        return
    auth.require('cases.verify')
    try:
        coverage_cases.check_decision(cid, me, decision, reason if decision != 'Verified' else '', notes)
    except ValueError as e:
        st.error(str(e))
        return
    # Section 5 of the form is filled in with the decision; this copy replaces the form.
    copy = None
    if len(forms):
        f = forms.iloc[0]
        try:
            data = fill_coverage_pdf.verify(coverage_forms.pdf(f['case_id']),
                                      {'staff': me['name'], 'verified_date': pd.Timestamp.now().date(), 'source': source,
                                       'staff_notes': '; '.join(x for x in [reason if decision != 'Verified' else '',
                                                                            notes.strip()] if x)}, decision)
            # The copy keeps the original's source: it is the same form, with section 5 filled in.
            name = f'{f["file_name"].removesuffix(".pdf")}_{decision.lower().replace(" ", "_")}_{pd.Timestamp.now():%Y%m%d_%H%M%S}.pdf'
            copy = coverage_forms.check(case, name, data, f'Section 5: {decision}, by {me["name"]} ({cid})',
                                        f.get('source') or 'uploaded')
        except ValueError:
            copy = None
    coverage_cases.decide(cid, me, decision, reason if decision != 'Verified' else '', notes, copy)
    st.session_state.pop('case_pick', None)
    if decision != 'Verified':
        flash(f'Sent {cid} back ({decision}): {reason}. {case["submitted_name"]} has been told.', 'info')
        st.rerun()
    # Verified: rerun the pipeline, then tell the submitter how it went.
    blocking = [g.title for g in gates.run_gates() if g.blocking and not g.passed]
    if blocking:
        coverage_cases.verified_and_rerun(cid, me, '', blocked='; '.join(blocking))
        flash(f'Verified {cid}. The pipeline could not be rerun (blocked by {"; ".join(blocking)}); '
              f'{case["submitted_name"]} has been told.', 'warning')
    else:
        def tell(record):
            coverage_cases.verified_and_rerun(cid, me, record['status'])
            return f'{case["submitted_name"]} has been told that {cid} is verified.'
        start_run(f'{cid} verified: checking its rows', then=tell)
    st.rerun()


def fix_case(case):
    me, cid = auth.user(), case['case_id']
    st.markdown('**Fix it and send it back.** Correct the form below if the form was the problem; if the roster itself '
                'is wrong, correct it on **Daily patients** first (changing coverage there asks for its own form).')
    ready = st.session_state.get(f'fix_form_{cid}')
    if ready:
        st.success(f'Corrected form ready: {ready[0]}')
    else:
        how = st.radio('Corrected form', ['No new form', 'Fill out a corrected form', 'Upload a corrected PDF'],
                       horizontal=True, key=f'fix_how_{cid}')
        if how.startswith('Fill'):
            got = form_inputs(case, f'fix_{cid}', 'Use this corrected form')
            if got:
                st.session_state[f'fix_form_{cid}'] = got
                st.rerun()
        elif how.startswith('Upload'):
            up = st.file_uploader('Corrected form (PDF)', type=['pdf'], key=f'fix_file_{cid}')
            if st.button('Use this PDF', key=f'fix_use_{cid}', disabled=up is None) and upload_ok(case, up.getvalue()):
                st.session_state[f'fix_form_{cid}'] = (up.name, up.getvalue(), f'Corrected form for {cid}', 'uploaded')
                st.rerun()
    fixed = st.text_area('What did you fix? (required)', key=f'fix_note_{cid}', height=68)
    if st.button('Send it back to the Insurance Verifier', type='primary', key=f'fix_send_{cid}'):
        auth.require('cases.resubmit')
        try:
            coverage_cases.resubmit(cid, me, fixed, coverage_forms.check(case, *ready) if ready else None)
        except ValueError as e:
            st.error(str(e))
            return
        st.session_state.pop(f'fix_form_{cid}', None)
        flash(f'Sent {cid} back to the Insurance Verifier.', 'info')
        st.rerun()


# ---------------------------------------------------------------- approvals
# Maker/checker for roster rows entered before today (approvals.py): requests waiting for this person, the ones
# decided, every request, and (for an Admin) their own requests. A request shows only the values it changes:
# an edited row once, with its old value struck through and the new one next to it.
APPROVAL_TABS = ['Waiting for you', 'Decided', 'All requests', 'Your requests']
REQUEST_PILL = {'pending': 'wait', 'approved': 'ok', 'rejected': 'fix', 'withdrawn': 'off'}


def when(v):
    return '' if v is None or pd.isna(v) else str(v)[:16]


def request_status(r):
    if r['status'] == 'pending':
        return ui.pill('wait', f'Waiting for an {approvals.approver_label(r["requested_role"])}')
    return ui.pill(REQUEST_PILL.get(r['status'], 'off'), r['status'].capitalize())


def request_card(r, me):
    rid = r['request_id']
    with st.container(border=True, key=f'card_req_{rid}'):
        st.html(f'<div style="display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap;align-items:flex-start">'
                f'<div><h3 style="margin:0;font-size:20px">{escape(rid)} · {escape(r["summary"])}</h3>'
                f'<p class="pp-muted pp-small" style="margin:4px 0 0">{approvals.KINDS.get(r["kind"], r["kind"])} · asked by '
                f'{escape(r["requested_name"])} ({auth.role_label(r["requested_role"])}) · {when(r["requested_at"])}</p></div>'
                f'{ui.pill("wait", "Waiting for you")}</div>')
        diff = approvals.preview(r)
        if diff is None:
            st.warning('The day (or archived day) this request is for no longer exists, so it can\'t be approved.')
        else:
            ui.diff_table(approvals.field_diff(diff))
        with st.expander('More information'):
            if diff is not None and len(diff):
                st.caption('Full rows this change removes and adds:')
                ui.show(diff, hide_index=True, width='stretch')
            st.markdown('Rows entered **today** can be added, changed and removed straight away. This changes rows entered '
                        '**before today**, so a second person must approve it: an **Admin** approves a Receptionist\'s '
                        'request, an **Audit Reviewer** approves an Admin\'s, and nobody approves their own. Approving '
                        'saves the change and reruns the pipeline.')
        note = st.text_input('Note (required if you reject)', key=f'apr_note_{rid}',
                             placeholder='Why you are rejecting, or anything to record')
        c = st.container(horizontal=True)
        if c.button('Approve and save', key=f'uiok_apr_{rid}', disabled=diff is None):
            auth.require('changes.approve')
            try:
                out = approvals.approve(rid, me, note)
            except ValueError as e:
                st.error(str(e))
            else:
                changed(f'Approved {rid} ({r["summary"]}): saved as {out}. Requested by {r["requested_name"]}, '
                        f'approved by {me["name"]}.')
        if c.button('Reject', key=f'uino_apr_{rid}'):
            auth.require('changes.approve')
            try:
                approvals.reject(rid, me, note)
            except ValueError as e:
                st.error(str(e))
            else:
                flash(f'Rejected {rid} ({r["summary"]}). Nothing was changed.', 'info')
                st.rerun()


# Requests as rows: id, what, status pill, who decided, and a Withdraw button on each of mine still waiting.
def request_rows(df, me, key, decided_by=True):
    if df.empty:
        st.caption('none')
        return
    for r in df.to_dict('records'):
        rid = r['request_id']
        c = st.columns([2.2, 4, 2.4, 1.2], vertical_alignment='center')
        c[0].html(f'<span class="pp-mono">{escape(rid)}</span>')
        extra = (f'by {r["decided_name"]} · {when(r["decided_at"])}' if decided_by and r.get('decided_name') else '') \
            + (f' · “{r["note"]}”' if r.get('note') and r['status'] != 'withdrawn' else '')
        c[1].html(f'<div>{escape(r["summary"])}</div><div class="pp-muted" style="font-size:13px">Asked '
                  f'{when(r["requested_at"])} by {escape(r["requested_name"])}{(" · " + escape(extra.strip(" ·"))) if extra.strip() else ""}</div>')
        c[2].html(request_status(r))
        if r['status'] == 'pending' and r['requested_by'] == me['username'] and c[3].button('Withdraw', key=f'{key}_wd_{rid}'):
            try:
                approvals.withdraw(rid, me)
            except ValueError as e:
                st.error(str(e))
            else:
                flash(f'Withdrew {rid}. Nothing was changed.', 'info')
                st.rerun()


# Change requests asked for in the period, plus every one still waiting: work to do is never hidden.
def asked_in_period(df):
    return df if df.empty else df[(df['status'] == 'pending') | df['requested_at'].map(CTX['period'].has)]


def page_approvals():
    me = auth.user()
    every = approvals.requests()
    waiting = [r for r in every[every['status'] == 'pending'].to_dict('records') if approvals.can_decide(r, me)]
    every = asked_in_period(every)      # requests waiting for a decision are always listed
    pick = st.session_state.pop('request_pick', None)
    waiting.sort(key=lambda r: r['request_id'] != pick)
    who = {'admin': 'a Receptionist', 'auditor': 'an Admin'}.get(me['role'], 'someone')
    ui.task_banner(f'{len(waiting)} request(s) from {who} waiting for your approval.' if waiting else
                   'Nothing is waiting for your approval.', key='apr_banner')
    names = APPROVAL_TABS if auth.can('daily.edit') or auth.can('day.archive') else APPROVAL_TABS[:3]
    tabs = jump_tabs(names, 'approvals_tab', names[0])
    with tabs[0]:
        for r in waiting:
            request_card(r, me)
        if not waiting:
            st.caption('none')
        recent = every[every['status'].isin(['approved', 'rejected'])].sort_values('decided_at', ascending=False).head(5)
        st.markdown('**Recently decided**')
        request_rows(recent, me, 'apr_recent')
    with tabs[1]:
        request_rows(every[every['status'].isin(['approved', 'rejected', 'withdrawn'])]
                     .sort_values('decided_at', ascending=False), me, 'apr_decided')
    with tabs[2]:
        if every.empty:
            st.caption('none')
        else:
            ui.show(pd.DataFrame([{'request': r.request_id, 'change': r.summary, 'status': r.status,
                                        'requested by': f'{r.requested_name} ({auth.role_label(r.requested_role)})',
                                        'requested at': when(r.requested_at),
                                        'decided by': f'{r.decided_name} ({auth.role_label(r.decided_role)})' if r.decided_name else '',
                                        'decided at': when(r.decided_at), 'note': r.note or ''}
                                       for r in every.itertuples()]), hide_index=True, width='stretch')
    if len(tabs) > 3:
        with tabs[3]:
            st.caption(f'Your changes to rows entered before today, approved by an {approvals.approver_label(me["role"])}.')
            request_rows(asked_in_period(approvals.requests('WHERE requested_by = ?', [me['username']])), me, 'apr_mine')
    if not auth.can('daily.edit'):
        st.caption('You can read the audit trail, flags, runs and insurance cases, but you can\'t change roster data or '
                   'record insurance decisions.')


# The Receptionist's own change requests (an Admin sees theirs under Approvals → Your requests).
def page_requests():
    me = auth.user()
    st.caption('A change to rows entered before today is a request until an Admin approves it. Nothing is saved until '
               'then; you can withdraw a request while it waits.')
    request_rows(asked_in_period(approvals.requests('WHERE requested_by = ?', [me['username']])), me, 'req_page')


# ---------------------------------------------------------------- home
# What each person has to do next (tasks.py), as cards most urgent first, the fix for the most urgent one right
# below, then a summary: the Admin's numbers at a glance and insurance changes, the Receptionist's own forms and
# change requests. Every button opens the page where it is done, on the right item.
def context():
    me, run = auth.user(), store.latest_run()
    found = issues.build(run['review'], store.files_by_date(), run.get('audit', {}).get('scd', [])) if run else []
    flags_df = flags.all_flags() if auth.can('flags.view') else pd.DataFrame(columns=['status', 'patient_id', 'rule'])
    reqs = approvals.requests()
    decidable = [r['request_id'] for r in reqs[reqs['status'] == 'pending'].to_dict('records') if approvals.can_decide(r, me)]
    cases = coverage_cases.cases() if auth.can('cases.view') else pd.DataFrame(columns=['status', 'submitted_by', 'case_id'])
    days = store.list_days()['batch_date'].tolist()
    pairs = []
    if auth.can('issues.view'):
        with store.connect() as con:
            pairs = duplicate_patients.pairs(con)
    waiting = [p for p in pairs if p['status'] == 'open']
    core = core_sync.status()
    missing = [(r.patient_id, day_text(r.missing_on)) for r in core['pending'].itertuples()] if core.get('ready') else []
    todo = tasks.home_tasks(me, auth.can, run['status'] if run else None, found, flags_df, reqs, decidable, cases, days,
                            approvals.today(), waiting, missing, list(core['reviews']['patient_id'].fillna('—')) if core.get('ready') else ())
    return {'run': run, 'period': current_period(), 'found': found, 'flags': flags_df, 'decidable': decidable, 'cases': cases, 'tasks': todo,
            'duplicates': pairs, 'duplicates_open': len(waiting),
            'core_reviews': len(core['reviews']) if core.get('ready') else 0,
            'discharges': len(core['pending']) if core.get('ready') else 0}


# Open another page; state preselects what it shows (a tab: daily_tab, cases_tab, approvals_tab; or an item).
def open_page(page, **state):
    for k, v in state.items():
        if k.endswith('_tab'):
            jump_to(k, v)
        else:
            st.session_state[k] = v
    st.session_state['goto'] = page
    st.rerun()


def open_task(t):
    target, pick = t['target'], t['pick']
    if target == 'issues':
        open_page('issues', **({'issue_patient': pick} if pick else {}))
    if target == 'approvals':
        open_page('approvals', request_pick=pick, approvals_tab='Waiting for you')
    if target == 'requests':
        open_page('requests') if auth.can('page.requests') and auth.user()['role'] == 'receptionist' else \
            open_page('approvals', approvals_tab='Your requests')
    if target == 'cases':
        open_page('cases', case_pick=pick, cases_tab='2 · Review')
    if target == 'form':
        open_page('cases', form_patient=pick, cases_tab='1 · Submit a form')
    if target == 'discharge':
        open_page('issues', core_ask_discharge=True)
    if target == 'daily':
        open_page('daily', daily_tab='Add a day')
    open_page(target)


# What the project is for, at the top of Home for someone new to it.
INTRO = """
### Patient Tracking & Data Quality System

**The Problem**

Hospitals receive patient data every day, but this information is not always accurate or consistent. Patients may be assigned duplicate IDs, insurance information may change, and errors in patient records can make it difficult to accurately track admissions, discharges, and readmissions. If these issues go unnoticed, they can affect reporting and insurance claims.

**The Solution**

This project was built to automatically process, organize, and validate daily hospital patient data. The system compares records across days, tracks changes in patient information, identifies potential errors and duplicate patients, and flags suspicious records for human review. The dashboard allows users to explore patient data, monitor data quality, and review issues before the information is used for further analysis.

*This project uses entirely synthetic patient data to simulate a real-world hospital environment.*
"""


def page_home():
    me, todo = auth.user(), CTX['tasks']
    with st.container(border=True, key='card_intro'):
        st.markdown(INTRO)
    st.markdown(f'### Your tasks ({len(todo)})')
    if not todo:
        st.success('Nothing to do right now.')
    else:
        ui.task_list(todo, open_task)
    if me['role'] == 'receptionist':
        my_cases()
        with st.container(border=True, key='card_myreqs'):
            st.markdown('### Your change requests')
            mine = asked_in_period(approvals.requests('WHERE requested_by = ?', [me['username']]))
            request_rows(mine.head(5), me, 'home_req')
            if len(mine) > 5 and st.button('See all your requests', key='home_req_all'):
                open_page('requests')
    else:
        glance()
        insurance_summary()


# The advice for a form sent back, from the reason the verifier gave.
def fix_advice(case, reason):
    if reason.startswith('Effective date'):
        last = store.query('SELECT max(batch_date) AS d FROM stored_rows WHERE patient_id = ? AND trim(coverage_type) = ? '
                           'AND batch_date < ? AND batch_date <> \'MISSING\'',
                           [case['patient_id'], case['old_value'], case['changed_on']])['d'].iloc[0]
        after = (pd.Timestamp(last) + timedelta(days=1)).date().isoformat() if last and not pd.isna(last) else case['changed_on']
        return (f'Set the effective date to <strong>{escape(after)} or later</strong>, or correct the roster if the change '
                'happened on another day.')
    if reason.startswith('Coverage in the roster'):
        return 'Correct the roster on Daily patients, then send the form back to the Insurance Verifier.'
    return ('Correct the form (fill out a corrected one, or upload it), say what you changed, and send it back to the '
            'Insurance Verifier.')


# One-click fixes for a duplicate, on Rows to review.
def duplicate_panel(i):
    pid, name = i['patient_id'], i['file']
    df, malformed = store.read_day(name)
    rows = df[df['patient_id'].fillna('').str.strip() == pid]
    options = tasks.duplicate_options(df, pid, store.next_patient_id())
    if not options:
        return
    cols = [c for c in df.columns if c not in ('patient_id', 'run_date')]
    differ = [c for c in cols if rows[c].fillna('').str.strip().nunique() > 1]
    held = 'the last run held gold back' if CTX['run'] and CTX['run']['status'] == 'RED' else 'the rows are kept out of bronze and gold'
    wrong = (f'{len(rows)} rows share patient ID {escape(pid)}'
             + (f'; only the {escape(differ[0])} differs ({" vs ".join(escape(str(v)) for v in rows[differ[0]])})'
                if len(differ) == 1 else '; the rows are identical' if not differ else f'; they differ in {escape(", ".join(differ))}')
             + f'. Gold would count the stay twice, so {held}.')
    payload = lambda out: dict(name=name, raw=day_csv(clean(out), malformed), source=f'duplicate {pid} fixed in app')
    review = approvals.needs_approval('write_day', payload(options[0][1]))
    todo = ('Keep the correct row.' + (' If they are different people, give one a new ID.' if differ else '')
            + (f' Because {escape(i["date"])} was entered before today, your fix goes to an '
               f'{approvals.approver_label(auth.user()["role"])} for approval.' if review else ''))
    with ui.fix_panel(f'Fix needed: {pid} appears {len(rows)} times on {i["date"]}', wrong, todo, 'dup'):
        note = duplicate_coverage_note(name, pid, rows)
        if note:
            st.info(note)
        c = st.container(horizontal=True)
        for n, (label, out, what) in enumerate(options):
            if c.button(label, key=f'{"uifix_" if n == 0 else ""}dupopt_{n}'):
                auth.require('daily.edit')
                roster_change('write_day', f'Fix duplicate {pid} in {name} ({what})', f'Saved {name}: {what}.',
                              name=name, raw=day_csv(clean(out), malformed), source=f'duplicate {pid} fixed in app ({what})')
        with st.expander('More information'):
            f = flags.by_key().get(flags.key(pid, i['date'], i['rule']))
            last_good = store.query("SELECT run_id, started_at FROM pipeline_runs WHERE released ORDER BY started_at DESC LIMIT 1")
            st.markdown(f'Rule `{i["rule"]}` in {name}'
                        + (f', first flagged {str(f["first_flagged_at"])[:16]} and open for {flags.open_for_text(f["opened_at"])}'
                           if f else '') + '.'
                        + (f' Gold shown on Summary comes from the last released run ({last_good["run_id"][0]}, '
                           f'{str(last_good["started_at"][0])[:16]}) until this is fixed.' if len(last_good) else ''))
            ui.show(rows, hide_index=True, width='stretch')


def glance():
    run, date = CTX['run'], app_date()
    c = st.columns([4, 1], vertical_alignment='center')
    c[0].markdown('### At a glance')
    if c[1].button('Open Summary', key='home_summary', width='stretch'):
        open_page('summary')
    adm = store.released('decision_ready_admissions')
    if adm.empty:
        st.caption('No gold admissions yet.')
        return
    p = CTX['period']
    adm, los = stays_as_of(adm, date)
    ended = los[adm['discharge_date'].map(lambda d: bool(d) and p.has(d)).astype(bool)]
    cols = st.columns(4)
    with cols[0]:
        ui.stat('Admissions in gold', len(p.rows(adm, 'admit_date')), f'admitted {p.text}')
    with cols[1]:
        ui.stat(f'In hospital, {date}', int(los.isna().sum()))
    with cols[2]:
        ui.stat('Rows held back', sum(p.has(r['batch_date']) for r in run['review']['held_rows']) if run else 0,
                'held at intake or waiting for insurance checks')
    with cols[3]:
        ui.stat('Average stay', f'{ended.mean():.1f} days' if ended.notna().any() else '—', 'stays that ended in this period')


# Open cases always count: they are work to do. Verified and cancelled ones follow the period.
def cases_in_period(cases):
    return cases if cases.empty else cases[~cases['status'].isin(coverage_cases.CLOSED)
                                           | cases['changed_on'].map(CTX['period'].has)]


def insurance_summary():
    cases = cases_in_period(CTX['cases'])
    with st.container(border=True, key='card_ins'):
        c = st.columns([4, 1], vertical_alignment='center')
        c[0].markdown('### Insurance changes')
        if c[1].button('Track status', key='home_track', width='stretch'):
            open_page('cases', cases_tab='3 · Track status')
        n = lambda s: int((cases['status'] == s).sum()) if len(cases) else 0
        back_to = sorted(set(cases.loc[cases['status'] == 'returned', 'submitted_name'])) if len(cases) else []
        ui.pills([('wait', f'{n("awaiting_verification")} with the verifier'),
                  ('fix', f'{n("returned")} sent back' + (f' to {", ".join(back_to)}' if back_to else '')),
                  ('ok', f'{n("verified")} verified')])
        st.caption('You can submit forms and track them. Only the Insurance Verifier records decisions.')


def my_cases():
    me, cases = auth.user(), cases_in_period(CTX['cases'])
    mine = cases[cases['submitted_by'] == me['username']] if len(cases) else cases
    order = {'form_needed': 0, 'returned': 0, 'awaiting_verification': 1, 'verified': 2, 'cancelled': 3}
    if len(mine):
        mine = mine.assign(_o=mine['status'].map(order)).sort_values(['_o', 'updated_at'], ascending=[True, False])
    with st.container(border=True, key='card_mycases'):
        c = st.columns([4, 1.3], vertical_alignment='center')
        c[0].markdown('### Your insurance changes')
        c[0].caption('1 Submit a form → 2 Insurance Verifier reviews → 3 Verified')
        if c[1].button('Submit a new form', key='home_newform', type='primary', width='stretch'):
            open_page('cases', cases_tab='1 · Submit a form')
        if mine.empty:
            st.caption('none yet')
        for r in mine.head(5).to_dict('records'):
            cid = r['case_id']
            row = st.columns([3, 0.8, 2, 2, 2, 0.8], vertical_alignment='center')
            row[0].html(f'<span class="pp-mono">{escape(cid)}</span>')
            row[1].html(f'<span class="pp-mono">{escape(r["patient_id"])}</span>')
            row[2].write(f'{r["old_value"]} → {r["new_value"]}')
            row[3].html(ui.pill(CASE_PILL[r['status']], {'awaiting_verification': 'With the verifier'}.get(
                r['status'], coverage_cases.STATUS_LABEL[r['status']])))
            row[4].caption({'returned': 'Next: fix the form', 'form_needed': 'Next: add the form', 'awaiting_verification': f'Sent {str(r["updated_at"])[:10]}. Nothing to do'}
                           .get(r['status'], str(r['updated_at'])[:10]))
            if r['status'] == 'form_needed' and row[5].button('Add', key=f'uifix_myform_{cid}'):
                open_page('cases', form_patient=r['patient_id'], cases_tab='1 · Submit a form')
            if r['status'] == 'returned' and row[5].button('Fix', key=f'uifix_mycase_{cid}'):
                open_page('cases', case_pick=cid, cases_tab='2 · Review')
        if st.button('See all cases and history', key='home_allcases'):
            open_page('cases', cases_tab='3 · Track status')


# ---------------------------------------------------------------- search
# On every page: a patient, a facility, a day, or a mix of them, answered from the database (search.py). Words it can't place
# can go to Ask the data as a question, for roles that have that page.
def search_bar():
    def clear():
        st.session_state['search'] = ''
    c = st.columns([5, 1], vertical_alignment='bottom')
    text = c[0].text_input('Search', key='search', label_visibility='collapsed', icon=':material/search:',
                           placeholder='Search a patient (P042), a facility (name or F001) or a day (12/29/2026)').strip()
    if not text:
        return
    c[1].button('Clear', key='search_clear', on_click=clear, width='stretch')
    got, answers = search.find(text, auth.can, CTX['run'])
    with st.container(border=True, key='card_search'):
        for a in answers:
            st.markdown(f'### {plain(a["title"])}')
            if a['facts']:
                ui.show([dict(a['facts'])], hide_index=True, width='stretch')
            for heading, rows in a['tables']:
                st.markdown(f'**{heading}** ({len(rows)})')
                if rows:
                    ui.show(rows, hide_index=True, width='stretch')
                else:
                    st.caption('none')
            if a['note']:
                st.caption(a['note'])
        if not answers:
            st.markdown(f'**Nothing found for “{plain(text)}”.** Type a patient ID, a facility or a date.')
        elif got['unread']:
            st.caption(f'Not used in the search: “{plain(got["unread"])}”.')
        if got['unread'] and 'ask' in PAGES and st.button('Ask it as a question instead', key='search_ask'):
            st.session_state['search_question'] = text
            open_page('ask')


# ---------------------------------------------------------------- layout
# Nothing is shown until someone signs in with a demo account (auth.py); each role then gets its own menu.
# page key: (function, permission, menu title)
PAGE_DEFS = {
    'home': (page_home, 'page.home', 'Home'),
    'summary': (page_summary, 'page.summary', 'Summary'),
    'ask': (page_ask, 'page.ask', 'Ask the data'),
    'daily': (page_daily, 'page.daily', 'Daily patients'),
    'cases': (page_cases, 'page.cases', 'Insurance changes'),
    'approvals': (page_approvals, 'page.approvals', 'Approvals'),
    'requests': (page_requests, 'page.requests', 'My requests'),
    'issues': (page_issues, 'page.issues', 'Rows to review'),
    'gates': (page_gates, 'page.gates', 'Gates & pipeline run'),
    'runlogs': (page_runlogs, 'page.tools', 'Run logs & file changes'),
    'flags': (page_flags, 'page.flags', 'Flags & history'),
    'audit': (page_audit, 'page.audit', 'Audit trail'),
    'report': (page_report, 'page.report', 'Change report'),
    'ingest': (page_ingest, 'page.tools', 'Ingest log & day history'),
    'query': (page_query, 'page.tools', 'Query the database'),
}
MENUS = {
    'admin': {'': ['home', 'summary', 'ask', 'daily', 'cases', 'approvals', 'issues'],
              'Technical tools': ['gates', 'runlogs', 'flags', 'audit', 'report', 'ingest', 'query']},
    'receptionist': {'': ['home', 'daily', 'cases', 'requests', 'issues', 'gates']},
    'verifier': {'': ['cases', 'report']},
    'auditor': {'': ['approvals', 'audit', 'flags']},
}
TITLES = {('auditor', 'flags'): 'Flags & runs',
          ('verifier', 'report'): 'Coverage change report'}
SUBTITLES = {
    'home': {'admin': 'Everyday work first. Logs, pipeline steps and queries are under Technical tools.',
             'receptionist': 'Your work for today, most urgent first.'},
    'summary': 'Gold admissions and patients in the chosen dates.',
    'ask': 'Ask a question about admissions and coverage. An AI model writes the query; answers come from the '
           'core tables, as of the last released run.',
    'daily': 'The day files every pipeline step reads: add a day, look back, or view and edit one.',
    'cases': 'Submit a form, review it, and track its status, all in one place.',
    'approvals': 'Check changes to past roster days before they are saved.',
    'requests': 'Your changes to past roster days, and who approved them.',
    'issues': 'Every patient row the latest run held or flagged, with the fix on the page.',
    'gates': 'The checks that must pass before the full pipeline can run, and the run itself.',
    'runlogs': 'Each pipeline step\'s result and log, and what changed in the output files.',
    'flags': 'Every issue the pipeline has flagged, how long it was open and how it was resolved.',
    'audit': 'Every patient change and validation issue, filtered by type of change (coverage, sex, birth date…).',
    'report': 'Every time a patient\'s values changed in the chosen dates.',
    'ingest': 'Every day added, replaced, archived or restored, and earlier versions of each day.',
    'query': 'Read-only SQL on the app\'s database.',
}


# Under the time period on each page: what it filters there, or that it doesn't.
PERIOD_NOTES = {
    'home': 'Tasks are always listed, whatever their date.',
    'ask': 'Answers count admissions that started in these dates.',
    'daily': 'Adding a day works for any date.',
    'cases': 'Filtered by the date coverage changed. Forms waiting for review are always listed.',
    'approvals': 'Filtered by the date asked. Requests still waiting are always listed.',
    'requests': 'Filtered by the date asked. Requests still waiting are always listed.',
    'issues': 'Filtered by the date of the daily row.',
    'gates': 'Not used on this page: the checks and the pipeline always cover every stored day.',
    'runlogs': 'Shows the latest pipeline run in these dates.',
    'flags': 'Flags are filtered by the date of the daily row, runs by when they ran.',
    'audit': 'Filtered by the date of the change. The underlying records at the bottom are complete.',
    'report': 'Filtered by the date of the change.',
    'ingest': 'The log is filtered by when it was written, day history by the day\'s date. Core integrity checks everything.',
    'query': 'Your SQL runs as written, so add the dates to it yourself.',
}


# The page title and its one-line subtitle on the left; on the right the latest run's status and the
# notifications.
def page_header(key, title):
    me, run = auth.user(), CTX['run']
    sub = SUBTITLES.get(key, '')
    left, right = st.columns([3, 2.2], vertical_alignment='top')
    with left:
        ui.header(title, sub.get(me['role'], '') if isinstance(sub, dict) else sub)
    with right.container(horizontal=True, horizontal_alignment='right', vertical_alignment='center'):
        if run and auth.can('run.status'):
            kind, what = ui.RUN_PILL.get(run['status'], ('off', ''))
            st.html(ui.pill(kind, f'Last run: {run["status"]}, {what}'), width='content')
        notes = coverage_cases.notifications(me)
        new = int(notes['read_at'].isna().sum()) if len(notes) else 0
        with st.popover(str(new) if new else '', icon=':material/notifications:',
                        help=f'Notifications, {new or "none"} new'):
            if notes.empty:
                st.caption('No notifications.')
            for r in notes.head(8).itertuples():
                st.markdown(('**🆕** ' if pd.isna(r.read_at) else '') + f'{r.message}  \n_{str(r.created_at)[:16]}_')
            if new and st.button('Mark all read', key='notes_read'):
                coverage_cases.mark_read(me)
                st.rerun()


# Before sign-in: the welcome page (totals only), then the sign-in form once Sign in is pressed. Signing out clears the
# session, so it leads back to the welcome page.
def show_sign_in(show=True):
    st.session_state['sign_in_open'] = show


auth.resume()
auth.keep_cookie()
if not auth.user():
    if st.session_state.get('sign_in_open'):
        st.button('Back to the overview', key='to_welcome', icon=':material/arrow_back:', type='tertiary',
                  on_click=show_sign_in, args=(False,))
        auth.sign_in_page()
    else:
        welcome.page(show_sign_in)
    # The browser keeps drawing the last menu after a sign-out, because no menu is sent in its place.
    st.html('<style>[data-testid="stSidebar"], [data-testid="stExpandSidebarButton"] {display: none}</style>')
    st.stop()
ME = auth.user()
keep_choices()
if store.backend_label() != 'Postgres':
    watch_run()         # a DuckDB file can't be read while a pipeline step writes to it
store.keep_limits()
CTX = context()
COUNTS = {'home': len(CTX['tasks']), 'approvals': len(CTX['decidable']),
          'issues': len(CTX['found']) + CTX['core_reviews'] + CTX['duplicates_open'] + CTX['discharges']}
if len(CTX['cases']):
    COUNTS['cases'] = (int((CTX['cases']['status'] == 'awaiting_verification').sum()) if auth.can('cases.verify') else
                       int(((CTX['cases']['status'] == 'returned') & (CTX['cases']['submitted_by'] == ME['username'])).sum())
                       if auth.can('cases.resubmit') else 0)
PAGES, NAV = {}, {}
for section, keys in MENUS[ME['role']].items():
    for k in keys:
        func, perm, title = PAGE_DEFS[k]
        if not auth.can(perm):
            continue
        title = TITLES.get((ME['role'], k), title)
        n = COUNTS.get(k)
        PAGES[k] = st.Page(func, title=f'{title} · {n}' if n else title, url_path=k, default=not PAGES)
        NAV.setdefault(section, []).append(PAGES[k])
st.logo(str(Path(__file__).resolve().parent / 'logo.svg'), size='large')
page = st.navigation(NAV, expanded=True)
# The default page's url_path is empty, so the page shown is found by its title (unique within a menu).
key = next(k for k, p in PAGES.items() if p.title == page.title)
if 'goto' in st.session_state:
    target = st.session_state.pop('goto')
    if target in PAGES and target != key:
        st.switch_page(PAGES[target])
with st.sidebar:
    who = st.columns([3, 2], vertical_alignment='center')
    who[0].markdown(f'**{ME["name"]}**  \n{auth.role_label()}')
    if who[1].button('Sign out', key='sign_out', width='stretch'):
        auth.sign_out()
        st.rerun()
    auth.idle_watch()
page_header(key, TITLES.get((ME['role'], key), PAGE_DEFS[key][2]))
watch_run()
search_bar()
period_bar(key)
show_flash()
unchecked_note()
coverage_gate()
discharge_prompt()
auth.require(PAGE_DEFS[key][1])
page.run()
