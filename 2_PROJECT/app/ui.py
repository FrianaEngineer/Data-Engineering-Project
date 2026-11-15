# Shared look for the app's pages, from the design mockups in sample_screens/: status pills, task cards, the red
# "Fix needed" panel, "At a glance" numbers, the before/after diff table and coloured buttons. Colours and
# fonts for the whole app are in .streamlit/config.toml; this adds what a theme can't set.
# Streamlit gives a widget or container with a key the class st-key-<key>, so the stylesheet styles them by key
# prefix: a button whose key starts with uifix_ is red, uiok_ green, uino_ a red outline; a container whose key
# starts with card_ is a white card, cardfix_ a card with a red edge, alert_ the red panel, caseon_ the chosen case.
from html import escape
import re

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
.pp-mono {font-family: 'IBM Plex Mono', ui-monospace, monospace; font-size: 13.5px; overflow-wrap: anywhere}
.pp-title {font-weight: 600; font-size: 16px; margin: 0; overflow-wrap: anywhere}
.pp-h2fix {font-size: 19px; font-weight: 600; color: #8A1C12; margin: 0; overflow-wrap: anywhere}
.pp-stat {display: flex; flex-direction: column; gap: 6px}
.pp-stat .l {color: #566378; font-size: 14px}
.pp-stat .v {font-size: 26px; font-weight: 600; letter-spacing: -0.02em; line-height: 1.1}
.pp-stat .s {color: #566378; font-size: 13px}
.pp-check {display: flex; gap: 8px; align-items: flex-start; margin: 0 0 8px}
.pp-diff {display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); border: 1px solid #DCE2EA;
          border-radius: 10px; overflow: hidden; background: #fff}
.pp-diff div {padding: 10px 14px; border-top: 1px solid #EDF0F4; overflow-wrap: anywhere}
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
