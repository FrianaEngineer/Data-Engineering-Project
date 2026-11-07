# Streamlit front end for the 2_PROJECT pipeline.
# Run from the repo root:  uv run streamlit run 2_PROJECT/app/streamlit_app.py
#   Summary          hero cards from the latest run (or the last released gold in DuckDB)
#   Daily patients   the day files stored in DuckDB; add a day, ingest history, edit, query
#   Gates & run      gates that must pass before the full pipeline can run, with fixes on the page
#   Results & review release status, rows to review, audit trails, and what changed
from datetime import date as date_type, timedelta
from pathlib import Path
import io, sys

import duckdb
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent))
import store, gates, pipeline, issues, events, snapshot, flags, changes, coverage_forms, change_form, auth, approvals
import coverage_cases
# A running app keeps modules imported before an edit to them (an old store.py without a new table, or an
# old build() signature, then fails here), so reload every app module on each run, each after the modules
# it uses. store.py creates any new table on its next connection.
import importlib
for module in (store, issues, snapshot, events, changes, coverage_forms, change_form, flags, gates, pipeline, auth,
               approvals, coverage_cases):
    importlib.reload(module)
from store import ROOT, DAY_COLUMNS, MISSING, as_text

st.set_page_config(page_title='Patient Pipeline', page_icon='🏥', layout='wide')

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


# Every change to the daily inputs (a day added, edited, archived or restored, a duplicate fixed) runs the
# full pipeline straight after: the change is flashed, the page reloads, and auto_run() runs the pipeline
# before the page is drawn, so results, issues and flags always describe the days as saved.
def changed(msg, kind='success', run=True):
    flash(msg, kind)
    if run:
        st.session_state['auto_run'] = msg
    st.rerun()


# Every roster change goes through maker/checker (approvals.py): it is saved now when it only touches rows
# entered today, and otherwise sent for approval by a second person (nothing is saved until then).
def roster_change(kind, summary, saved_msg, **payload):
    coverage_gate_needed([(kind, summary, payload)], saved_msg=saved_msg)
    try:
        how, out = approvals.change(kind, payload, summary, auth.user())
    except ValueError as e:
        st.error(str(e))
        return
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
        (saved if how == 'saved' else sent).append(f'{summary} ({out})')
    msg = (f'{what}: saved {len(saved)}' + (': ' + ', '.join(saved) if saved else '')
           + (f'. Sent for approval by an {approvals.approver_label(auth.user()["role"])}: ' + ', '.join(sent) if sent else '')
           + (f'. Not saved: ' + '; '.join(failed) if failed else '') + '.')
    if saved:
        changed(msg, 'success' if not failed else 'warning')
    flash(msg, 'info' if not failed else 'warning')
    st.rerun()


# A roster save that changes a patient's coverage stops here: the page shows only the Health Insurance Change
# Form for each change (coverage_gate), and nothing is saved until every change has a form, or the save is
# cancelled. Returns normally when no coverage changes.
def coverage_gate_needed(items, saved_msg=None, what=None):
    found = coverage_cases.detect([(k, p) for k, _, p in items])
    if found:
        st.session_state['coverage_gate'] = {'items': items, 'saved_msg': saved_msg, 'what': what, 'changes': found,
                                             'forms': {}}
        st.rerun()


def coverage_gate():
    g = st.session_state.get('coverage_gate')
    if not g:
        return
    st.warning(f'**Coverage changed for {len(g["changes"])} patient row(s).** Every coverage change needs a Health '
               'Insurance Change Form before it can be saved, and is then sent to the Insurance Verifier. Until it is verified, '
               'the changed rows are held: kept out of bronze, gold and the coverage history. Fill out or upload a form for '
               'each change below. **Nothing has been saved yet.**')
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
                    g['forms'][j] = (up.name, up.getvalue(), 'Uploaded with the coverage change')
                    st.rerun()
    ready = len(g['forms']) == len(g['changes'])
    c1, c2 = st.columns([2, 1])
    if c1.button('Save the change and send it to the Insurance Verifier', type='primary', disabled=not ready,
                 key='gate_save'):
        finish_coverage_gate(g)
    if c2.button('Cancel: discard the change', key='gate_cancel'):
        st.session_state.pop('coverage_gate')
        flash('Cancelled: nothing was saved.', 'info')
        st.rerun()
    if not ready:
        st.caption(f'{len(g["forms"])} of {len(g["changes"])} form(s) ready.')
    st.stop()


# Save the roster change(s) (maker/checker still applies), store each form with its change, and open a case
# for the Insurance Verifier for each change.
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
        how, out = results[i]
        (saved if how == 'saved' else sent).append(f'{summary} ({out})')
    case_ids = []
    for j, (i, c) in enumerate(g['changes']):
        if i not in results:
            continue
        name, data, note = g['forms'][j]
        try:
            fid = coverage_forms.save(c, name, data, note)
        except ValueError:
            fid = None
        how, out = results[i]
        case_ids.append(coverage_cases.submit(c, fid, me, out if how == 'requested' else None))
    st.session_state.pop('coverage_gate')
    if g['saved_msg'] and len(saved) == 1 and not sent and not failed:
        msg = g['saved_msg'].format(out=results[0][1])
    else:
        msg = (f'{g["what"] or "Change"}: saved {len(saved)}' + (': ' + ', '.join(saved) if saved else '')
               + (f'. Sent for approval by an {approvals.approver_label(me["role"])}: ' + ', '.join(sent) if sent else '')
               + (f'. Not saved: ' + '; '.join(failed) if failed else '') + '.')
    msg += (f' Coverage change(s) sent to the Insurance Verifier: {", ".join(case_ids)}.' if case_ids else '')
    if saved:
        changed(msg, 'success' if not failed else 'warning')
    flash(msg, 'info' if not failed else 'warning')
    st.rerun()


def auto_run():
    if st.session_state.pop('auto_run', None) is not None and any(
            auth.can(p) for p in ('daily.edit', 'day.archive', 'changes.approve')):
        rerun_checks('The daily inputs changed')


def show_flash():
    for kind, msg in st.session_state.pop('flash', []):
        getattr(st, kind)(msg)


def facility_ids():
    df = pipeline.read_csv('data/bronze/facilities.csv')
    return sorted(df['facility_id'].unique().tolist()) if 'facility_id' in df else []


# Dropdowns for the coded columns, keeping any value already in the file so nothing is hidden.
def column_config(df):
    cfg = {}
    for c, opts in dict(ALLOWED, facility_id=facility_ids()).items():
        if c in df.columns:
            extra = sorted({v for v in df[c].dropna() if v and v not in opts})
            cfg[c] = st.column_config.SelectboxColumn(c, options=opts + extra)
    for c in ('birth_date', 'extract_date'):
        if c in df.columns:
            cfg[c] = st.column_config.TextColumn(c, help='YYYY-MM-DD')
    return cfg


def clean(df, drop=()):
    return df.drop(columns=list(drop), errors='ignore').fillna('').astype(str)


# Editable table of one day file. mark(row) -> text puts a read-only flag column in front, so the
# rows that need fixing stand out. run_date is read-only: saving keeps it for rows already there
# and gives a new row today's date, so a row added late to an earlier day shows when it was entered. Saving replaces the day in the database; the old version goes to its history.
def day_editor(name, key, add_columns=(), mark=None, source='edited in app'):
    df, malformed = store.read_day(name)
    for c in add_columns:
        if c not in df.columns:
            df[c] = ''
    flag = '⚠ needs fixing'
    if mark:
        df.insert(0, flag, [mark(r) for _, r in df.iterrows()])
    if malformed:
        st.warning(f'{len(malformed)} malformed row(s) in {name} can\'t be shown as columns and will be dropped on save: '
                   + ' | '.join(','.join(f) for f in malformed))
    cfg = column_config(df)
    if 'run_date' in df.columns:
        cfg['run_date'] = st.column_config.TextColumn('run_date', disabled=True,
                                                     help='When the row was entered. A new row gets today\'s date on save.')
    if mark:
        cfg[flag] = st.column_config.TextColumn(flag, disabled=True)
    edited = st.data_editor(df, key=key, num_rows='dynamic', width='stretch', hide_index=True, column_config=cfg)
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
                      name=name, raw=clean(edited, [flag]).to_csv(index=False), source=source)


# A patient_id that appears more than once in a day: tick copies, then merge, delete or re-ID them. What fits
# depends on how the copies differ (run_date, when a row was entered, isn't compared): identical copies are
# merged into one; copies that differ in one column hold a mistyped value, so the wrong copy is deleted;
# copies that share only the ID are different people, so one gets a new patient ID. Anything in between
# offers both. At least one copy always stays. Saving replaces the day; the old version goes to its history.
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
    if malformed:
        st.warning(f'{len(malformed)} malformed row(s) in {name} will be dropped on save: '
                   + ' | '.join(','.join(f) for f in malformed))
    picked = st.data_editor(rows.assign(select=False)[['select'] + list(df.columns)], key=f'{key}_pick',
                            hide_index=True, width='stretch', disabled=list(df.columns),
                            column_config={'select': st.column_config.CheckboxColumn('select', default=False)})
    chosen = list(picked.index[picked['select']])
    keeps_one = 0 < len(chosen) < len(rows)

    def save(out, what):
        auth.require('daily.edit')
        roster_change('write_day', f'Fix duplicate {pid} in {name} ({what})', f'Saved {name}: {what}.',
                      name=name, raw=clean(out).to_csv(index=False), source=f'duplicate {pid} fixed in app ({what})')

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
# date for every row. Returns the rows as they will be saved.
def day_table(date, key, prev=None, prev_label='', default_prefill=True):
    choices = ([f'Copy patients from the day before ({prev_label})'] if prev is not None else []) + ['Start empty']
    pick = st.radio('Start from', choices, key=f'{key}_start', horizontal=True, index=0 if default_prefill else len(choices) - 1)
    if prev is not None and pick.startswith('Copy'):
        base = prev.reindex(columns=DAY_COLUMNS).fillna('')
        st.caption('Prefilled from the day before — edit it to match the real census for this day '
                   '(remove discharged patients, add admissions).')
    else:
        base = pd.DataFrame(columns=DAY_COLUMNS)
    base['extract_date'] = pd.Timestamp(date).date().isoformat()
    edited = st.data_editor(base, key=f'{key}_{date}_{pick[:4]}', num_rows='dynamic', width='stretch',
                            hide_index=True, column_config=column_config(base))
    df = clean(edited)
    df['extract_date'] = pd.Timestamp(date).date().isoformat()
    return df


def stored_day_before(date):
    prev = store.files_by_date().get((pd.Timestamp(date) - timedelta(days=1)).date().isoformat())
    return (store.read_day(prev[0])[0], prev[0]) if prev else (None, '')


# New day entered row by row (also used to fill a missing day on Gates & run).
def entry_form(date, key, default_prefill=True):
    prev, label = stored_day_before(date)
    df = day_table(date, key, prev, label, default_prefill)
    opts = plan_note(store.plan_day(date), key)
    if st.button(f'Save {pd.Timestamp(date).date()}', key=f'{key}_save', type='primary', disabled=opts is None):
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


def ratio_bar(counts, unit):
    total = sum(counts.values())
    fig = go.Figure()
    for i, (label, n) in enumerate(counts.items()):
        fig.add_trace(go.Bar(x=[n / total * 100 if total else 0], y=[''], orientation='h', name=label,
                             marker=dict(color=SERIES[i % 3]),
                             text=f'{label} {n}', textposition='inside', insidetextanchor='middle',
                             textfont=dict(color='white'),
                             hovertemplate=f'{label}: {n} {unit} (%{{x:.0f}}%)<extra></extra>'))
    fig.update_layout(barmode='stack', height=95, margin=dict(l=0, r=0, t=0, b=30), showlegend=True,
                      legend=dict(orientation='h', y=-0.15, yanchor='top', x=0.5, xanchor='center', traceorder='normal',
                                  font=dict(size=11), bgcolor='rgba(0,0,0,0)'),
                      xaxis=dict(visible=False, range=[0, 100]), yaxis=dict(visible=False))
    st.plotly_chart(fig, width='stretch', config={'displayModeBar': False})


# Inline styles: Streamlit's markdown drops class attributes, so a stylesheet can't target them.
def hero(title, value, sub='', color=None):
    center = 'text-align:center;margin:0;'
    st.markdown(f'<p style="{center}font-size:.95rem;font-weight:600">{title}</p>'
                f'<p style="{center}font-size:2rem;font-weight:700;line-height:1.15;{f"color:{color};" if color else ""}">{value}</p>'
                + (f'<p style="{center}font-size:.78rem;opacity:.7">{sub}</p>' if sub else ''), unsafe_allow_html=True)


# ---------------------------------------------------------------- date picked in the sidebar
# One date for the whole app (Summary, Daily patients, What changed), from the first stored day to the last.
def date_picker():
    days = snapshot.available_dates()
    if not days:
        return
    first, last = pd.Timestamp(days[0]).date(), pd.Timestamp(days[-1]).date()
    # The date follows the latest day (so a newly added day shows up) until someone picks a date
    # themselves; "Go to the latest day" goes back to following it. A picked date outside the range (a
    # day was archived) would make the widget fail, so it falls back to the latest day too.
    picked = st.session_state.get('app_date_picked')
    if not picked or not first <= picked <= last:
        st.session_state.pop('app_date_picked', None)
        st.session_state['app_date'] = last

    def pick():
        st.session_state['app_date_picked'] = st.session_state['app_date']
    st.date_input('Date', min_value=first, max_value=last, key='app_date', on_change=pick,
                  help=f'Any date from {first} to {last}. Every page shows the data and changes as of this date.')
    if st.session_state.get('app_date_picked') and st.session_state['app_date'] != last:
        st.button(f'Go to the latest day ({last})', key='app_date_latest',
                  on_click=lambda: st.session_state.pop('app_date_picked', None))


def app_date():
    picked = st.session_state.get('app_date')
    if picked:
        return picked.isoformat()
    days = snapshot.available_dates()
    return days[-1] if days else pd.Timestamp.today().date().isoformat()


# ---------------------------------------------------------------- pages
# Each patient's coverage and region on their latest released daily row up to the date (rows the latest
# run held are skipped). Patients without one keep their silver values.
def as_of(pat, date, run):
    rows = store.query("SELECT patient_id, batch_date, coverage_type, region FROM daily_patients "
                       "WHERE batch_date <> 'MISSING' AND batch_date <= ? ORDER BY batch_date, row_num", [date])
    held = {(r['batch_date'], r['patient_id']) for r in (run or {}).get('review', {}).get('held_rows', [])}
    rows = rows[[(d, p) not in held for d, p in zip(rows['batch_date'], rows['patient_id'])]]
    latest = rows.drop_duplicates('patient_id', keep='last').set_index('patient_id')
    pat = pat.copy()
    for col in ('coverage_type', 'region'):
        pat[col] = [latest[col].get(p) or v if p in latest.index else v for p, v in zip(pat['patient_id'], pat[col])]
    return pat


def page_summary():
    run = store.latest_run()
    source = st.radio('Show', ['Latest pipeline run', 'Last released gold (DuckDB)'], horizontal=True, key='summary_src')
    if source.startswith('Latest'):
        adm = pipeline.read_csv('data/gold/decision_ready_admissions.csv')
        pat = pipeline.read_csv('data/silver/patients.csv')
        fac = pipeline.read_csv('data/silver/facilities.csv')
        status = run['status'] if run else None
        when = run['finished_at'] if run else None
    else:
        try:
            adm = store.query('SELECT * FROM gold_decision_ready_admissions')
            pat = store.query('SELECT * FROM gold_patients')
            fac = store.query('SELECT * FROM gold_facilities')
            info = store.query("SELECT run_id, started_at, status FROM pipeline_runs WHERE released ORDER BY started_at DESC LIMIT 1")
            status, when = info['status'][0], str(info['started_at'][0])
        except duckdb.Error:
            st.info('Nothing has been released yet. A GREEN or YELLOW run releases gold into DuckDB.')
            return
    if run is None and source.startswith('Latest'):
        st.info('No pipeline run from the app yet; the cards show the gold files currently on disk. '
                'Run the pipeline on the **Gates & run** page to refresh them.')
    elif status == 'FAILED' and source.startswith('Latest'):
        st.warning(f'⛔ The latest run did not rebuild gold ({run["stopped_at"]} did not succeed), so these cards show the '
                   'gold files from before it. See **Results & review**.')
    elif status == 'RED' and source.startswith('Latest'):
        st.error('⛔ The latest run is **RED**: medallion wrote no gold rows, so these cards show the last GREEN/YELLOW '
                 'release still in data/gold/decision_ready_admissions.csv. Review the run on **Results & review**.')
    if adm.empty:
        st.warning('data/gold/decision_ready_admissions.csv is empty.')
        return

    # As of the date picked in the sidebar: admissions up to that date, a stay counts as discharged only
    # if it ended before it (discharge_date is the last day in hospital), and coverage / region are each
    # patient's values on their latest released day up to it.
    date = app_date()
    adm = adm[adm['admit_date'] <= date].copy()
    if adm.empty:
        st.info(f'No gold admissions on or before {date}. Pick a later date in the sidebar.')
        return
    ended = (adm['discharge_date'].fillna('') != '') & (adm['discharge_date'].fillna('') < date)
    adm.loc[~ended, 'length_of_stay'] = ''
    pat = as_of(pat[pat['patient_id'].isin(adm['patient_id'])], date, run)
    names = dict(zip(fac.get('facility_id', []), fac.get('facility_name', [])))
    los = pd.to_numeric(adm['length_of_stay'], errors='coerce')
    open_stays = int(los.isna().sum())
    st.caption(f'As of **{date}** (change it in the sidebar). Release status is from the latest run.')

    c = st.columns(4)
    with c[0].container(border=True):
        hero('Release status', f'{STATUS_ICON.get(status, "")} {status or "—"}', f'run finished {str(when).replace("T", " ")[:16]}' if when else 'no app run yet',
             STATUS_COLOR.get(status))
    with c[1].container(border=True):
        hero('Gold admissions', len(adm), f'admitted by {date}')
    with c[2].container(border=True):
        hero('Patients', pat['patient_id'].nunique(), 'with a gold admission')
    with c[3].container(border=True):
        hero('In hospital', open_stays, f'on {date}')

    row1, row2 = st.columns(3), st.columns(3)
    with row1[0].container(border=True, height=250):
        hero('Avg length of stay', f'{los.mean():.1f} days' if los.notna().any() else '—',
             f'{int(los.notna().sum())} discharged before {date} · min {los.min():.0f} · max {los.max():.0f} · by type below'
             if los.notna().any() else 'no discharged stays yet')
        by_type = adm.assign(los=los).dropna(subset=['los']).groupby('admission_type')['los'].mean().round(1)
        if len(by_type):
            bar_chart(by_type.index.tolist(), by_type.tolist(), 'days avg')
    with row1[1].container(border=True, height=250):
        cov = pat['coverage_type'].value_counts().reindex(ALLOWED['coverage_type']).fillna(0).astype(int)
        changed = pipeline.read_json('outputs/coverage_summary.json').get('patients_who_changed_coverage')
        hero('Coverage', f'{cov.idxmax()}', f'most common · {changed} changed coverage' if changed is not None else 'most common')
        bar_chart(cov.index.tolist(), cov.tolist(), 'patients')
    with row1[2].container(border=True, height=250):
        types = adm['admission_type'].value_counts().reindex(ALLOWED['admission_type']).fillna(0).astype(int)
        hero('Elective : Emergency : Urgent', ' : '.join(str(v) for v in types), 'admissions by type')
        ratio_bar(types.to_dict(), 'admissions')
    with row2[0].container(border=True, height=250):
        sex = pat['sex'].value_counts().reindex(['M', 'F']).fillna(0).astype(int)
        hero('Male : Female', f'{sex["M"]} : {sex["F"]}', 'patients with a gold admission')
        ratio_bar({'Male': sex['M'], 'Female': sex['F']}, 'patients')
    with row2[1].container(border=True, height=250):
        f = adm['facility_id'].map(lambda x: names.get(x, x or 'blank')).value_counts()
        hero('Facility', f'{len(f)}', 'facilities · admissions per facility')
        bar_chart(f.index.tolist(), f.tolist(), 'admissions')
    with row2[2].container(border=True, height=250):
        reg = pat['region'].value_counts().reindex(ALLOWED['region']).fillna(0).astype(int)
        hero('Region', f'{reg.idxmax()}', 'most patients · patients per region')
        bar_chart(reg.index.tolist(), reg.tolist(), 'patients')

    if run:
        st.divider()
        day_changes(run, date)



# Who is in hospital on one date, using only the days up to it. No file names or paths here.
def daily_snapshot():
    dates = snapshot.available_dates()
    if not dates:
        st.info('No days yet. Add one on **Add a day** or **Historical ingest**.')
        return
    date = app_date()
    st.markdown(f'**Who is in hospital on {date}** (change the date in the sidebar)')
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
        st.dataframe(df, hide_index=True, width='stretch',
                     column_config={'Age': st.column_config.NumberColumn('Age', help='Age on the selected date'),
                                    'Previous admissions': st.column_config.NumberColumn(
                                        'Previous admissions', help='Earlier stays up to the selected date')})
        # Built in memory from the table above; nothing is written on the server. utf-8-sig so Excel
        # shows the status symbols correctly.
        st.download_button('Download daily snapshot (CSV)', df.to_csv(index=False).encode('utf-8-sig'),
                           file_name=f'patient_snapshot_{date}.csv', mime='text/csv', key='snapshot_download')
    st.caption('Counts and history use only days up to the selected date. ✅ Checked: the latest pipeline run released '
               'this row. ⛔ Held: the row failed a check, so the last checked values are shown instead (see **Results & '
               'review → Rows to review**). ⏳ Not checked yet: added or changed after the latest pipeline run.')


def page_daily():
    days = store.list_days()
    c = st.columns(4)
    c[0].metric('Days stored', len(days))
    c[1].metric('First date', days['batch_date'].min() if len(days) else '—')
    c[2].metric('Last date', days['batch_date'].max() if len(days) else '—')
    c[3].metric('Patient rows', int(days['row_count'].sum()) if len(days) else 0)
    tabs = st.tabs(['Days', 'Add a day', 'Historical ingest', 'View / edit a day'])
    with tabs[0]:
        daily_snapshot()
    with tabs[1]:
        st.caption(f'Days are stored in the database (`{store.DB_PATH.relative_to(ROOT)}`), which every pipeline step '
                   'reads. No CSV copy is kept; a replaced day\'s earlier version stays in its history (Admin).')
        how = st.radio('How', ['Upload CSVs', 'Enter rows on the page'], horizontal=True, key='add_how')
        if how.startswith('Upload'):
            ups = st.file_uploader('Day files, one per day (CSV with ' + ', '.join(DAY_COLUMNS) + '; run_date optional, '
                                   'today if left out). Pick several files to add several days at once.',
                                   type='csv', accept_multiple_files=True, key='add_upload')
            texts, source, opts, dates = {}, {}, {}, {}
            for n, up in enumerate(ups or []):
                text = up.getvalue().decode('utf-8-sig')
                df, malformed = store.parse_csv(text)
                date = store.batch_date(df)
                with st.container(border=True):
                    st.markdown(f'**{up.name}**')
                    st.dataframe(df, hide_index=True, width='stretch')
                    if date == MISSING:
                        st.error('No valid extract_date in this file, so it can\'t be placed on a day. Add extract_date '
                                 'and upload again. The other files can still be saved.')
                        continue
                    st.write(f'Batch date (most common extract_date): **{date}** · {len(df)} rows'
                             + (f' · {len(malformed)} malformed' if malformed else ''))
                    if date in texts:
                        st.error(f'{date} is also in {dates[date]}; only that file is used. Remove one of them.')
                        continue
                    texts[date], source[date], dates[date] = text, f'upload {up.name}', up.name
                    opts[date] = plan_note(store.plan_day(date), f'add_up_{n}')
            if texts:
                blocked = [d for d, o in opts.items() if o is None]
                if blocked:
                    st.caption('Confirm or fix ' + ', '.join(blocked) + ' above to save.')
                if st.button(f'Save {len(texts)} day(s)', type='primary', disabled=bool(blocked), key='add_up_btn'):
                    save_days(texts, source, opts)
        else:
            last = pd.to_datetime(days['batch_date'], errors='coerce').max() if len(days) else pd.Timestamp.today()
            nxt = (last + timedelta(days=1)).date()
            picked = st.date_input('Dates', value=(nxt, nxt), key='add_dates',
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
        if len(days):
            name = st.selectbox('Day file', days['file_name'], format_func=lambda n: f'{n} · {days.set_index("file_name").loc[n, "batch_date"]}')
            day_editor(name, f'view_{name}')
            if auth.can('day.archive'):
                with st.popover('Archive this day'):
                    st.write(f'Takes {name} out of the pipeline. It is kept in the archived days and can be restored; '
                             'nothing is deleted.')
                    if st.button('Archive', key=f'arch_{name}'):
                        auth.require('day.archive')
                        roster_change('archive_day', f'Archive {name}',
                                      f'Archived {name}. Restore it below under Archived days.',
                                      name=name, reason='archived from Daily patients')
        if auth.can('day.archive'):
            archived_days()


# Several past days at once: many day files, or one file holding many extract_dates.
def page_historical():
    st.write('Load past days in one go. Each day is saved as its own `dayN_patients.csv` (N counted from day 1) and in DuckDB.')
    mode = st.radio('Files are', ['One day per file', 'One file with many days (split by extract_date)'], key='hist_mode')
    ups = st.file_uploader('CSV files', type='csv', accept_multiple_files=True, key='hist_up')
    if not ups:
        return
    batches, problems = [], []
    for up in ups:
        text = up.getvalue().decode('utf-8-sig')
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
            ok = pd.to_datetime(df['extract_date'], format='%Y-%m-%d', errors='coerce').notna()
            if (~ok).any():
                problems.append(f'{up.name}: {int((~ok).sum())} row(s) without a valid extract_date skipped')
            for date, rows in df[ok].groupby('extract_date'):
                batches.append((date, rows.to_csv(index=False), up.name, len(rows)))
            if malformed:
                problems.append(f'{up.name}: {len(malformed)} malformed row(s) skipped')
    seen = {}
    for date, _, name, _ in batches:
        seen.setdefault(date, []).append(name)
    for date, names in seen.items():
        if len(names) > 1:
            problems.append(f'{date} appears in more than one upload ({", ".join(names)}); only the first is used')
    batches = sorted({b[0]: b for b in reversed(batches)}.values())
    for p in problems:
        st.warning(p)
    plan = []
    for date, _, name, n in batches:
        p = store.plan_day(date)
        plan.append({'date': date, 'rows': n, 'from': name, 'saved as': p['file_name'],
                     'action': p['error'] or ('replaces existing' if p['existing'] else
                                              f'before day 1: renumber +{p["shift"]}' if p['shift'] else 'new')})
    st.dataframe(pd.DataFrame(plan), hide_index=True, width='stretch')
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
        st.markdown(f'**{date} is in {len(names)} days.** Keep one; the others are archived (they can be restored).')
        cols = st.columns(len(names))
        for col, n in zip(cols, names):
            col.caption(n)
            col.dataframe(store.read_day(n)[0], hide_index=True, width='stretch')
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
        date = c1.date_input('extract_date for every row', key=f'nodate_{n}')
        if c2.button('Apply to all rows', key=f'nodate_go_{n}'):
            auth.require('daily.edit')
            df = store.read_day(n)[0]
            df['extract_date'] = date.isoformat()
            roster_change('write_day', f'Set extract_date of {n} to {date}', f'Set extract_date of {n} to {date}.',
                          name=n, raw=df.to_csv(index=False), source='extract_date set in app')
        day_editor(n, f'nodate_ed_{n}', add_columns=['extract_date'])
    for n, (date, rows) in g.data.get('wrong_day', {}).items():
        st.markdown(f'**{n} is {date}, but {len(rows)} row(s) are dated another day:** '
                    + ', '.join(f'row {r} {pid} ({d})' for r, pid, d in rows)
                    + '. If the row belongs to this day, set its date; if not, delete it in the table and add it to its own day.')
        if st.button(f'Set these rows to {date}', key=f'wrongday_go_{n}'):
            auth.require('daily.edit')
            df = store.read_day(n)[0]
            df.loc[df['extract_date'].str.strip().isin({d.isoformat() for _, _, d in rows}), 'extract_date'] = date
            roster_change('write_day', f'Set {len(rows)} row(s) in {n} to {date}', f'Set {len(rows)} row(s) in {n} to {date}.',
                          name=n, raw=df.to_csv(index=False), source='row dates set to the day in app')
        other = {d.isoformat() for _, _, d in rows}
        day_editor(n, f'wrongday_ed_{n}', mark=lambda row: 'dated another day' if str(row.get('extract_date', '')).strip() in other else '')


# Days taken out of the pipeline, with a restore button.
def archived_days():
    arch = store.archived()
    with st.expander(f'Archived days ({len(arch)})'):
        if arch.empty:
            st.caption('none')
            return
        st.dataframe(arch.drop(columns=['archive_id']), hide_index=True, width='stretch')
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
    st.subheader('Run the full pipeline')
    st.dataframe(pd.DataFrame([{'step': n, 'script': s, 'does': w, 'needs': ', '.join(nd), 'builds gold': core}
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
        run_pipeline()
        st.session_state['goto'] = 'Results & review'
        st.rerun()


def run_pipeline(label='Running pipeline…'):
    with st.status(label, expanded=True) as box:
        def on_step(i, name, step):
            if step['skipped']:
                box.write(f'⏭️ {i + 1}/{len(pipeline.STEPS)} {name} — skipped: {step["skipped"]}')
            else:
                box.write(f'{"✅" if step["returncode"] == 0 else "⛔"} {i + 1}/{len(pipeline.STEPS)} {name} ({step["seconds"]}s)')
        record = pipeline.run(on_step)
        box.update(label=f'Finished: {record["status"]}', state='complete' if record['status'] != 'FAILED' else 'error')
    return record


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


def run_confirmed_readmission():
    pid, date = st.session_state.pop('readmit_pending')
    auth.require('readmission.confirm')
    blocking = [g.title for g in gates.run_gates() if g.blocking and not g.passed]
    if blocking:
        st.error(f'{pid} on {date} was not confirmed: the pipeline can\'t run yet. Blocked by: '
                 + '; '.join(blocking) + '. Fix them on **Gates & run**.')
        return
    store.confirm_readmission(pid, date)
    record = run_pipeline(f'{pid} confirmed as readmitted on {date}. Running the full pipeline…')
    flash(f'{pid} on {date} confirmed as a real readmission. Pipeline run finished: {record["status"]}.')
    st.rerun()


# Run the full pipeline after a change (automatically, or from an issue card's button), so issues are
# re-checked and flags resolved without going to Gates & run. Blocked like the Gates & run button.
def rerun_checks(why):
    blocking = [g.title for g in gates.run_gates() if g.blocking and not g.passed]
    if blocking:
        st.warning(f'{why}, but the pipeline can\'t run yet. Blocked by: ' + '; '.join(blocking)
                   + '. Fix them on **Gates & run**; the pipeline runs again after the next change.')
        return
    record = run_pipeline(f'{why}. Running the full pipeline…')
    flash(f'Pipeline ran after the change: {STATUS_ICON.get(record["status"], "")} {record["status"]}. '
          'Issues that are gone are no longer listed.', 'success' if record['status'] != 'FAILED' else 'error')
    st.rerun()


def table(rows, note=None):
    df = pd.DataFrame(rows)
    if df.empty:
        st.caption('none')
        return df
    if note:
        meaning = df[note].map(lambda r: pipeline.explain(r)[0])
        todo = df[note].map(lambda r: pipeline.explain(r)[1])
        df = df.assign(meaning=meaning, what_to_do=todo)
    st.dataframe(df, hide_index=True, width='stretch')
    return df


# One card per patient issue (held rows and human-review flags merged), each with an inline editor
# for the source day file. The underlying records are shown unchanged at the bottom.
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
    held_n = sum(i['held'] for i in found)
    st.markdown(
        'Each issue below is **one daily row** for one patient. A held row is kept out of bronze and gold, '
        'but the patient\'s other valid daily rows and admissions are still included, and the held day still '
        'counts toward their stay. A row marked *released* only needs a look; nothing was held. A coverage-history '
        'issue is about the patient\'s whole history (*all days*).')
    if not found:
        st.success('No patient issues in this run.')
    else:
        c = st.columns(3)
        c[0].metric('Issues', len(found))
        c[1].metric('Rows held', held_n)
        c[2].metric('Patients', len({i['patient_id'] for i in found}))
        patients = sorted({i['patient_id'] for i in found})
        pick = st.selectbox('Patient', ['All patients'] + patients, key='issue_patient') if len(patients) > 1 else 'All patients'
        for n, i in enumerate(found):
            if pick != 'All patients' and i['patient_id'] != pick:
                continue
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
                    if auth.can('pipeline.run') and st.button('Run the pipeline now to re-check', key=f'recheck_{n}',
                                                              type='primary'):
                        auth.require('pipeline.run')
                        rerun_checks(f'{i["file"]} was corrected')
                st.markdown(i['explanation'])
                st.markdown(f'**To correct:** {i["correction"]}')
                if i['values']:
                    st.caption('Values in the held row: ' + ' · '.join(
                        f'{k} {v or "(blank)"}' for k, v in i['values'][0].items()))
                if i['rule'] == 're-added' and i['patient_id'] != 'whole day':
                    readmission_check(i, n)
                if auth.can('daily.edit') and i['rule'] == 'duplicate_patient_id' and i['file'] and store.has_day(i['file']):
                    duplicate_fixer(i['file'], i['patient_id'], f'dupfix_{n}_{i["file"]}')
                if auth.can('daily.edit') and i['file'] and store.has_day(i['file']) and \
                        st.toggle(f'Edit {i["file"]}', key=f'issue_edit_{n}'):
                    pid, rule = i['patient_id'], i['rule']
                    label = f'{rule} (changed, re-check pending)' if saved is not None else rule
                    day_editor(i['file'], f'issuefix_{n}_{i["file"]}', source=f'issue fixed in app ({rule})',
                               mark=lambda row: label if row.get('patient_id') == pid else '')
                    st.caption('Save, then run the pipeline again from **Gates & run** to re-check.')
    # Unresolved flags this run didn't raise: waiting for a person (no evidence they were fixed), or not
    # re-checked because the run didn't re-run their check over every day. Both stay visible here.
    shown = {flags.key(i['patient_id'], i['date'], i['rule']) for i in found}
    waiting = [f for k, f in tracked.items() if f['status'] == 'needs_review']
    stale = [f for k, f in tracked.items() if f['status'] == 'open' and k not in shown]
    if waiting:
        st.warning(f'{len(waiting)} flag(s) are no longer raised, but nothing shows they were fixed, so they still '
                   'need review. Resolve them on **Admin → Flags** once checked.')
        st.dataframe(pd.DataFrame([{'patient': f['patient_id'], 'data date': f['batch_date'], 'issue': f['rule'],
                                    'first flagged': str(f['first_flagged_at'])[:16],
                                    'open for': flags.open_for_text(f['opened_at']), 'why': f['review_note']}
                                   for f in waiting]), hide_index=True, width='stretch')
    if stale:
        st.warning(f'{len(stale)} open flag(s) from earlier runs were not re-checked by this run (it did not re-run '
                   'their check over every day), so they stay open. See **Admin → Pipeline steps**.')
        st.dataframe(pd.DataFrame([{'patient': f['patient_id'], 'data date': f['batch_date'], 'issue': f['rule'],
                                    'first flagged': str(f['first_flagged_at'])[:16],
                                    'open for': flags.open_for_text(f['opened_at'])} for f in stale]),
                     hide_index=True, width='stretch')
    if run['days_not_green'] or rv['held_stays'] or rv['review_queue']:
        st.divider()
    if rv['held_stays']:
        st.markdown('**Stays held whole** — every day of these stays was held, so the stay is not in bronze or gold yet')
        table(rv['held_stays'])
    if rv['review_queue']:
        st.markdown('**Medallion review queue** (`data/gold/review_queue.csv`)')
        table(rv['review_queue'], 'rule')
    with st.expander('Underlying records (unchanged)'):
        if run['days_not_green']:
            st.markdown('**Days that were not GREEN at intake**')
            st.dataframe(pd.DataFrame(run['days_not_green']).T, width='stretch')
        st.markdown('**Held rows** (`outputs/quarantine.csv`)')
        table(rv['held_rows'], 'reason')
        st.markdown('**Needs a person** (`outputs/human_review.csv`)')
        table(rv['human_review'], 'event')
        st.markdown('**Medallion quarantine** (`data/silver/quarantine.csv`)')
        table(rv['silver_quarantine'])
        st.markdown('**SCD quarantine** (`data/gold/scd2_coverage_history_quarantine.csv`)')
        table(rv['scd_quarantine'])


def run_events(run):
    if 'patient_events' in run:
        return run['patient_events']
    st.caption('This run is older than the patient-event view, so events are built from the current files.')
    return events.build()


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
    st.markdown('**Validation issues**')
    if found:
        df = pd.DataFrame(found)
        df.insert(4, 'what it means', df['rule'].map(lambda r: pipeline.explain(r)[0]))
        st.dataframe(df, hide_index=True, width='stretch')
        st.caption('Intake\'s held rows are explained one by one on *Rows to review*.')
    else:
        st.success('No validation issues in the audit trail.')
    if movements:
        st.caption(f'{len(movements)} patient(s) were not in every day file. That is normal between stays, not a data '
                   'problem; pick a date under *What changed* to see who moved that day.')
    with st.expander('Underlying audit records (unchanged)'):
        st.markdown('**Medallion audit trail** (`data/gold/audit_trail.csv`, validation + release gate)')
        table(medallion, 'rule')
        st.markdown('**SCD audit trail** (written by `scd_demo.py` before medallion overwrites the file)')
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


# The date picked in the sidebar: first the patients with a change that day (admitted, readmitted,
# transferred, coverage / region changed, discharged, or a held row), then all of that day's rows. A
# discharge is dated the last day in hospital, so it shows on the next day, the first one the patient
# is missing from, as a row with their last values. Rows sit on their extract_date (the day they
# describe); run_date shows when each was entered, and rows entered late on this date for earlier days
# are listed.
def day_changes(run, date):
    evs = run_events(run)
    days = snapshot.available_dates()
    shown = {}
    for e in evs:
        d = e['date']
        if e['event'] == 'Discharged':
            d = next((x for x in days if x > d), None)
        if d:
            shown.setdefault(d, []).append(e)
    if not days:
        st.caption('No days yet.')
        return
    day_evs = shown.get(date, [])
    change = {}
    for e in day_evs:
        change.setdefault(e['patient_id'], []).append(change_text(e))
    held = {(r['batch_date'], r['patient_id']): r['reason'] for r in run['review'].get('held_rows', [])}

    def with_change(rows):
        data = rows[[c for c in DAY_COLUMNS + ['run_date'] if c in rows.columns]].copy()
        data.insert(0, 'change', ['; '.join(change.get(p, []) + ([f'⛔ Held: {snapshot.label(held[(d, p)])}']
                                                             if (d, p) in held else []))
                                  for d, p in zip(rows['batch_date'], rows['patient_id'].fillna(''))])
        return data

    rows = store.query('SELECT * FROM daily_patients WHERE batch_date = ? ORDER BY row_num', [date])
    gone = [e for e in day_evs if e['event'] == 'Discharged']
    left = pd.DataFrame()
    if gone:
        left = store.query('SELECT * FROM daily_patients WHERE ' + ' OR '.join(
            ['(patient_id = ? AND batch_date = ?)'] * len(gone)) + ' ORDER BY row_num',
            [x for e in gone for x in (e['patient_id'], e['date'])]).drop_duplicates('patient_id', keep='last')
        # The discharge is only known from this day's file (the patient is missing from it), so the row is
        # dated this day and entered when this day's data was. The other values are the patient's last ones.
        entered = rows['run_date'].replace('', pd.NA).dropna() if 'run_date' in rows else pd.Series(dtype=str)
        left['extract_date'] = date
        left['run_date'] = entered.max() if len(entered) else date
    today = with_change(rows) if len(rows) else pd.DataFrame()
    changed = pd.concat([x[x['change'] != ''] for x in (today, with_change(left) if len(left) else pd.DataFrame())
                         if len(x)], ignore_index=True) if len(today) or len(left) else pd.DataFrame()

    st.markdown(f'**Changes on {date}** — {len(changed)} patient(s)')
    if date not in days:
        st.caption(f'There is no day file for {date}.')
    elif len(changed):
        st.dataframe(changed, hide_index=True, width='stretch')
    elif evs:
        st.caption('No admissions, discharges, transfers, coverage or region changes, or held rows on this date.')
    else:
        st.caption('No patient events in this run (bronze was not rebuilt).')

    if date in days:
        st.markdown(f'**All data on {date}** — {len(today)} patient(s) in hospital')
        st.dataframe(today, hide_index=True, width='stretch')
        if gone:
            st.caption(f'{", ".join(e["patient_id"] for e in gone)} left hospital the day before, so not in this day\'s data '
                       '(their last row is under Changes).')
    late = store.query("SELECT patient_id, batch_date FROM daily_patients WHERE run_date = ? AND batch_date <> ? "
                       "AND batch_date <> 'MISSING' ORDER BY batch_date, row_num", [date, date])
    if len(late):
        st.info(f'Entered on {date} for earlier dates (late entries, shown on their own date): '
                + ', '.join(f'{p} for {d}' for p, d in zip(late['patient_id'], late['batch_date'])) + '.')


def page_results():
    run = store.latest_run()
    if not run:
        st.info('No pipeline run yet. Run it from **Gates & run**.')
        return
    if auth.can('run.status'):
        run_status(run)
    # Each role sees only its tabs (auth.ROLES).
    shown = [(label, show) for label, perms, show in [
        ('Rows to review', ['issues.view'], lambda: rows_to_review(run)),
        ('Audit trail', ['audit.view'], lambda: audit_tab(run)),
        ('What changed', ['changes.view'], lambda: day_changes(run, app_date())),
        ('Change report', ['report.all', 'report.coverage'], lambda: change_report(run)),
        ('Coverage forms', ['forms.attach', 'forms.open', 'forms.verify'], lambda: coverage_form_upload(run)),
    ] if any(auth.can(p) for p in perms)]
    for tab, (_, show) in zip(st.tabs([label for label, _ in shown]), shown):
        with tab:
            show()


# The latest run's release status and counts, at the top of Results & review.
def run_status(run):
    status = run['status']
    head = f'{STATUS_ICON[status]} **{status}** · {run["run_id"]} · finished {run["finished_at"]}'
    if status == 'GREEN':
        st.success(head + '\n\nThe medallion release gate passed. Gold rows were written and **released** to DuckDB. '
                   'Any changes compared with the previous run are listed under *What changed*.')
    elif status == 'YELLOW':
        st.warning(head + '\n\nOnly MEDIUM issues (things a person should look at, nothing held). Gold rows were built and '
                   '**released**. Review the audit trail and the rows below.'
                   + (f'\n\nThese extra steps failed (gold itself is fine): **{", ".join(run["failed"])}** — see their logs on **Admin**.'
                      if run.get('failed') else ''))
    elif status == 'RED':
        st.error(head + '\n\nThe medallion release gate found at least one HIGH issue, so **no gold rows were written**: '
                 'data/gold/decision_ready_admissions.csv still holds the last GREEN/YELLOW release and nothing was released '
                 'to DuckDB. The review queue, audit trail and rows to review below are from this run. Fix the source and run again.')
    else:
        st.error(head + f'\n\n**{run["stopped_at"]}** did not succeed, so gold was not rebuilt and nothing was released. '
                 'Every step that didn\'t depend on it still ran: its results are below and each step\'s log is on **Admin**.'
                 + (f'\n\nFailed: {", ".join(run.get("failed", []))}.' if run.get('failed') else '')
                 + (f' Skipped: {", ".join(run.get("skipped", []))}.' if run.get('skipped') else ''))
    with st.expander('What RED / YELLOW / GREEN mean'):
        st.markdown('- ⛔ **RED** — a HIGH issue: rows were held (identity change, duplicate, bad value…). Not released; review and fix.\n'
                    '- ⚠️ **YELLOW** — MEDIUM issues only (re-admitted next day, previous row held, facility missingness drift). '
                    'Gold is built and released; the audit trail shows what to look at.\n'
                    '- ✅ **GREEN** — nothing to review. Gold is built and released; changes since the last run are still shown.\n'
                    '- The status is the **medallion release gate** (`data/gold/release_summary.json`), the check that '
                    'decides whether gold rows are written.\n'
                    '- **Intake** (`run_patient_tracking.py` checking each day file against the day before) has its own status. '
                    'Rows it holds are already kept out of bronze, so they don\'t block gold, but they are listed under '
                    '*Rows to review* for a person to resolve.')

    intake, gold = run.get('intake', {}), run.get('gold', {})
    held = run['review']['held_rows']
    if held:
        st.info(f'Intake is **{intake.get("release_status", "—")}**: {len(held)} row(s) from the day files were held and '
                'kept out of bronze. They don\'t affect the gold status above, but should be reviewed under *Rows to review*.')
    c = st.columns(4)
    c[0].metric('Intake status', intake.get('release_status', '—'))
    c[1].metric('Gold release gate', gold.get('release_status', '—'))
    c[2].metric('Gold rows', gold.get('gold_rows', '—'))
    c[3].metric('Held rows', len(run['review']['held_rows']))


# Every change to each patient's values over every stored day, with when it happened (during a stay or after a
# readmission) and how many times that field changed, in one table that is both shown and downloaded as CSV
# (built in memory; nothing is written). changes.report_table() sets the columns.
def change_report(run):
    st.markdown('Every time a patient\'s values changed across **every stored day**, one row per change. A change is a '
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
    df = changes.build(run, fields, trusted, everyone)
    found = df[df['field'] != '']
    m = st.columns(len(fields))
    for col, f in zip(m, fields):
        n = int((found['field'] == f).sum())
        col.metric(changes.LABELS[f], n,
                   help=f'{n} change(s) for {found.loc[found["field"] == f, "patient_id"].nunique()} patient(s)')
    if df.empty:
        st.caption('No changes in these fields.')
        return
    pick = st.selectbox('Patient', ['All patients'] + sorted(df['patient_id'].unique()), key='chg_patient')
    shown = changes.report_table(df if pick == 'All patients' else df[df['patient_id'] == pick])
    help_ = {'Old value last seen': 'Last day with the old value', 'New value first seen': 'First day with the new value',
             'When it changed': 'After readmission: discharged and readmitted between the two rows. '
                                'During the same stay: in hospital every day in between.',
             'Discharged on': 'Last day in hospital before leaving (as discharge_date in admissions)',
             'Readmitted on': 'First day back in hospital (as admit_date of the next stay)',
             'Times this field changed': 'How many times this field changed for this patient'}
    st.dataframe(shown, hide_index=True, width='stretch',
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
            c[1].download_button('Open PDF', coverage_forms.pdf(f.form_id), file_name=f.file_name, mime='application/pdf',
                                 key=f'{key}_{f.form_id}')


# Attach a completed Health Insurance Change Form (PDF) to one coverage change, and open stored forms. The
# upload is only stored with the change: nothing in the daily data, coverage history or outputs changes,
# and the pipeline doesn't run.
# Values on the form that come from the patient's record and are locked: facility, date of birth, patient ID,
# and previous and new coverage. row: the patient's values when the day isn't saved yet; otherwise their stored
# row on the day of the change. Fields with no value in the record are left out.
def record_values(change, row=None):
    pid = change['patient_id']
    if row is None:
        row = store.query('SELECT * FROM daily_patients WHERE patient_id = ? AND batch_date = ? ORDER BY row_num LIMIT 1',
                          [pid, change['changed_on']])
        row = row.iloc[0].to_dict() if len(row) else {}
    names = pipeline.read_csv('data/bronze/facilities.csv')
    names = dict(zip(names['facility_id'], names['facility_name'])) if 'facility_name' in names else {}
    as_day = lambda v: (lambda t: None if pd.isna(t) else t.date())(pd.to_datetime(v, format='%Y-%m-%d', errors='coerce'))
    rec = {'hospital': names.get(row.get('facility_id'), row.get('facility_id')), 'patient_dob': as_day(row.get('birth_date')),
           'patient_id': pid, 'old_type': change['old_value'], 'new_type': change['new_value']}
    return {k: v for k, v in rec.items() if v not in (None, '')}


FIELD_LABELS = {f: lbl for fields in change_form.SECTIONS.values() for f, lbl, _ in fields}


# Prefilled values that the form doesn't keep: ['Date of birth: the record says ..., the form says ...'].
# given holds the form's values (dates, or MM/DD/YYYY text as read from a PDF).
def record_mismatches(record, given):
    out = []
    for f, want in record.items():
        a, b = change_form.as_form_date(want).strip(), change_form.as_form_date(given.get(f)).strip()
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
    fmt = change_form.as_form_date
    if end and start <= end:
        out.append(f'The new coverage starts on **{fmt(start)}**, but the previous coverage ends on **{fmt(end)}**: they '
                   'overlap. The new coverage has to start after the previous coverage ends.')
    last = store.query('SELECT max(batch_date) AS d FROM daily_patients WHERE patient_id = ? AND trim(coverage_type) = ? '
                       'AND batch_date < ? AND batch_date <> \'MISSING\'',
                       [change['patient_id'], change['old_value'], change['changed_on']])['d'].iloc[0]
    if last and not pd.isna(last) and start <= pd.Timestamp(last).date():
        out.append(f'The roster shows {change["patient_id"]} on **{change["old_value"]}** until **{fmt(pd.Timestamp(last).date())}**, '
                   'so the new coverage can\'t start on or before that day.')
    return out


# When the policyholder is the patient ("Self"), their date of birth has to be the patient's.
def holder_problems(values):
    rel = str(values.get('relationship') or '').strip().lower()
    a, b = change_form.as_form_date(values.get('patient_dob')), change_form.as_form_date(values.get('holder_dob'))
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
        given = change_form.read(data)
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
# saying which. Section 5 is never shown: the Insurance Verifier completes it by deciding the case on Coverage
# verification. Returns (file name, PDF bytes, note) once submitted with the patient's full name (the only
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
        for section, fields in change_form.SECTIONS.items():
            if section.startswith('5.'):
                st.caption('Section 5 (hospital use only) is completed by the Insurance Verifier.')
                continue
            st.markdown(f'**{section}**')
            if section.startswith('4.'):
                c = st.columns(3)
                docs = {f for col, (f, lbl) in zip(c, change_form.DOCUMENTS.items())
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
    data = change_form.fill(values, docs)
    name = (f'{pid}_{change["old_value"]}_to_{change["new_value"]}_{change["changed_on"]}_filled_'
            f'{pd.Timestamp.now():%Y%m%d_%H%M%S}.pdf')
    return name, data, 'Filled in the app' + (f': {note.strip()}' if note.strip() else '')


# Fill out a form for a change already in the data (Coverage forms tab): it is stored with the change and sent
# to the Insurance Verifier as a case. The coverage record is not changed.
def fill_change_form(change, key):
    got = form_inputs(change, key, 'Create the form and send it to the Insurance Verifier')
    if got:
        auth.require('forms.attach')
        attach_and_submit(change, *got)


def attach_and_submit(change, name, data, note):
    try:
        fid = coverage_forms.save(change, name, data, note)
    except ValueError as e:
        st.error(str(e))
        return
    case_id = coverage_cases.submit(change, fid, auth.user())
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
        pid = st.selectbox('Patient', sorted(found['patient_id'].unique()), key='form_patient',
                           format_func=lambda p: f'{p} · {int((found["patient_id"] == p).sum())} coverage change(s)')
        mine = found[found['patient_id'] == pid].reset_index(drop=True)

        def describe(i):
            c = mine.loc[i]
            away = f' · discharged {c.discharged_on}, readmitted {c.readmitted_on}' if c.discharged_on else ''
            n = attached.get(coverage_forms.change_key(c), 0)
            return (f'{c.old_value} → {c.new_value} · changed on {c.changed_on} (last {c.old_value} {c.old_value_last_seen}){away}'
                    + (f' · {c.row_status}' if c.row_status != 'checked' else '') + (f' · 📄 {n} form(s)' if n else ''))
        i = st.radio('Coverage change this form is for', list(mine.index), format_func=describe, key=f'form_change_{pid}')
        change = mine.loc[i]
        st.dataframe(pd.DataFrame([{'patient': pid, 'old coverage': change.old_value, 'new coverage': change.new_value,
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
                    attach_and_submit(change, up.name, up.getvalue(), note)
        here = forms[[coverage_forms.change_key(f) == coverage_forms.change_key(change) for _, f in forms.iterrows()]] \
            if len(forms) else forms
        st.markdown(f'**Forms for this change ({len(here)})**')
        if here.empty:
            st.caption('none yet')
        _form_list(here, 'form_open')
        if auth.can('cases.verify'):
            st.caption('Verify a form, or send it back with a reason, on **Coverage verification**.')
    if len(forms) and auth.can('forms.open'):
        st.divider()
        live = {coverage_forms.change_key(c) for _, c in found.iterrows()}
        gone = forms[[coverage_forms.change_key(f) not in live for _, f in forms.iterrows()]]
        with st.expander(f'All uploaded forms ({len(forms)})'):
            st.dataframe(forms.assign(change_still_in_data=[coverage_forms.change_key(f) in live for _, f in forms.iterrows()]),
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
        st.info('No flags tracked yet. Flags are recorded from the next pipeline run on **Gates & run**.')
        return
    done = [c for c in str(sync.get('checked') or '').split(', ') if c]
    st.caption(f'Last compared with run {sync["run_id"]} · '
               + ('re-checked: ' + ' and '.join({'intake': 'intake', 'scd': 'coverage history (SCD)'}[c] for c in done)
                  if done else '⚠️ nothing re-checked: that run changed no flag\'s state'))
    if df.empty:
        st.success('No issue has been flagged since flag tracking started.')
        return
    patients = sorted(df['patient_id'].unique())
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
        st.dataframe(pd.DataFrame([dict(base(r), **{
            'what it means': pipeline.explain(r.rule)[0], 'row held': 'yes' if r.held else 'no',
            'open for': flags.open_for_text(r.opened_at), 'last seen': when(r.last_seen_at)})
            for r in open_.itertuples()]), hide_index=True, width='stretch')

    st.markdown('**Needs review** — no longer raised, but nothing shows they were fixed; still unresolved')
    if waiting.empty:
        st.caption('none')
    else:
        st.dataframe(pd.DataFrame([dict(base(r), **{'open for': flags.open_for_text(r.opened_at), 'why': r.review_note})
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
                        flags.resolve_manually(fid, note)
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
        st.dataframe(pd.DataFrame([dict(base(r), **{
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
        h = flags.history()
        h = h[h['flag_id'].isin(df['flag_id'])]
        reopened = h[h['event'] == 'reopened'].groupby('flag_id').size()
        label = {'open': 'Still open', 'needs_review': 'Needs review (unresolved)', 'resolved': 'Resolved'}
        method = {'correction': 'Correction verified', 'readmission_confirmed': 'Readmission confirmed',
                  'coverage_verified': 'Coverage verified',
                  'manual': 'Resolved by review'}
        st.dataframe(pd.DataFrame([{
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
            st.dataframe(h, hide_index=True, width='stretch')


# Pipeline steps, run history, ingest log and DuckDB queries, for troubleshooting.
# Row and summary-value differences in the output files, for troubleshooting (Admin only).
def file_changes(run):
    ch = run['changes']
    st.markdown(f'**Table-level changes** since the files before {run["run_id"]}')
    if not ch['tables'] and not ch['values']:
        st.success('Nothing changed compared with the files before this run.')
    for rel, d in ch['tables'].items():
        with st.expander(f'{rel} — +{len(d["added"])} added · −{len(d["removed"])} removed · ~{len(d["changed"])} changed values'):
            for part in ('added', 'removed', 'changed'):
                if d[part]:
                    st.caption(part)
                    st.dataframe(pd.DataFrame(d[part]), hide_index=True, width='stretch')
    if ch['values']:
        st.markdown('**Summary values that changed**')
        st.dataframe(pd.DataFrame([dict(file=f, **v) for f, vs in ch['values'].items() for v in vs]),
                     hide_index=True, width='stretch')


def page_admin():
    # Each role sees only its tabs: the Audit Reviewer gets Flags (read-only) and Run history.
    perm = {'Flags': 'flags.view', 'Run history': 'runs.view'}
    names = [n for n in ['Flags', 'Pipeline steps', 'File changes', 'Run history', 'Ingest log', 'Day history', 'Query DuckDB'] if auth.can(perm.get(n, 'admin.tools'))]
    tabs = dict(zip(names, st.tabs(names)))
    if 'Flags' in tabs:
        with tabs['Flags']:
            flag_tracking()
    if 'Pipeline steps' in tabs:
        with tabs['Pipeline steps']:
            run = store.latest_run()
            if not run:
                st.info('No pipeline run yet. Run it from **Gates & run**.')
            else:
                st.caption(f'Latest run {run["run_id"]} · {STATUS_ICON.get(run["status"], "")} {run["status"]} · '
                           f'finished {run["finished_at"].replace("T", " ")}')
                st.dataframe(pd.DataFrame([{'step': s['name'], 'result': step_result(s),
                                            'duration': '—' if s.get('skipped') else f'{s["seconds"]:.2f} s'}
                                           for s in run['steps']]), hide_index=True, width='content')
                with st.expander('Detailed logs (for troubleshooting)'):
                    for s in run['steps']:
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
    if 'File changes' in tabs:
        with tabs['File changes']:
            run = store.latest_run()
            if run:
                file_changes(run)
            else:
                st.info('No pipeline run yet.')
    if 'Run history' in tabs:
        with tabs['Run history']:
            st.dataframe(store.runs(), hide_index=True, width='stretch')
    if 'Ingest log' in tabs:
        with tabs['Ingest log']:
            st.dataframe(store.ingest_log(), hide_index=True, width='stretch')
    if 'Day history' in tabs:
        with tabs['Day history']:
            st.caption('Earlier versions of each day, kept whenever a day is replaced, edited or a migration conflict is resolved.')
            st.dataframe(store.versions(), hide_index=True, width='stretch')
    if 'Query DuckDB' in tabs:
        with tabs['Query DuckDB']:
            sql = st.text_area('SQL (read-only)', 'SELECT batch_date, count(*) AS patients, count(DISTINCT facility_id) AS facilities\n'
                               'FROM daily_patients GROUP BY 1 ORDER BY 1', height=110)
            st.caption('Tables: day_files, daily_patients, day_file_versions, archived_days, ingest_log, pipeline_runs, '
                       'flags, flag_events, flag_syncs, and gold_* once a run is released.')
            if st.button('Run query'):
                auth.require('admin.tools')
                try:
                    # Run inside a transaction that is always rolled back, so a query can't change anything
                    # (a separate read-only connection would clash with the app's read-write ones).
                    with store.connect() as con:
                        con.execute('BEGIN TRANSACTION')
                        try:
                            st.dataframe(con.execute(sql).df(), hide_index=True, width='stretch')
                        finally:
                            con.execute('ROLLBACK')
                except duckdb.Error as e:
                    st.error(str(e))


# ---------------------------------------------------------------- coverage verification
# Insurance verification cases (coverage_cases.py): the verifier's queue, cases sent back for correction, every
# case, and the log of submissions, decisions with reasons, resubmissions and pipeline reruns.
def page_cases():
    me = auth.user()
    st.markdown('Every coverage change comes here with its **Health Insurance Change Form**. Until it is verified, the '
                'changed rows are **held**: kept out of bronze, gold and the coverage history. The **Insurance Verifier** '
                'verifies it (the pipeline is then rerun, the rows are released and the person who sent it is told), or '
                'sends it back with a **reason**; it is then fixed and sent back. ⚠️ marks a patient whose coverage '
                'changed more than once.')
    every = coverage_cases.cases()
    c = st.columns(4)
    c[0].metric('Waiting for verification', int((every['status'] == 'awaiting_verification').sum()))
    c[1].metric('Sent back for correction', int((every['status'] == 'returned').sum()))
    c[2].metric('Verified', int((every['status'] == 'verified').sum()))
    c[3].metric('Patients with 2+ coverage changes', every.loc[every['multiple_changes'].fillna(False).astype(bool), 'patient_id'].nunique())
    if auth.can('cases.verify'):
        waiting = every[every['status'] == 'awaiting_verification']
        st.subheader(f'Waiting for verification ({len(waiting)})')
        if waiting.empty:
            st.caption('none')
        for case in waiting.to_dict('records'):
            case_card(case, 'verify')
    if auth.can('cases.resubmit'):
        back = every[(every['status'] == 'returned')
                     & ((every['created_by'] == me['username']) | auth.can('cases.verify'))]
        st.subheader(f'Sent back for correction ({len(back)})')
        if back.empty:
            st.caption('none')
        for case in back.to_dict('records'):
            case_card(case, 'fix')
    st.subheader('All cases')
    if every.empty:
        st.caption('none yet: a case is opened when someone saves a coverage change with its form.')
        return
    st.dataframe(pd.DataFrame([{'case': r.case_id, 'patient': r.patient_id, 'change': f'{r.old_value} → {r.new_value}',
                                'from': r.changed_on, 'status': coverage_cases.STATUS_LABEL.get(r.status, r.status),
                                'coverage changes': ('⚠️ ' if r.multiple_changes else '') + str(r.change_count),
                                'submitted by': r.created_name, 'last update': str(r.updated_at)[:16]}
                               for r in every.itertuples()]), hide_index=True, width='stretch')
    st.subheader('Verification log')
    st.caption('Every submission, decision (with its reason), resubmission (with what was fixed) and pipeline rerun.')
    st.dataframe(log_table(coverage_cases.log()), hide_index=True, width='stretch')


def log_table(ev):
    return pd.DataFrame([{'when': str(e.event_at)[:16], 'case': e.case_id, 'who': f'{e.actor_name} ({auth.role_label(e.actor_role)})',
                          'event': e.event, 'reason': e.reason or '', 'details': e.detail or '',
                          'status after': coverage_cases.STATUS_LABEL.get(e.status, e.status)}
                         for e in ev.itertuples()])


def case_card(case, mode):
    me, cid = auth.user(), case['case_id']
    with st.container(border=True):
        st.markdown(f'**{case["patient_id"]}: {case["old_value"]} → {case["new_value"]}** from {case["changed_on"]} · '
                    f'`{cid}` · sent by {case["created_name"]} ({auth.role_label(case["created_role"])})')
        if case['multiple_changes']:
            st.warning(f'⚠️ {case["patient_id"]}\'s coverage has changed {case["change_count"]} times. Check the whole '
                       'history (Results & review → Change report) before deciding.')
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
        forms = coverage_forms.all_forms()
        here = forms[[coverage_forms.change_key(f) == coverage_forms.change_key(case) for _, f in forms.iterrows()]] \
            if len(forms) else forms
        st.markdown(f'Forms ({len(here)}), newest first:')
        _form_list(here, f'case_{cid}')
        with st.expander(f'Log for this case ({len(ev)})'):
            st.dataframe(log_table(ev), hide_index=True, width='stretch')
        if mode == 'verify':
            verify_case(case, here)
        else:
            fix_case(case)


def verify_case(case, forms):
    me, cid = auth.user(), case['case_id']
    if me['username'] == case['created_by']:
        st.caption('You sent this change, so another person has to verify it.')
        return
    with st.form(f'decide_{cid}'):
        decision = st.radio('Decision', coverage_cases.DECISIONS, horizontal=True, key=f'dec_{cid}')
        reason = st.selectbox('Reason (required unless Verified)', coverage_cases.REASONS, index=None,
                              placeholder='Choose why it is not approved', key=f'dec_reason_{cid}')
        notes = st.text_area('Notes for the submitter (required for "Other")', key=f'dec_notes_{cid}', height=68)
        source = st.text_input('Verification source / reference (written on the form)', key=f'dec_source_{cid}')
        done = st.form_submit_button('Record decision', type='primary')
    if not done:
        return
    auth.require('cases.verify')
    reason = reason or ''
    try:
        coverage_cases.check_decision(cid, me, decision, reason if decision != 'Verified' else '', notes)
    except ValueError as e:
        st.error(str(e))
        return
    # Section 5 of the newest form is filled in with the decision (a copy; the original is kept).
    fid = None
    if len(forms):
        f = forms.iloc[0]
        try:
            data = change_form.verify(coverage_forms.pdf(f['form_id']),
                                      {'staff': me['name'], 'verified_date': pd.Timestamp.now().date(), 'source': source,
                                       'staff_notes': '; '.join(x for x in [reason if decision != 'Verified' else '',
                                                                            notes.strip()] if x)}, decision)
            fid = coverage_forms.save(f.to_dict(), f'{f["file_name"].removesuffix(".pdf")}_{decision.lower().replace(" ", "_")}_'
                                                   f'{pd.Timestamp.now():%Y%m%d_%H%M%S}.pdf', data,
                                      f'Section 5: {decision}, by {me["name"]} ({cid})')
        except ValueError:
            fid = None
    coverage_cases.decide(cid, me, decision, reason if decision != 'Verified' else '', notes, fid)
    if decision != 'Verified':
        flash(f'Sent {cid} back ({decision}): {reason}. {case["created_name"]} has been told.', 'info')
        st.rerun()
    # Verified: rerun the pipeline, then tell the submitter how it went.
    blocking = [g.title for g in gates.run_gates() if g.blocking and not g.passed]
    if blocking:
        coverage_cases.verified_and_rerun(cid, me, '', blocked='; '.join(blocking))
        flash(f'Verified {cid}. The pipeline could not be rerun (blocked by {"; ".join(blocking)}); '
              f'{case["created_name"]} has been told.', 'warning')
    else:
        record = run_pipeline(f'{cid} verified. Rerunning the pipeline…')
        coverage_cases.verified_and_rerun(cid, me, record['status'])
        flash(f'Verified {cid}. The pipeline was rerun ({record["status"]}) and {case["created_name"]} has been told.')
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
                st.session_state[f'fix_form_{cid}'] = (up.name, up.getvalue(), f'Corrected form for {cid}')
                st.rerun()
    fixed = st.text_area('What did you fix? (required)', key=f'fix_note_{cid}', height=68)
    if st.button('Send it back to the Insurance Verifier', type='primary', key=f'fix_send_{cid}'):
        auth.require('cases.resubmit')
        try:
            fid = None
            if ready:
                prior = coverage_forms.all_forms()
                prior = prior[[coverage_forms.change_key(f) == coverage_forms.change_key(case) for _, f in prior.iterrows()]] \
                    if len(prior) else prior
                seen = prior.iloc[0]['old_value_last_seen'] if len(prior) else ''
                fid = coverage_forms.save({**case, 'old_value_last_seen': seen}, *ready)
            coverage_cases.resubmit(cid, me, fixed, fid)
        except ValueError as e:
            st.error(str(e))
            return
        st.session_state.pop(f'fix_form_{cid}', None)
        flash(f'Sent {cid} back to the Insurance Verifier.', 'info')
        st.rerun()


# ---------------------------------------------------------------- approvals
# Maker/checker for roster rows entered before today (approvals.py): requests waiting for this person, their
# own requests, and every request with who asked, who decided and when.
def page_approvals():
    me = auth.user()
    st.markdown('Rows entered **today** can be added, changed and removed straight away. A change to a row entered '
                '**before today** (or archiving or restoring a day holding one) is a request until a second person '
                'approves it: an **Admin** approves a Receptionist\'s request, an **Audit Reviewer** approves an Admin\'s, '
                'and nobody approves their own. Approving saves the change and runs the pipeline.')
    label = lambda role: auth.role_label(role)
    when = lambda v: '' if v is None or pd.isna(v) else str(v)[:16]
    if auth.can('changes.approve'):
        waiting = [r for r in approvals.requests("WHERE status = 'pending'").to_dict('records') if approvals.can_decide(r, me)]
        st.subheader(f'Waiting for your approval ({len(waiting)})')
        if not waiting:
            st.caption('none')
        for r in waiting:
            rid = r['request_id']
            with st.container(border=True):
                st.markdown(f'**{r["summary"]}** · `{rid}` · {approvals.KINDS.get(r["kind"], r["kind"])} · requested by '
                            f'**{r["requested_name"]}** ({label(r["requested_role"])}) at {when(r["requested_at"])}')
                diff = approvals.preview(r)
                if diff is None:
                    st.warning('The day (or archived day) this request is for no longer exists, so it can\'t be approved.')
                elif diff.empty:
                    st.caption('No row values change.')
                else:
                    st.caption('Rows this change removes and adds (an edited row shows as one of each):')
                    st.dataframe(diff, hide_index=True, width='stretch')
                note = st.text_input('Note (required to reject)', key=f'apr_note_{rid}')
                c = st.columns([1, 1, 4])
                if c[0].button('Approve and save', key=f'apr_ok_{rid}', type='primary', disabled=diff is None):
                    auth.require('changes.approve')
                    try:
                        out = approvals.approve(rid, me, note)
                    except ValueError as e:
                        st.error(str(e))
                    else:
                        changed(f'Approved {rid} ({r["summary"]}): saved as {out}. Requested by {r["requested_name"]}, '
                                f'approved by {me["name"]}.')
                if c[1].button('Reject', key=f'apr_no_{rid}'):
                    auth.require('changes.approve')
                    try:
                        approvals.reject(rid, me, note)
                    except ValueError as e:
                        st.error(str(e))
                    else:
                        flash(f'Rejected {rid} ({r["summary"]}). Nothing was changed.', 'info')
                        st.rerun()
    if auth.can('daily.edit') or auth.can('day.archive'):
        st.subheader('Your requests')
        mine = approvals.requests('WHERE requested_by = ?', [me['username']])
        if mine.empty:
            st.caption('none')
        else:
            st.dataframe(pd.DataFrame([{'request': r.request_id, 'change': r.summary, 'requested at': when(r.requested_at),
                                        'status': r.status, 'approver': approvals.approver_label(r.requested_role),
                                        'decided by': r.decided_name or '', 'decided at': when(r.decided_at),
                                        'note': r.note or ''} for r in mine.itertuples()]), hide_index=True, width='stretch')
            pending = mine[mine['status'] == 'pending']['request_id'].tolist()
            if pending:
                c = st.columns([3, 1])
                rid = c[0].selectbox('Withdraw a waiting request', pending, key='apr_withdraw_pick')
                if c[1].button('Withdraw', key='apr_withdraw'):
                    try:
                        approvals.withdraw(rid, me)
                    except ValueError as e:
                        st.error(str(e))
                    else:
                        flash(f'Withdrew {rid}. Nothing was changed.', 'info')
                        st.rerun()
    if auth.can('changes.approve'):
        st.subheader('All change requests')
        every = approvals.requests()
        if every.empty:
            st.caption('none')
        else:
            st.dataframe(pd.DataFrame([{'request': r.request_id, 'change': r.summary, 'status': r.status,
                                        'requested by': f'{r.requested_name} ({label(r.requested_role)})',
                                        'requested at': when(r.requested_at),
                                        'decided by': f'{r.decided_name} ({label(r.decided_role)})' if r.decided_name else '',
                                        'decided at': when(r.decided_at), 'note': r.note or ''}
                                       for r in every.itertuples()]), hide_index=True, width='stretch')


# ---------------------------------------------------------------- layout
# Nothing is shown until someone signs in with a demo account (auth.py); each role then sees only its pages.
if not auth.user():
    auth.sign_in_page()
    st.stop()
PAGES = {'Summary': (page_summary, 'page.summary'), 'Daily patients': (page_daily, 'page.daily'),
         'Gates & run': (page_gates, 'page.gates'), 'Results & review': (page_results, 'page.results'),
         'Coverage verification': (page_cases, 'page.cases'), 'Approvals': (page_approvals, 'page.approvals'),
         'Admin': (page_admin, 'page.admin')}
allowed = [p for p, (_, perm) in PAGES.items() if auth.can(perm)]
if 'goto' in st.session_state:
    st.session_state['page'] = st.session_state.pop('goto')
if st.session_state.get('page') not in allowed:
    st.session_state['page'] = allowed[0]
with st.sidebar:
    st.title('🏥 Patient Pipeline')
    who = auth.user()
    st.caption(f'Signed in as **{who["name"]}** ({auth.role_label()})')
    if st.button('Sign out', key='sign_out'):
        auth.sign_out()
        st.rerun()
    notes = coverage_cases.notifications(who)
    new = int(notes['read_at'].isna().sum()) if len(notes) else 0
    with st.expander(f'🔔 Notifications ({new} new)', expanded=bool(new)):
        if notes.empty:
            st.caption('none')
        for r in notes.head(8).itertuples():
            st.markdown(('**🆕** ' if pd.isna(r.read_at) else '') + f'{r.message}  \n_{str(r.created_at)[:16]}_')
        if new and st.button('Mark all as read', key='notes_read'):
            coverage_cases.mark_read(who)
            st.rerun()
    page = st.radio('Go to', allowed, key='page', label_visibility='collapsed')
    if auth.can('changes.approve'):
        n = sum(approvals.can_decide(r, who) for r in approvals.requests("WHERE status = 'pending'").to_dict('records'))
        if n:
            st.warning(f'🔔 {n} change request(s) waiting for your approval (**Approvals**)')
    if auth.can('daily.view') or auth.can('changes.view'):
        date_picker()
    run = store.latest_run()
    if run and auth.can('run.status'):
        st.caption(f'Latest run: {STATUS_ICON[run["status"]]} {run["status"]} · {run["finished_at"].replace("T", " ")[:16]}')
st.header(page)
auto_run()
show_flash()
coverage_gate()
show, perm = PAGES[page]
auth.require(perm)
show()
