# The page shown before sign-in: what the data holds, in totals only. Anyone can open it, so it never shows a patient
# ID, a name or a row, and an issue is only named and counted (the rows are on Rows to review, after sign-in).
#   figures()  reads the database: core for patients and admissions, flags and the core's own checks for issues.
#              Nothing is stored: every visit shows the core as of the last released run. None when there is nothing
#              to show yet, or the database can't be reached, so the way to sign in always works.
#   page()     draws it. Headings that state a finding are written from the figures, so they can't go out of date.
# A return is an admission after an earlier one that ended; a transfer (admission_events) is not one. It counts at
# the hospital the patient came back to.
from base64 import b64encode
from collections import Counter
from html import escape
from pathlib import Path

import pandas as pd
import streamlit as st

import core_sync, duplicate_patients, store
from issues import issue_label

WINDOW = 30                # days: a return this soon after leaving, and "the last 30 days"
MONTHS = 6                 # how many months the admissions chart goes back
COVERAGE = ['Commercial', 'Medicaid', 'Medicare']
AGES = [('Under 35', 0, 34), ('35 to 49', 35, 49), ('50 to 64', 50, 64), ('65 and over', 65, 200)]
COLORS = ['#257de0', '#f47230', '#00b894', '#f2a600', '#ee7fac', '#008a17', '#6a4ce2', '#ec4647']   # one per hospital
BLUE = '#1F5FD1'
LOGO = Path(__file__).resolve().parent / 'logo.svg'


# ---------------------------------------------------------------- the figures

def _read():
    with core_sync.session() as c:
        if not core_sync.ready(c):
            return None
        out = {
            'facilities': c.df('SELECT facility_id, facility_name FROM core.facilities ORDER BY facility_id'),
            'patients': c.df('SELECT patient_id, birth_date, sex FROM core.patient_master'),
            'stays': c.df('SELECT admission_id, patient_id, facility_id, admit_date, discharge_date, admission_type '
                          'FROM core.admissions'),
            'coverage': c.df('SELECT admission_id, extract_date, coverage_type FROM core.daily_rows'),
            'moved': c.df("SELECT admission_id FROM core.admission_events WHERE event = 'transferred_in'"),
            'pending': c.df('SELECT admission_id, facility_id, missing_on FROM core.pending_discharges'),
            'core_reviews': c.one("SELECT count(*) FROM core.review_items WHERE status = 'open'"),
        }
    with store.connect() as con:
        out['flags'] = con.execute('SELECT patient_id, batch_date, rule, held, status FROM flags').df()
        out['duplicates'] = sum(p['status'] == 'open' for p in duplicate_patients.pairs(con))
    return out


def figures():
    try:
        raw = _read()
    except Exception:      # no database, or one that can't be reached: the page still opens, without figures
        return None
    return summarise(raw) if raw and len(raw['stays']) else None


def _age(born, on):
    return on.year - born.year - ((on.month, on.day) < (born.month, born.day))


def _short_names(names):
    """Hospital names without the words they all end in: North Public Medical Center -> North."""
    words = [n.split() for n in names]
    while len(words) > 1 and all(len(w) > 1 for w in words) and len({w[-1] for w in words}) == 1:
        words = [w[:-1] for w in words]
    return [' '.join(w) for w in words]


def summarise(raw):
    stays = raw['stays'].copy()
    for col in ('admit_date', 'discharge_date'):
        stays[col] = pd.to_datetime(stays[col])
    rows = raw['coverage'].assign(extract_date=pd.to_datetime(raw['coverage']['extract_date']))
    first, last = rows['extract_date'].min(), rows['extract_date'].max()
    at_admission = rows.sort_values('extract_date').groupby('admission_id')['coverage_type'].first()
    stays['coverage'] = stays['admission_id'].map(at_admission)
    stays['days'] = (stays['discharge_date'] - stays['admit_date']).dt.days
    stays = stays.sort_values(['patient_id', 'admit_date', 'admission_id'])

    # Each stay with the one before it, if the patient had left and was not just moved to another hospital.
    left = stays.groupby('patient_id')['discharge_date'].shift(1)
    back = stays[left.notna() & ~stays['admission_id'].isin(raw['moved']['admission_id'])].copy()
    back['away'] = (back['admit_date'] - left[back.index]).dt.days
    before = stays.groupby('patient_id')['admission_id'].shift(1)
    soon = set(before[back.index[back['away'] <= WINDOW]])
    # Only stays that ended WINDOW days before the last stored day have had the full time to be followed.
    followed = stays[stays['discharge_date'] <= last - pd.Timedelta(days=WINDOW)]
    hospitals_per_patient = stays.groupby('patient_id')['facility_id'].nunique()

    pending = raw['pending']
    inside = stays[stays['discharge_date'].isna() & ~stays['admission_id'].isin(pending['admission_id'])]
    months = [m for m in pd.period_range(first, last, freq='M')][-MONTHS:]
    in_month = stays['admit_date'].dt.to_period('M')
    ages = [_age(b, last) for b in pd.to_datetime(raw['patients']['birth_date']).dropna()]
    sexes = Counter(raw['patients']['sex'])

    hospitals = []
    for (fid, _), name in zip(raw['facilities'].itertuples(index=False), _short_names(raw['facilities']['facility_name'])):
        mine, returns = stays[stays['facility_id'] == fid], back[back['facility_id'] == fid]
        ended = mine['days'].dropna()
        hospitals.append({
            'name': name, 'admissions': len(mine), 'months': [int(((in_month == m) & (stays['facility_id'] == fid)).sum()) for m in months],
            'ended': len(ended), 'avg_stay': float(ended.mean()) if len(ended) else None,
            'longest': int(ended.max()) if len(ended) else None,
            'coverage': {c: int((mine['coverage'] == c).sum()) for c in COVERAGE},
            'away': sorted(int(d) for d in returns['away']), 'returned': returns['patient_id'].nunique(),
            'most_returns': int(returns['patient_id'].value_counts().max()) if len(returns) else 0})

    insurance = []
    for c in COVERAGE:
        of = followed[followed['coverage'] == c]
        who = of[of['admission_id'].isin(soon)]['patient_id']
        insurance.append({'name': c, 'stays': len(of), 'back': len(who),
                          'most_by_one': int(who.value_counts().max()) if len(who) else 0})
    insurance.sort(key=lambda i: -(i['back'] / i['stays'] if i['stays'] else 0))

    flags = raw['flags']
    open_flags, fixed = flags[flags['status'] != 'resolved'], flags[flags['status'] == 'resolved']
    held = lambda df: len(df[df['held'].astype(bool)].drop_duplicates(['patient_id', 'batch_date']))
    waiting = [(issue_label(rule), int(n)) for rule, n in open_flags['rule'].value_counts().items()]
    waiting += [(name, int(n)) for name, n in (('Discharge not confirmed', len(pending)),
                                             ('Row held by the core database\'s checks', raw['core_reviews']),
                                             ('Possible duplicate patient', raw['duplicates'])) if n]
    return {
        'first': first, 'last': last, 'patients': len(raw['patients']), 'admissions': len(stays), 'inside': len(inside),
        'age': round(sum(ages) / len(ages)) if ages else None, 'youngest': min(ages, default=None), 'oldest': max(ages, default=None),
        'ages': [(name, sum(lo <= a <= hi for a in ages)) for name, lo, hi in AGES],
        'men': sexes['M'], 'women': sexes['F'],
        'types': [(t, int(n)) for t, n in stays['admission_type'].value_counts().items()],
        'months': months, 'hospitals': hospitals, 'ended': int(stays['days'].notna().sum()),
        'returns': len(back), 'returned': back['patient_id'].nunique(), 'returns_soon': int((back['away'] <= WINDOW).sum()),
        'returned_lately': back[back['admit_date'] > last - pd.Timedelta(days=WINDOW)]['patient_id'].nunique(),
        'many_hospitals': int((hospitals_per_patient > 1).sum()),
        'insurance': insurance, 'followed': len(followed),
        'waiting': waiting, 'held_now': held(open_flags) + raw['core_reviews'],
        'fixed': [(issue_label(rule), int(n)) for rule, n in fixed['rule'].value_counts().items()],
        'fixed_total': len(fixed), 'fixed_held': held(fixed)}


# ---------------------------------------------------------------- words

def _n(n, word, many=None):
    return f'{n} {word if n == 1 else many or word + "s"}'


def _people(n):
    return _n(n, 'patient')


def _day(d, year=False):
    return f'{d.day} {d:%B}' + (f' {d.year}' if year else '')


# The names with the highest value, joined, so a tie is never shown as one winner. '' when every value is 0.
def _top(pairs):
    best = max((v or 0 for _, v in pairs), default=0)
    names = [n for n, v in pairs if best and v == best]
    return ' and '.join([', '.join(names[:-1]), names[-1]] if len(names) > 1 else names)


def _plural_verb(names, one, many):
    return many if ' and ' in names else one


def headings(f):
    h = f['hospitals']
    most = _top([(x['name'], x['admissions']) for x in h])
    longest = _top([(x['name'], round(x['avg_stay'] or 0, 1)) for x in h])
    rate = [(i['name'], i['back'] / i['stays'] if i['stays'] else 0) for i in f['insurance']]
    insured = _top(rate)
    kinds, held = len(f['waiting']), f['held_now']
    return {
        'admissions': f'{most} {_plural_verb(most, "admits", "admit")} the most patients',
        'stay': f'Patients stay longest at {longest}' if longest else 'Nobody has been discharged yet',
        'returns': ('No patient has come back yet' if not f['returns'] else
                    f'{_people(f["returned"])} came back, ' + (f'all within {WINDOW} days of leaving'
                                                               if f['returns_soon'] == f['returns'] else
                                                               f'{f["returns_soon"]} of {f["returns"]} times within {WINDOW} days of leaving')),
        'insurance': f'{insured} patients came back most often' if insured else 'Returns by insurance type',
        'issues': ('No issues are waiting for review' if not kinds else
                   (f'{_n(held, "row")} {"is" if held == 1 else "are"} held' if held else 'No rows are held')
                   + f', and {_n(kinds, "type of issue", "types of issue")} {"needs" if kinds == 1 else "need"} a person'),
    }


# ---------------------------------------------------------------- drawing

CSS = '''
.stMainBlockContainer:has(.st-key-wp_top) {max-width: none; padding: 0 0 40px; background: #fff}
.stApp:has(.st-key-wp_top) header[data-testid="stHeader"] {background: transparent}
.stMainBlockContainer:has(.st-key-wp_top) > div > [data-testid="stVerticalBlock"],
.stMainBlockContainer:has(.st-key-wp_top) > [data-testid="stVerticalBlock"] {gap: 0}
.st-key-wp_top {background: #162235; padding: 52px max(16px, calc((100% - 1160px) / 2)) 40px; gap: 20px}
.st-key-wp_end {background: #F3F5F8; padding: 0 max(16px, calc((100% - 1160px) / 2)) 48px}
.wp {color: #18212F; font-size: 16px; line-height: 1.55}
.wp * {box-sizing: border-box; min-width: 0}
.wp p {margin: 0; max-width: 68ch}
.wp .mute {color: #566378} .wp .small {font-size: 14px}
.wp h1, .wp h2 {letter-spacing: -.015em; text-wrap: balance; padding: 0; margin: 0}
.wp h1 {font-size: clamp(30px, 4.4vw, 48px) !important; line-height: 1.08; max-width: 19em; color: #fff}
.wp h2 {font-size: clamp(24px, 2.8vw, 32px); line-height: 1.16; font-weight: 600; margin-bottom: 8px; max-width: 25em}
.wp h3 {font-size: 17px; font-weight: 600; margin: 0; padding: 0}
.wp h4 {font-size: 14px; font-weight: 500; color: #566378; margin: 22px 0 4px; padding: 0}
.wp-band {padding: clamp(36px, 5vw, 64px) max(16px, calc((100% - 1160px) / 2))}
.wp-soft {background: #F3F5F8}
.wp-brand {display: flex; align-items: center; height: 44px}
.wp-hero {color: #C9D4E3} .wp-hero p {margin-top: 16px; font-size: 17px}
.wp-nums {display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 20px; margin: 30px 0 0}
.wp-nums span {display: block; color: #A9B7CA; font-size: 15px; line-height: 1.35}
.wp-nums b {display: block; color: #fff; font-size: clamp(34px, 4.4vw, 52px); font-weight: 600; line-height: 1.1; letter-spacing: -.025em}
.wp-key {display: flex; flex-wrap: wrap; gap: 6px 20px; font-size: 14px; margin-top: 18px}
.wp-key span {display: flex; align-items: center; gap: 8px}
.wp-key i {width: 12px; height: 12px; border-radius: 3px}
.wp-months {display: flex; margin-top: 30px} .wp-months > div {flex: 1; text-align: center}
.wp-months p {margin: 8px auto 0}
.wp-cols {display: flex; justify-content: center; align-items: flex-end; gap: 2px; height: 200px; border-bottom: 1px solid #C5CEDA}
.wp-cols div {width: min(24px, 26%); border-radius: 4px 4px 0 0; position: relative}
.wp-cols span {position: absolute; bottom: 100%; left: -10px; right: -10px; font-size: 15px; font-weight: 600}
.wp-two {display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: clamp(28px, 5vw, 72px)}
.wp-hosp {display: grid; grid-template-columns: repeat(auto-fit, minmax(min(240px, 100%), 1fr)); gap: clamp(24px, 3.5vw, 52px); margin-top: 30px}
.wp-hosp > div {border-top: 4px solid; padding-top: 16px}
.wp-big {font-size: clamp(34px, 3.8vw, 46px); font-weight: 600; letter-spacing: -.025em; line-height: 1.15}
.wp-big small {font-size: 17px; font-weight: 500; letter-spacing: 0}
.wp-row {display: grid; grid-template-columns: 7em minmax(0, 1fr) 2em; gap: 12px; align-items: center; padding: 5px 0; font-size: 15px}
.wp-row.wide {grid-template-columns: min(14em, 48%) minmax(0, 1fr) 2em} .wp-row.bare {grid-template-columns: minmax(0, 1fr) 2em}
.wp-row b {font-weight: 600; font-variant-numeric: tabular-nums}
.wp-bar {height: 14px} .wp-bar i {display: block; height: 100%; border-radius: 0 4px 4px 0}
.wp-rate {display: flex; justify-content: space-between; align-items: baseline; margin-top: 16px}
.wp-rate > b {font-size: 24px; font-weight: 600}
.wp-wait {display: grid; grid-template-columns: 1.6em minmax(0, 1fr); gap: 0 12px; align-items: center; margin-top: 12px;
          background: #FCEFCB; color: #5E4100; border-radius: 12px; padding: 14px 22px}
.wp-wait b {font-size: 32px; font-weight: 600} .wp-wait strong {font-size: 17px; font-weight: 600}
.wp-roles {display: grid; grid-template-columns: repeat(auto-fit, minmax(min(200px, 100%), 1fr)); gap: 26px; margin-top: 26px}
@media (max-width: 640px) {.wp-nums {grid-template-columns: repeat(2, minmax(0, 1fr))} .wp-two {grid-template-columns: minmax(0, 1fr)}}
'''


def _bar(value, most, color):
    width = value / most * 100 if most else 0
    return f'<div class="wp-bar"><i style="width:{width:.1f}%;background:{color}"></i></div>'


def _rows(pairs, color=BLUE, most=None, kind=''):
    most = most or max((v for _, v in pairs), default=0)
    return ''.join(f'<div class="wp-row {kind}"><span>{escape(str(name))}</span>{_bar(v, most, color)}<b>{v}</b></div>'
                   for name, v in pairs)


def _band(body, soft=False):
    return f'<div class="wp wp-band{" wp-soft" if soft else ""}">{body}</div>'


def _hospitals(f, card):
    return '<div class="wp-hosp">' + ''.join(
        f'<div style="border-color:{COLORS[i % len(COLORS)]}"><h3>{escape(h["name"])}</h3>{card(h, COLORS[i % len(COLORS)])}</div>'
        for i, h in enumerate(f['hospitals'])) + '</div>'


def _admissions(f, title):
    most = max((v for h in f['hospitals'] for v in h['months']), default=0) or 1
    key = ''.join(f'<span><i style="background:{COLORS[i % len(COLORS)]}"></i>{escape(h["name"])}</span>'
                  for i, h in enumerate(f['hospitals']))
    cols = ''
    for m, month in enumerate(f['months']):
        bars = ''.join(f'<div style="height:{h["months"][m] / most * 84:.1f}%;background:{COLORS[i % len(COLORS)]}">'
                       f'<span>{h["months"][m]}</span></div>' for i, h in enumerate(f['hospitals']))
        cols += (f'<div><div class="wp-cols">{bars}</div><p><b>{month.strftime("%B")}</b><br>'
                 f'<span class="mute small">{sum(h["months"][m] for h in f["hospitals"])} in total</span></p></div>')
    return _band(f'<h2>{escape(title)}</h2><p class="mute">Admissions per month at each hospital, up to {_day(f["last"])}.</p>'
                 f'<div class="wp-key">{key}</div><div class="wp-months">{cols}</div>')


def _stays(f, title):
    most = max((v for h in f['hospitals'] for v in h['coverage'].values()), default=0)

    def card(h, color):
        stay = (f'<div class="wp-big">{h["avg_stay"]:.1f} <small>days</small></div><p class="small mute">'
                f'{_n(h["ended"], "ended stay")}, longest {_n(h["longest"], "day")}</p>' if h['ended'] else
                '<p class="mute">No stay has ended yet</p>')
        return (f'<h4>Average length of stay</h4>{stay}<h4>Most common coverage</h4>'
                f'<h3>{_top(list(h["coverage"].items())) or "No admissions yet"}</h3>'
                + _rows(list(h['coverage'].items()), color, most))
    return _band(f'<h2>{escape(title)}</h2><p class="mute">Average length of stay counts the {_n(f["ended"], "stay")} that '
                 f'ended. Coverage is the type each patient had on admission.</p>' + _hospitals(f, card), soft=True)


def _returns(f, title):
    most = max((d for h in f['hospitals'] for d in h['away']), default=0)
    lately = (f'{_people(f["returned_lately"])} came back in the last {WINDOW} days of data.' if f['returned_lately'] else
              f'Nobody came back in the last {WINDOW} days of data.')
    many = (f'{_people(f["many_hospitals"])} {"was" if f["many_hospitals"] == 1 else "were"} admitted to more than one hospital.'
            if f['many_hospitals'] else 'No patient was admitted to more than one hospital.')

    def card(h, color):
        n = len(h['away'])
        if not n:
            return '<div class="wp-big">0 <small>returns</small></div><p class="mute">Nobody has come back here</p>'
        who = f'By {_people(h["returned"])}'
        if h['most_returns'] > 1:
            who += f', {"all" if h["returned"] == 1 else "one of them"} {h["most_returns"]} times'
        return (f'<div class="wp-big">{n} <small>{"return" if n == 1 else "returns"}</small></div><p class="mute">{who}</p>'
                '<h4>Days away before each return</h4>'
                + ''.join(f'<div class="wp-row bare">{_bar(d, most, color)}<b>{d}</b></div>' for d in h['away']))
    return _band(f'<h2>{escape(title)}</h2><p class="mute">{_n(f["returns"], "return")} in total. {lately} {many}</p>' + _hospitals(f, card))


def _insurance(f, title):
    body = ''
    for i in f['insurance']:
        rate = i['back'] / i['stays'] if i['stays'] else 0
        body += (f'<div class="wp-rate"><span><strong>{i["name"]}</strong> <span class="mute small">{i["back"]} of '
                 f'{_n(i["stays"], "stay")}</span></span><b>{int(rate * 100 + .5)}%</b></div>{_bar(rate, 1, BLUE)}')
    note = (f'Counts the {_n(f["followed"], "stay")} that ended at least {WINDOW} days before {_day(f["last"])}, so each had the '
            'full time to be followed.')
    top = f['insurance'][0]
    if top['most_by_one'] > 1:
        note += f' One patient accounts for {top["most_by_one"]} of the {top["back"]} {top["name"]} returns.'
    if f['followed'] < 100:
        note += ' The numbers are small, so the order can change.'
    return (f'<div><h2>{escape(title)}</h2><p class="mute">Share of stays followed by a return within {WINDOW} days, by coverage '
            f'on admission.</p>{body}<p class="small mute" style="margin-top:16px">{note}</p></div>')


def _who(f):
    return (f'<div><h2>Who the patients are</h2><p class="mute">{_n(f["men"], "man", "men")} and {_n(f["women"], "woman", "women")}.</p>'
            f'<h4>Age</h4>{_rows(f["ages"])}<h4>Type of admission</h4>{_rows(f["types"])}</div>')


def _issues(f, title):
    waiting = ''.join(f'<div class="wp-wait"><b>{n}</b><strong>{escape(name)}</strong></div>' for name, n in f['waiting'])
    fixed = ''
    if f['fixed_total']:
        fixed = (f'<div class="wp-two" style="margin-top:32px"><div><h3>Found and resolved since {_day(f["first"])}</h3>'
                 f'<p style="margin-top:8px">The checks raised {_n(f["fixed_total"], "issue")} that '
                 f'{"is" if f["fixed_total"] == 1 else "are"} now resolved. {_n(f["fixed_held"], "daily row")} '
                 f'{"was" if f["fixed_held"] == 1 else "were"} held until then.</p><p class="small mute" style="margin-top:12px">'
                 f'One row can have more than one issue.</p></div><div>{_rows(f["fixed"], kind="wide")}</div></div>')
    return _band(f'<h2>{escape(title)}</h2><p class="mute">A held row is left out of the figures above, and a patient whose discharge is '
                 'not confirmed is not counted as in hospital. The details are in Rows to review, after you sign in.</p>'
                 + waiting + fixed)


ROLES = [('Receptionist', 'Adds and corrects the daily patient list and attaches insurance forms.'),
         ('Insurance Verifier', 'Verifies insurance changes or sends them back with a reason.'),
         ('Audit Reviewer', 'Reviews the audit trail and decides on change requests.'),
         ('Admin', 'Sees the summary, asks the data questions, and runs the pipeline.')]


def _hero(f):
    intro = 'Patient Pipeline collects daily patient lists from hospitals and checks every row before it counts. All the data is synthetic.'
    nums = ''
    if f:
        intro += f' These figures cover {_day(f["first"], f["first"].year != f["last"].year)} to {_day(f["last"], True)}.'
        ages = f', from {f["youngest"]} to {f["oldest"]}' if f['age'] is not None else ''
        nums = '<div class="wp-nums">' + ''.join(f'<div><b>{v}</b><span>{label}</span></div>' for v, label in (
            (f['patients'], 'patients'), (f['admissions'], 'admissions'), ('—' if f['age'] is None else f['age'], 'average age' + ages),
            (f['inside'], f'in hospital on {_day(f["last"])}'))) + '</div>'
    return f'<div class="wp wp-hero"><h1>See who is in hospital, how long they stay, and who comes back</h1><p>{intro}</p>{nums}</div>'


def page(on_sign_in):
    """Draw the page. on_sign_in is called when either Sign in button is pressed."""
    f = figures()
    st.html(f'<style>{CSS}</style>')
    with st.container(key='wp_top'):
        with st.container(horizontal=True, horizontal_alignment='distribute', vertical_alignment='center'):
            logo = b64encode(LOGO.read_bytes()).decode()
            st.html(f'<div class="wp-brand"><img src="data:image/svg+xml;base64,{logo}" width="220" height="32" '
                    'alt="Patient Pipeline"></div>', width=220)
            st.button('Sign in', key='wp_sign_in', type='primary', on_click=on_sign_in)
        st.html(_hero(f))
    if f:
        h = headings(f)
        st.html(_admissions(f, h['admissions']) + _stays(f, h['stay']) + _returns(f, h['returns'])
                + _band(f'<div class="wp-two">{_insurance(f, h["insurance"])}{_who(f)}</div>', soft=True) + _issues(f, h['issues']))
    else:
        st.html(_band('<h2>No figures to show yet</h2><p class="mute">They appear here once daily patient lists have been added '
                      'and a pipeline run has released them.</p>'))
    st.html(_band('<h2>What you can do after signing in</h2><div class="wp-roles">' + ''.join(
        f'<div><h3>{name}</h3><p class="mute small">{does}</p></div>' for name, does in ROLES) + '</div>', soft=True))
    with st.container(key='wp_end'):
        st.button('Sign in', key='wp_sign_in_end', type='primary', on_click=on_sign_in)
