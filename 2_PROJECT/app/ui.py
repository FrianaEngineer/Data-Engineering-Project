# Shared look for the app's pages, from the design mockups in sample_screens/: status pills, task cards, the red
# "Fix needed" panel, "At a glance" numbers, the before/after diff table and coloured buttons. Colours and
# fonts for the whole app are in .streamlit/config.toml; this adds what a theme can't set.
# Streamlit gives a widget or container with a key the class st-key-<key>, so the stylesheet styles them by key
# prefix: a button whose key starts with uifix_ is red, uiok_ green, uino_ a red outline; a container whose key
# starts with card_ is a white card, cardfix_ a card with a red edge, alert_ the red panel, caseon_ the chosen case.
from datetime import datetime
from html import escape
import re

import pandas as pd
import streamlit as st

CSS = """
h1 {font-size: 28px !important; font-weight: 600 !important; letter-spacing: -0.01em; padding: 0 !important}
.pp-sub {color: #566378; margin: 2px 0 0}
.pp-pill {display: inline-flex; align-items: center; gap: 6px; padding: 3px 10px 3px 8px; border-radius: 999px;
          font-size: 13px; font-weight: 600; white-space: nowrap; line-height: 1.5; vertical-align: middle}
.pp-pill svg {width: 15px; height: 15px; flex: none}
.pp-fix {background: #FDE7E4; color: #8A1C12}
.pp-wait {background: #FCEFCB; color: #5E4100}
.pp-ok {background: #DDF2E4; color: #0D5427}
.pp-info {background: #E1EAFB; color: #173F8A}
.pp-off {background: #E8ECF1; color: #3A4659}
.pp-row {display: flex; gap: 10px; flex-wrap: wrap; align-items: center}
.pp-lbl {font-size: 13px; font-weight: 600; color: #3A4659; display: block; margin-bottom: 2px}
.pp-muted {color: #566378}
.pp-small {font-size: 14px}
.pp-mono {font-family: 'IBM Plex Mono', ui-monospace, monospace; font-size: 13.5px; white-space: nowrap}
.pp-title {font-weight: 600; font-size: 16px; margin: 0; overflow-wrap: anywhere}
.pp-h2fix {font-size: 19px; font-weight: 600; color: #8A1C12; margin: 0; overflow-wrap: anywhere}
.pp-stat {display: flex; flex-direction: column; gap: 6px}
.pp-stat .l {color: #566378; font-size: 14px}
.pp-stat .v {font-size: 26px; font-weight: 600; letter-spacing: -0.02em; line-height: 1.1}
.pp-stat .s {color: #566378; font-size: 13px}
.pp-check {display: flex; gap: 8px; align-items: flex-start; margin: 0 0 8px}
.pp-diff {display: grid; grid-template-columns: max-content max-content minmax(9em, 1fr) minmax(9em, 1fr);
          border: 1px solid #DCE2EA; border-radius: 10px; overflow-x: auto; background: #fff}
.pp-diff div {padding: 10px 14px; border-top: 1px solid #EDF0F4; overflow-wrap: normal; word-break: normal}
.pp-diff .pp-mono {white-space: nowrap}
.pp-diff .h {background: #F4F6F9; font-size: 13px; font-weight: 600; color: #3A4659; border-top: 0}
.pp-diff .old {background: #FDF0EE}
.pp-diff .new {background: #EEF8F1; font-weight: 600}
.pp-list {display: flex; align-items: center; gap: 16px; padding: 10px 0; border-top: 1px solid #EDF0F4; flex-wrap: wrap}
[class*="st-key-card_"], [class*="st-key-cardfix_"], [class*="st-key-caseon_"] {background: #fff; border-radius: 12px}
[class*="st-key-cardfix_"] {border-color: #E9A9A2 !important}
[class*="st-key-caseon_"] {border: 2px solid #1F5FD1 !important; background: #F5F8FE}
[class*="st-key-card_task_"], [class*="st-key-cardfix_task_"] {min-height: 210px}
[class*="st-key-card_task_"] > div:last-child, [class*="st-key-cardfix_task_"] > div:last-child {margin-top: auto}
[class*="st-key-card_stat_"] {min-height: 150px}
/* Cards in one row stretch to the tallest one. */
[data-testid="stHorizontalBlock"]:has(.pp-eq) {align-items: stretch}
[data-testid="stHorizontalBlock"]:has(.pp-eq) > [data-testid="stColumn"] > [data-testid="stVerticalBlock"],
[data-testid="stHorizontalBlock"]:has(.pp-eq) > [data-testid="stColumn"] > [data-testid="stVerticalBlock"] > [data-testid="stLayoutWrapper"],
[data-testid="stHorizontalBlock"]:has(.pp-eq) > [data-testid="stColumn"] > [data-testid="stVerticalBlock"] > [data-testid="stLayoutWrapper"] > [data-testid="stVerticalBlock"] {height: 100%}
[class*="st-key-alert_"] {border: 2px solid #D9483B; background: #FFF7F6; border-radius: 12px; padding: 20px 22px}
[class*="st-key-uifix_"] button {background: #B42318; border-color: #B42318; color: #fff}
[class*="st-key-uifix_"] button:hover {background: #951C13; border-color: #951C13; color: #fff}
[class*="st-key-uiok_"] button {background: #16703A; border-color: #16703A; color: #fff}
[class*="st-key-uiok_"] button:hover {background: #115C2F; border-color: #115C2F; color: #fff}
[class*="st-key-uino_"] button {background: #fff; color: #A3261B; border-color: #E3B5AF}
[data-testid="stSidebarNav"] a[aria-current="page"] span {font-weight: 600}
/* Read-only tables (ui.show). Text wraps only between whole words, never inside one; short values (dates, IDs,
   numbers, statuses) are made unbreakable by show(). Columns take the room their contents need, and a table still
   too wide for the page scrolls sideways inside its own box instead of squeezing the text. */
[data-testid="stTable"], [data-testid="stTable"] > div {overflow-x: auto}
[data-testid="stTable"] table {width: 100%; table-layout: auto}
[data-testid="stTable"] th, [data-testid="stTable"] td {white-space: normal; overflow-wrap: normal; word-break: normal;
    hyphens: manual; vertical-align: top; font-size: 14px; line-height: 1.4; padding: 6px 10px !important}
[data-testid="stTable"] th {font-weight: 600; color: #3A4659}
[data-testid="stTable"] td [data-testid="stMarkdownContainer"], [data-testid="stTable"] th [data-testid="stMarkdownContainer"],
[data-testid="stTable"] td p, [data-testid="stTable"] th p {display: block; max-width: none;
    overflow-wrap: normal !important; word-break: normal !important}
/* Ask the data: one answer card (question and pill, what it was read as, each part with its bars, where it was counted). */
.ask-q {display: flex; justify-content: space-between; gap: 12px; flex-wrap: wrap; align-items: center}
.ask-q .q {font-size: 15px; font-weight: 600; margin: 0; overflow-wrap: anywhere}
.ask-read {color: #566378; font-size: 13px; margin: 2px 0 0}
.ask-read em {font-style: normal; color: #3A4659; font-weight: 600}
.ask-msg {margin: 12px 0 0}
.ask-body {display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: 20px; margin-top: 16px;
           padding-top: 16px; border-top: 1px solid #EDF0F4}
.ask-ans {font-size: 19px; font-weight: 600; line-height: 1.35; margin: 0}
.ask-ans .pp-mono {font-size: 0.9em}
.ask-fig {display: flex; align-items: baseline; gap: 8px; margin-top: 6px}
.ask-fig .v {font-size: 26px; font-weight: 600; letter-spacing: -0.02em; line-height: 1.1}
.ask-fig .s {color: #566378; font-size: 13px}
.ask-bars {list-style: none; margin: 12px 0 0; padding: 0}
.ask-bars li {display: grid; grid-template-columns: minmax(84px, max-content) 1fr 3ch; gap: 10px; align-items: center;
              font-size: 14px; padding: 5px 0; margin: 0; border-top: 1px solid #EDF0F4}
.ask-bars li:first-child {border-top: 0}
.ask-bars .bar {display: block; height: 10px; border-radius: 3px; background: #7B93BF}
.ask-bars li.top .bar {background: #1F5FD1}
.ask-bars li.top .k {font-weight: 600}
.ask-bars .n {text-align: right; font-variant-numeric: tabular-nums}
.ask-how {margin-top: 16px; background: #F4F6F9; border-radius: 8px; padding: 10px 12px; font-size: 13px; color: #3A4659}
"""

_PATHS = {
    'fix': '<path d="M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/><path d="M12 9v4"/>'
           '<path d="M12 17h.01"/>',
    'wait': '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    'ok': '<circle cx="12" cy="12" r="9"/><path d="m8 12 3 3 5-6"/>',
    'info': '<circle cx="12" cy="12" r="9"/><path d="M12 11v5"/><path d="M12 8h.01"/>',
    'off': '<circle cx="12" cy="12" r="9"/><path d="m15 9-6 6"/><path d="m9 9 6 6"/>',
}
# The run status a pill shows for each pipeline status.
RUN_PILL = {'GREEN': ('ok', 'gold released'), 'YELLOW': ('wait', 'gold released, check the audit trail'),
            'RED': ('fix', 'gold not updated'), 'FAILED': ('fix', 'gold not rebuilt')}


# ---------------------------------------------------------------- tables
SHOW_ROWS = 15          # a longer table scrolls up and down inside a box of about this many rows
SHOW_MAX = 1000         # rows drawn at most (a query can return many more); the caption says so


SHORT = 22             # a value this long or shorter (a date, ID, number, status) is never broken across lines
NBSP, NB_HYPHEN = '\u00a0', '\u2011'


# A cell as shown: a hyphen between letters or digits never starts a new line (so 2026-11-15 or CASE_P001_2026-11-06
# stay whole, even inside a note), and a short value keeps its spaces from breaking too ("✅ Checked", "2026-11-15
# 10:36"). Longer text wraps between words. Only what is drawn changes; the data and downloads are untouched.
def _cell(v):
    if v is None or (not isinstance(v, (list, dict, tuple, set)) and pd.isna(v)):
        return ''
    if isinstance(v, float):
        v = f'{v:g}'
    elif isinstance(v, pd.Timestamp):
        v = str(v)[:19]
    if not isinstance(v, str):
        return v
    v = re.sub(r'(?<=\w)-(?=\w)', NB_HYPHEN, v)
    return v.replace(' ', NBSP) if len(v) <= SHORT else v


# A read-only table that stays readable: text wraps only between whole words, and dates, IDs, numbers and short
# statuses stay on one line (_cell); a table too wide for the page scrolls sideways inside its own box. Column names
# are shown with spaces for underscores. A table longer than SHOW_ROWS rows scrolls up and down inside its own box.
# Takes the same arguments as st.dataframe for the calls it replaced: width is ignored, and the help texts in a
# column_config are listed under the table (a wrapped table has no header tooltips). where: a column or container
# to draw in. The index is shown when it means something (hide_index not True and not a plain 0, 1, 2 ...).
def show(data, hide_index=None, width=None, column_config=None, where=None, height=None):
    df = data.copy() if isinstance(data, pd.DataFrame) else pd.DataFrame(data)
    box = where or st
    if df.empty:
        box.caption('none')
        return df
    if hide_index is not True and not isinstance(df.index, pd.RangeIndex):
        df = df.reset_index()
    shown = df.head(SHOW_MAX).astype(object).map(_cell)
    shown.columns = [str(c).replace('_', ' ') for c in shown.columns]
    if shown.columns.duplicated().any():
        shown.columns = [str(c) for c in df.columns]
    rows = height or (SHOW_ROWS if len(shown) > SHOW_ROWS else None)
    holder = box.container(height=int(rows * 38 + 48)) if rows else box.container()
    holder.table(shown, hide_index=True, border='horizontal')
    if len(df) > SHOW_MAX:
        box.caption(f'Showing the first {SHOW_MAX} of {len(df)} rows.')
    helps = [(str(c).replace('_', ' '), cfg.get('help')) for c, cfg in (column_config or {}).items()
             if isinstance(cfg, dict) and cfg.get('help')]
    if helps:
        with box.expander('What the columns mean'):
            st.markdown('\n'.join(f'- **{c}**: {h}' for c, h in helps))
    return df


# Editable tables can't wrap their cells, so each column gets a width that fits its label and its longest value
# (up to 420px), and a readable label (underscores as spaces). Columns are never squeezed below that: an editor
# wider than the page scrolls sideways inside itself, so no value is cut short. cfg: the editor's column_config,
# kept and extended; a column it already gives a width keeps it.
def fit_editor(df, cfg=None, labels=None):
    cfg = dict(cfg or {})
    want = {}
    for c in df.columns:
        label = (labels or {}).get(c, str(c).replace('_', ' '))
        vals = df[c].head(50)
        if vals.dtype == bool:
            want[c] = (label, 64)
            continue
        longest = max([len(str(v)) for v in vals if v is not None and not (isinstance(v, float) and pd.isna(v))] + [0])
        want[c] = (label, max(64, min(420, 8.5 * max(len(label), longest) + 36)))
    for c, (label, w) in want.items():
        conf = cfg.get(c)
        conf = dict(conf) if isinstance(conf, dict) else {}
        if 'width' not in conf or conf['width'] in (None, ''):
            conf['width'] = int(w)
        if conf.get('label') in (None, '', c):
            conf['label'] = label
        cfg[c] = conf
    return cfg


def inject():
    st.html(f'<style>{CSS}</style>')


def icon(kind):
    return (f'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" '
            f'stroke-linejoin="round" aria-hidden="true">{_PATHS[kind]}</svg>')


# HTML for one status pill. kind: fix, wait, ok, info or off. text is escaped.
def pill(kind, text, icon_kind=None):
    return f'<span class="pp-pill pp-{kind}">{icon(icon_kind or kind)}{escape(str(text))}</span>'


def pills(items):
    st.html('<div class="pp-row">' + ''.join(pill(k, t) for k, t in items) + '</div>')


# Markdown bold (**x**) to HTML, for messages written for st.markdown shown inside st.html.
def md(text):
    return re.sub(r'\*\*(.+?)\*\*', r'<strong>\1</strong>', escape(str(text)))


def header(title, subtitle=''):
    st.markdown(f'# {title}')
    if subtitle:
        st.html(f'<p class="pp-sub">{escape(subtitle)}</p>')


# One task: a white card with a pill, a title and one button at the bottom. Every task card is the same height
# (min-height in CSS), as is every stat card. Returns True when the button was clicked.
def task_card(task, key):
    style = {'fix': 'uifix_', 'wait': '', 'info': ''}[task['kind']]
    with st.container(border=True, key=f'{"cardfix" if task["kind"] == "fix" else "card"}_task_{key}'):
        st.html(pill(task['kind'], task['label']) + f'<p class="pp-title pp-eq" style="margin-top:10px">{escape(task["title"])}</p>')
        primary = task['kind'] == 'wait' and task['target'] == 'approvals' or task['target'] == 'daily'
        return st.button(task['button'], key=f'{style}task_{key}', type='primary' if primary and not style else 'secondary')


# Task cards in a grid, most urgent first. on_open(task) runs when one is clicked.
def task_grid(tasks, on_open, per_row=4):
    for start in range(0, len(tasks), per_row):
        cols = st.columns(per_row)
        for n, (col, t) in enumerate(zip(cols, tasks[start:start + per_row])):
            with col:
                if task_card(t, f'{start + n}'):
                    on_open(t)


# A one-line banner: "Your tasks" pill and a sentence, with an optional button. Returns True when clicked.
def task_banner(text, button=None, key='banner'):
    with st.container(border=True, key=f'card_{key}'):
        c = st.columns([5, 1.4] if button else [1], vertical_alignment='center')
        c[0].html(f'<div class="pp-row">{pill("wait", "Your tasks")}<p class="pp-title">{escape(text)}</p></div>')
        return bool(button) and c[1].button(button, key=f'{key}_go', type='primary', width='stretch')


# The red "Fix needed" panel: a title with a pill, what's wrong and what to do side by side (HTML), then the
# caller's buttons and a More information section. Returns the container so the caller can add buttons.
def fix_panel(title, wrong, todo, key, sub=''):
    box = st.container(key=f'alert_{key}')
    with box:
        st.html(f'<div style="display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap;align-items:center">'
                f'<p class="pp-h2fix">{escape(title)}</p>{pill("fix", "Needs fixing")}</div>'
                + (f'<p style="margin:8px 0 0">{sub}</p>' if sub else ''))
        c = st.columns(2)
        c[0].html(f'<span class="pp-lbl">What\'s wrong</span><div>{wrong}</div>')
        c[1].html(f'<span class="pp-lbl">What to do</span><div>{todo}</div>')
    return box


def stat(label, value, sub=''):
    with st.container(border=True, key=f'card_stat_{re.sub(r"[^a-z0-9]", "_", label.lower())}'):
        st.html(f'<div class="pp-stat pp-eq"><span class="l">{escape(label)}</span><span class="v">{escape(str(value))}</span>'
                + (f'<span class="s">{escape(sub)}</span>' if sub else '') + '</div>')


# The before/after table of approvals.field_diff(): Patient · Field · Now (struck through) · After.
def diff_table(rows, after='After approval'):
    if not rows:
        st.caption('No row values change.')
        return
    cell = lambda v: escape(str(v)) if str(v).strip() else '<span class="pp-muted">(blank)</span>'
    body = ''.join(
        f'<div class="pp-mono">{escape(r["patient_id"])}</div>'
        f'<div class="pp-mono">{"whole row" if r["field"] == "whole row" else escape(r["field"])}</div>'
        + (f'<div class="old"><s>{cell(r["old"])}</s></div><div class="new">Deleted</div>' if r['change'] == 'deleted' else
           f'<div class="old pp-muted">New row</div><div class="new">{cell(r["new"])}</div>' if r['change'] == 'added' else
           f'<div class="old"><s>{cell(r["old"])}</s></div><div class="new">{cell(r["new"])}</div>')
        for r in rows)
    st.html(f'<div class="pp-diff" role="table" aria-label="What changes"><div class="h">Patient</div>'
            f'<div class="h">Field</div><div class="h">Now</div><div class="h">{escape(after)}</div>{body}</div>')


def checks(items):
    st.html('<span class="pp-lbl">Automatic checks</span>' + ''.join(
        f'<div class="pp-check">{pill(k, {"ok": "Pass", "fix": "Fail", "wait": "Check"}[k])}<span>{md(t)}</span></div>'
        for k, t in items))


# ---------------------------------------------------------------- dates typed in tables
# Dates are typed as month/day/year (MM/DD/YYYY; 3/22/1949 works too) and nothing else: a table cell refuses any
# other format (MDY_PATTERN, for st.column_config.TextColumn(validate=...)). Days are stored, and read by the
# pipeline, as YYYY-MM-DD, so tables show stored dates as MM/DD/YYYY (to_entry) and from_entry turns them back
# on save. A stored value that isn't a real date is shown as it is, so nothing is changed silently.
DATE_COLUMNS = ('birth_date', 'extract_date')
MDY_PATTERN = r'^$|^(0?[1-9]|1[0-2])/(0?[1-9]|[12][0-9]|3[01])/[0-9]{4}$'


def to_entry(df):
    df = df.copy()
    for c in DATE_COLUMNS:
        if c in df.columns:
            iso = pd.to_datetime(df[c], format='%Y-%m-%d', errors='coerce')
            df[c] = iso.dt.strftime('%m/%d/%Y').where(iso.notna(), df[c])
    return df


def _from_mdy(v):
    try:
        return datetime.strptime(str(v).strip(), '%m/%d/%Y').date().isoformat()
    except ValueError:
        return v


def from_entry(df):
    df = df.copy()
    for c in DATE_COLUMNS:
        if c in df.columns:
            df[c] = df[c].map(_from_mdy)
    return df


# Month/day/year values that aren't real dates (02/30/1949), after from_entry, as 'column row N: value'.
# Saving is blocked while there are any.
def bad_dates(df):
    return [f'{c} row {i + 1}: {v}' for c in DATE_COLUMNS if c in df.columns
            for i, v in enumerate(df[c]) if re.fullmatch(r'\d{1,2}/\d{1,2}/\d{4}', str(v).strip())]
