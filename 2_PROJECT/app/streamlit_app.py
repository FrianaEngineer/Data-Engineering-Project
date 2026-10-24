# Streamlit front end for the 2_PROJECT pipeline.
# Run from the repo root:  uv run streamlit run 2_PROJECT/app/streamlit_app.py
#   Summary          hero cards from the latest run (or the last released gold in DuckDB)
#   Daily patients   the day files stored in DuckDB; add a day, ingest history, edit, query
#   Gates & run      gates that must pass before the full pipeline can run, with fixes on the page
#   Results & review release status, rows to review, audit trails, and what changed
from datetime import timedelta
from pathlib import Path
import io, sys

import duckdb
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent))
import store, gates, pipeline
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
# rows that need fixing stand out. Saving rewrites data/fixtures/<name> and DuckDB.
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
    if mark:
        cfg[flag] = st.column_config.TextColumn(flag, disabled=True)
    edited = st.data_editor(df, key=key, num_rows='dynamic', width='stretch', hide_index=True, column_config=cfg)
    if st.button(f'Save {name}', key=f'{key}_save', type='primary'):
        store.write_day(name, clean(edited, [flag]), source)
        flash(f'Saved {name} to data/fixtures and DuckDB.')
        st.rerun()


def plan_note(plan, key):
    st.caption(f'Will be saved as **data/fixtures/{plan["file_name"]}** and in DuckDB.')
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
    try:
        name = store.save_day(text, date, source, **opts)
        flash(f'Saved {date} as {name}.')
        st.rerun()
    except ValueError as e:
        st.error(str(e))


# New day entered row by row. extract_date is set to the chosen date for every row on save.
def entry_form(date, key, default_prefill=True):
    prev = store.files_by_date().get((pd.Timestamp(date) - timedelta(days=1)).date().isoformat())
    choices = (['Copy patients from the day before (' + prev[0] + ')'] if prev else []) + ['Start empty']
    pick = st.radio('Start from', choices, key=f'{key}_start', horizontal=True, index=0 if default_prefill else len(choices) - 1)
    if prev and pick.startswith('Copy'):
        base = store.read_day(prev[0])[0].reindex(columns=DAY_COLUMNS).fillna('')
        st.caption('Prefilled from the day before — edit it to match the real census for this day '
                   '(remove discharged patients, add admissions).')
    else:
        base = pd.DataFrame(columns=DAY_COLUMNS)
    base['extract_date'] = pd.Timestamp(date).date().isoformat()
    edited = st.data_editor(base, key=f'{key}_{date}_{pick[:4]}', num_rows='dynamic', width='stretch',
                            hide_index=True, column_config=column_config(base))
    opts = plan_note(store.plan_day(date), key)
    if st.button(f'Save {pd.Timestamp(date).date()}', key=f'{key}_save', type='primary', disabled=opts is None):
        df = clean(edited)
        df['extract_date'] = pd.Timestamp(date).date().isoformat()
        save_text(df.to_csv(index=False), date, 'entered in app', opts)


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


# ---------------------------------------------------------------- pages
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

    pat = pat[pat['patient_id'].isin(adm['patient_id'])]
    names = dict(zip(fac.get('facility_id', []), fac.get('facility_name', [])))
    los = pd.to_numeric(adm['length_of_stay'], errors='coerce')
    open_stays = int(los.isna().sum())

    c = st.columns(4)
    with c[0].container(border=True):
        hero('Release status', f'{STATUS_ICON.get(status, "")} {status or "—"}', f'run finished {str(when).replace("T", " ")[:16]}' if when else 'no app run yet',
             STATUS_COLOR.get(status))
    with c[1].container(border=True):
        hero('Gold admissions', len(adm), 'decision-ready rows')
    with c[2].container(border=True):
        hero('Patients', pat['patient_id'].nunique(), 'with a gold admission')
    with c[3].container(border=True):
        hero('Still in hospital', open_stays, 'no discharge_date yet')

    row1, row2 = st.columns(3), st.columns(3)
    with row1[0].container(border=True, height=250):
        hero('Avg length of stay', f'{los.mean():.1f} days' if los.notna().any() else '—',
             f'{int(los.notna().sum())} discharged · min {los.min():.0f} · max {los.max():.0f} · by type below'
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

    with st.expander('Data behind these cards'):
        st.dataframe(adm, hide_index=True, width='stretch')
        st.dataframe(pat, hide_index=True, width='stretch')


def page_daily():
    store.sync()
    days = store.list_days()
    c = st.columns(4)
    c[0].metric('Days stored', len(days))
    c[1].metric('First date', days['batch_date'].min() if len(days) else '—')
    c[2].metric('Last date', days['batch_date'].max() if len(days) else '—')
    c[3].metric('Patient rows', int(days['row_count'].sum()) if len(days) else 0)
    st.caption(f'Stored in DuckDB at `{store.DB_PATH.relative_to(ROOT)}` and as CSVs in `data/fixtures/` '
               '(the files the pipeline reads). Files added or removed in the folder by hand are picked up automatically.')

    tabs = st.tabs(['Days', 'Add a day', 'Historical ingest', 'View / edit a day', 'Ingest log', 'Query DuckDB'])
    with tabs[0]:
        st.dataframe(days, hide_index=True, width='stretch')
    with tabs[1]:
        how = st.radio('How', ['Upload a CSV', 'Enter rows on the page'], horizontal=True, key='add_how')
        if how.startswith('Upload'):
            up = st.file_uploader('Day file (CSV with ' + ', '.join(DAY_COLUMNS) + ')', type='csv', key='add_upload')
            if up:
                text = up.getvalue().decode('utf-8-sig')
                df, malformed = store.parse_csv(text)
                date = store.batch_date(df)
                st.dataframe(df, hide_index=True, width='stretch')
                if date == MISSING:
                    st.error('No valid extract_date in this file, so it can\'t be placed on a day. Add extract_date and upload again.')
                else:
                    st.write(f'Batch date (most common extract_date): **{date}** · {len(df)} rows'
                             + (f' · {len(malformed)} malformed' if malformed else ''))
                    opts = plan_note(store.plan_day(date), 'add_up')
                    if st.button('Save day', type='primary', disabled=opts is None, key='add_up_btn'):
                        save_text(text, date, f'upload {up.name}', opts)
        else:
            last = pd.to_datetime(days['batch_date'], errors='coerce').max() if len(days) else pd.Timestamp.today()
            date = st.date_input('Date', value=(last + timedelta(days=1)).date(), key='add_date')
            entry_form(date, 'add_manual')
    with tabs[2]:
        page_historical()
    with tabs[3]:
        if len(days):
            name = st.selectbox('Day file', days['file_name'], format_func=lambda n: f'{n} · {days.set_index("file_name").loc[n, "batch_date"]}')
            day_editor(name, f'view_{name}')
            with st.popover('Archive this day'):
                st.write(f'Moves {name} to `data/app_archive/` and removes it from DuckDB. Nothing is deleted.')
                if st.button('Archive', key=f'arch_{name}'):
                    dest = store.archive_day(name, 'archived from Daily patients')
                    flash(f'Moved {name} to {dest.relative_to(ROOT)}.')
                    st.rerun()
    with tabs[4]:
        st.dataframe(store.ingest_log(), hide_index=True, width='stretch')
    with tabs[5]:
        sql = st.text_area('SQL (read-only)', 'SELECT batch_date, count(*) AS patients, count(DISTINCT facility_id) AS facilities\n'
                           'FROM daily_patients GROUP BY 1 ORDER BY 1', height=110)
        st.caption('Tables: day_files, daily_patients, ingest_log, pipeline_runs, and gold_* once a run is released.')
        if st.button('Run query'):
            try:
                with duckdb.connect(str(store.DB_PATH), read_only=True) as con:
                    st.dataframe(con.execute(sql).df(), hide_index=True, width='stretch')
            except duckdb.Error as e:
                st.error(str(e))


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
        done, skipped = [], []
        for date, text, name, _ in batches:
            try:
                done.append(store.save_day(text, date, f'historical upload {name}', replace=replace, renumber=renumber))
            except ValueError as e:
                skipped.append(f'{date}: {e}')
        flash(f'Ingested {len(done)} day(s).' + (f' Skipped {len(skipped)}: ' + '; '.join(skipped) if skipped else ''),
              'success' if not skipped else 'warning')
        st.rerun()


def fix_dates(g):
    for d in g.data['missing']:
        st.markdown(f'**Missing {d}** — enter it here, or upload it on Daily patients → Add a day.')
        entry_form(d, f'fix_missing_{d}')
    for date, names in g.data['duplicates'].items():
        st.markdown(f'**{date} is in {len(names)} files.** Keep one; the others are moved to `data/app_archive/`.')
        cols = st.columns(len(names))
        for col, n in zip(cols, names):
            col.caption(n)
            col.dataframe(store.read_day(n)[0], hide_index=True, width='stretch')
        keep = st.radio('Keep', names, key=f'dup_keep_{date}', horizontal=True)
        if st.button(f'Archive the other file(s) for {date}', key=f'dup_go_{date}'):
            for n in names:
                if n != keep:
                    store.archive_day(n, f'duplicate of {keep} for {date}')
            flash(f'Kept {keep}; archived the rest.')
            st.rerun()
    for n in g.data['no_date']:
        st.markdown(f'**{n} has no valid extract_date.** Set it for every row, or edit the cells below.')
        c1, c2 = st.columns([2, 1])
        date = c1.date_input('extract_date for every row', key=f'nodate_{n}')
        if c2.button('Apply to all rows', key=f'nodate_go_{n}'):
            df = store.read_day(n)[0]
            df['extract_date'] = date.isoformat()
            store.write_day(n, df, 'extract_date set in app')
            flash(f'Set extract_date of {n} to {date}.')
            st.rerun()
        day_editor(n, f'nodate_ed_{n}', add_columns=['extract_date'])


def page_gates():
    store.sync()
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
    if st.button('▶ Run full pipeline', type='primary', disabled=bool(blocking)):
        with st.status('Running pipeline…', expanded=True) as box:
            def on_step(i, name, step):
                if step['skipped']:
                    box.write(f'⏭️ {i + 1}/{len(pipeline.STEPS)} {name} — skipped: {step["skipped"]}')
                else:
                    box.write(f'{"✅" if step["returncode"] == 0 else "⛔"} {i + 1}/{len(pipeline.STEPS)} {name} ({step["seconds"]}s)')
            record = pipeline.run(on_step)
            box.update(label=f'Finished: {record["status"]}', state='complete' if record['status'] != 'FAILED' else 'error')
        st.session_state['goto'] = 'Results & review'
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


def page_results():
    run = store.latest_run()
    if not run:
        st.info('No pipeline run yet. Run it from **Gates & run**.')
        return
    status = run['status']
    head = f'{STATUS_ICON[status]} **{status}** · {run["run_id"]} · finished {run["finished_at"]}'
    if status == 'GREEN':
        st.success(head + '\n\nThe medallion release gate passed. Gold rows were written and **released** to DuckDB. '
                   'Any changes compared with the previous run are listed under *What changed*.')
    elif status == 'YELLOW':
        st.warning(head + '\n\nOnly MEDIUM issues (things a person should look at, nothing held). Gold rows were built and '
                   '**released**. Review the audit trail and the rows below.'
                   + (f'\n\nThese extra steps failed (gold itself is fine): **{", ".join(run["failed"])}** — see *Steps & logs*.'
                      if run.get('failed') else ''))
    elif status == 'RED':
        st.error(head + '\n\nThe medallion release gate found at least one HIGH issue, so **no gold rows were written**: '
                 'data/gold/decision_ready_admissions.csv still holds the last GREEN/YELLOW release and nothing was released '
                 'to DuckDB. The review queue, audit trail and rows to review below are from this run. Fix the source and run again.')
    else:
        st.error(head + f'\n\n**{run["stopped_at"]}** did not succeed, so gold was not rebuilt and nothing was released. '
                 'Every step that didn\'t depend on it still ran — its output is below.'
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

    tabs = st.tabs(['Rows to review', 'Audit trail', 'What changed', 'Steps & logs', 'Run history'])
    with tabs[0]:
        rv = run['review']
        if run['days_not_green']:
            st.markdown('**Days that were not GREEN at intake**')
            st.dataframe(pd.DataFrame(run['days_not_green']).T, width='stretch')
        st.markdown('**Held rows** — kept out of bronze and gold (`outputs/quarantine.csv`)')
        held = table(rv['held_rows'], 'reason')
        st.markdown('**Needs a person** (`outputs/human_review.csv`)')
        table(rv['human_review'], 'event')
        st.markdown('**Stays held whole** (no released row in the stay)')
        table(rv['held_stays'])
        st.markdown('**Medallion review queue** (`data/gold/review_queue.csv`)')
        table(rv['review_queue'], 'rule')
        st.markdown('**Medallion quarantine** (`data/silver/quarantine.csv`) and **SCD quarantine** '
                    '(`data/gold/scd2_coverage_history_quarantine.csv`)')
        table(rv['silver_quarantine'])
        table(rv['scd_quarantine'])
        if not held.empty:
            st.divider()
            st.markdown('**Fix a held row in its source file**, then run the pipeline again.')
            opts = [f'{Path(r.source_file).name} · {r.patient_id} · {r.reason}' for r in held.itertuples()]
            pick = st.selectbox('Held row', range(len(opts)), format_func=lambda i: opts[i])
            r = held.iloc[pick]
            name = Path(r['source_file']).name
            meaning, todo = pipeline.explain(r['reason'])
            st.info(f'**{r["reason"]}** — {r["detail"]}\n\n{meaning} {todo}')
            if (store.FIXTURES / name).exists():
                day_editor(name, f'heldfix_{name}', source=f'held row fixed in app ({r["reason"]})',
                           mark=lambda row: f'held: {r["reason"]}' if row.get('patient_id') == r['patient_id'] else '')
    with tabs[1]:
        st.markdown('**Medallion audit trail** (`data/gold/audit_trail.csv`, validation + release gate)')
        table(run['audit'].get('medallion', []), 'rule')
        st.markdown('**SCD audit trail** (written by `scd_demo.py` before medallion overwrites the file)')
        table(run['audit'].get('scd', []), 'rule')
    with tabs[2]:
        ch = run['changes']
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
    with tabs[3]:
        st.dataframe(pd.DataFrame([{**{k: s.get(k) for k in ('name', 'script', 'returncode', 'seconds')},
                                    'skipped': s.get('skipped') or ''} for s in run['steps']]),
                     hide_index=True, width='stretch')
        for s in run['steps']:
            icon = '⏭️' if s.get('skipped') else ('✅' if s['returncode'] == 0 else '⛔')
            with st.expander(f'{icon} {s["name"]} — {s["script"]}', expanded=s['returncode'] not in (0, None)):
                if s.get('skipped'):
                    st.info(f'Skipped: {s["skipped"]}')
                    continue
                failed = [l for l in (s['stdout'] + s['stderr']).splitlines() if 'CHECK FAILED' in l or 'MISSING' in l]
                for l in failed:
                    st.error(l)
                st.code((s['stdout'] + ('\n' + s['stderr'] if s['stderr'] else '')).strip() or '(no output)', language=None)
    with tabs[4]:
        st.dataframe(store.runs(), hide_index=True, width='stretch')


# ---------------------------------------------------------------- layout
PAGES = {'Summary': page_summary, 'Daily patients': page_daily, 'Gates & run': page_gates, 'Results & review': page_results}
if 'goto' in st.session_state:
    st.session_state['page'] = st.session_state.pop('goto')
with st.sidebar:
    st.title('🏥 Patient Pipeline')
    page = st.radio('Go to', list(PAGES), key='page', label_visibility='collapsed')
    run = store.latest_run()
    if run:
        st.caption(f'Latest run: {STATUS_ICON[run["status"]]} {run["status"]} · {run["finished_at"].replace("T", " ")[:16]}')
st.header(page)
show_flash()
PAGES[page]()
