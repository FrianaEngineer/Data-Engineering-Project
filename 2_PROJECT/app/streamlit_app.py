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
import store, gates, pipeline, issues, events, snapshot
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
# rows that need fixing stand out. Saving replaces the day in the database; the old version goes to its history.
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
        flash(f'Saved {name}. The previous version is kept in its history.')
        st.rerun()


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



# Who is in hospital on one date, using only the days up to it. No file names or paths here.
def daily_snapshot():
    dates = snapshot.available_dates()
    if not dates:
        st.info('No days yet. Add one on **Add a day** or **Historical ingest**.')
        return
    date = st.selectbox('Date', list(reversed(dates)), index=0, key='snapshot_date')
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
                st.write(f'Takes {name} out of the pipeline. It is kept in the archived days and can be restored; '
                         'nothing is deleted.')
                if st.button('Archive', key=f'arch_{name}'):
                    store.archive_day(name, 'archived from Daily patients')
                    flash(f'Archived {name}. Restore it below under Archived days.')
                    st.rerun()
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
        st.markdown(f'**{date} is in {len(names)} days.** Keep one; the others are archived (they can be restored).')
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


# Import daily CSVs left from before the inputs moved into the database. A conflict needs a choice.
def fix_migration(g):
    files = g.data['files']
    conflicts = [f for f in files if f['status'] == 'conflict']
    keep = {}
    for f in conflicts:
        st.markdown(f'**{f["name"]}**: the CSV and the database version differ.')
        cols = st.columns(2)
        cols[0].caption('CSV file')
        cols[0].dataframe(store.parse_csv(f['path'].read_text())[0], hide_index=True, width='stretch')
        cols[1].caption('Database')
        cols[1].dataframe(store.read_day(f['name'])[0], hide_index=True, width='stretch')
        pick = st.radio(f'Keep for {f["name"]}', ['Choose…', 'CSV file', 'Database'], horizontal=True, key=f'mig_{f["name"]}')
        if pick != 'Choose…':
            keep[f['name']] = 'file' if pick == 'CSV file' else 'database'
    undecided = len(conflicts) - len(keep)
    st.caption('Each imported day is read back and compared byte for byte; the CSVs are then moved to '
               '`data/migration_backup_<time>/` (nothing is deleted).')
    if st.button('Import daily CSVs', type='primary', key='mig_go', disabled=bool(undecided)):
        report = store.migrate(keep)
        flash(f'Imported {sum(1 for r in report if "moved to" in r)} file(s) into the database.')
        st.rerun()
    if undecided:
        st.caption(f'Choose a version for {undecided} conflicting day(s) to enable the import.')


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
            try:
                name = store.restore_day(pick, **opts)
                flash(f'Restored {row["batch_date"]} as {name}.')
                st.rerun()
            except ValueError as e:
                st.error(str(e))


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
            if g.key == 'migrated':
                fix_migration(g)
            elif g.key == 'dates':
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


# One card per patient issue (held rows and human-review flags merged), each with an inline editor
# for the source day file. The underlying records are shown unchanged at the bottom.
def rows_to_review(run):
    rv = run['review']
    found = issues.build(rv, store.files_by_date())
    held_n = sum(i['held'] for i in found)
    st.markdown(
        'Each issue below is **one daily row** for one patient. A held row is kept out of bronze and gold, '
        'but the patient\'s other valid daily rows and admissions are still included, and the held day still '
        'counts toward their stay. A row marked *released* only needs a look; nothing was held.')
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
                badge = (f'⛔ Row held' + (f' ({i["held_copies"]} copies)' if i['held_copies'] > 1 else '')
                         if i['held'] else '⚠️ Released — check only')
                st.markdown(f'**{i["patient_id"]} · {i["date"]}** · {badge} · `{i["rule"]}`'
                            + (f' · {i["file"]}' if i['file'] else ''))
                st.markdown(i['explanation'])
                st.markdown(f'**To correct:** {i["correction"]}')
                if i['values']:
                    st.caption('Values in the held row: ' + ' · '.join(
                        f'{k} {v or "(blank)"}' for k, v in i['values'][0].items()))
                if i['file'] and store.has_day(i['file']) and \
                        st.toggle(f'Edit {i["file"]}', key=f'issue_edit_{n}'):
                    pid, rule = i['patient_id'], i['rule']
                    day_editor(i['file'], f'issuefix_{n}_{i["file"]}', source=f'issue fixed in app ({rule})',
                               mark=lambda row: f'{rule}' if row.get('patient_id') == pid else '')
                    st.caption('Save, then run the pipeline again from **Gates & run** to re-check.')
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


# Genuine validation issues first, then normal patient movements in plain words. The raw audit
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
    st.markdown('**Patient movements** — normal discharges and readmissions, not data-quality problems')
    if movements:
        st.dataframe(pd.DataFrame(movements), hide_index=True, width='stretch')
    else:
        st.caption('none')
    with st.expander('Underlying audit records (unchanged)'):
        st.markdown('**Medallion audit trail** (`data/gold/audit_trail.csv`, validation + release gate)')
        table(medallion, 'rule')
        st.markdown('**SCD audit trail** (written by `scd_demo.py` before medallion overwrites the file)')
        table(scd, 'rule')


def changes_tab(run):
    evs = run_events(run)
    prev = store.previous_run(run['run_id'])
    before = {tuple(sorted(e.items())) for e in (prev or {}).get('patient_events', [])}
    st.markdown('**Patient events**')
    if evs:
        df = pd.DataFrame(evs)
        df.insert(3, 'what happened', [events.sentence(e) for e in evs])
        if prev and 'patient_events' in prev:
            df.insert(0, 'since last run', ['🆕 new' if tuple(sorted(e.items())) not in before else '' for e in evs])
            new_n = int((df['since last run'] != '').sum())
            only_new = st.toggle(f'Only what\'s new since the previous run ({new_n})', value=new_n > 0, key='events_new')
            if only_new:
                df = df[df['since last run'] != '']
        kinds = st.multiselect('Event', list(events.ORDER), default=list(events.ORDER), key='events_kind')
        df = df[df['event'].isin(kinds)]
        st.dataframe(df[[c for c in ['since last run', 'date', 'patient_id', 'event', 'what happened', 'previous', 'new',
                                     'detail', 'note'] if c in df.columns]], hide_index=True, width='stretch')
        if not len(df):
            st.caption('No events match.')
    else:
        st.caption('No patient events (bronze was not rebuilt in this run).')

    ch = run['changes']
    st.markdown('**Table-level changes** since the files before this run')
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

    tabs = st.tabs(['Rows to review', 'Audit trail', 'What changed'])
    with tabs[0]:
        rows_to_review(run)
    with tabs[1]:
        audit_tab(run)
    with tabs[2]:
        changes_tab(run)


def step_result(step):
    if step.get('skipped'):
        return '⏭️ Skipped'
    return '✅ Passed' if step['returncode'] == 0 else '⛔ Failed'


# Pipeline steps, run history, ingest log and DuckDB queries, for troubleshooting.
def page_admin():
    tabs = st.tabs(['Pipeline steps', 'Run history', 'Ingest log', 'Day history', 'Query DuckDB'])
    with tabs[0]:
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
    with tabs[1]:
        st.dataframe(store.runs(), hide_index=True, width='stretch')
    with tabs[2]:
        st.dataframe(store.ingest_log(), hide_index=True, width='stretch')
    with tabs[3]:
        st.caption('Earlier versions of each day, kept whenever a day is replaced, edited or a migration conflict is resolved.')
        st.dataframe(store.versions(), hide_index=True, width='stretch')
    with tabs[4]:
        sql = st.text_area('SQL (read-only)', 'SELECT batch_date, count(*) AS patients, count(DISTINCT facility_id) AS facilities\n'
                           'FROM daily_patients GROUP BY 1 ORDER BY 1', height=110)
        st.caption('Tables: day_files, daily_patients, day_file_versions, archived_days, ingest_log, pipeline_runs, '
                   'and gold_* once a run is released.')
        if st.button('Run query'):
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


# ---------------------------------------------------------------- layout
PAGES = {'Summary': page_summary, 'Daily patients': page_daily, 'Gates & run': page_gates, 'Results & review': page_results,
         'Admin': page_admin}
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
