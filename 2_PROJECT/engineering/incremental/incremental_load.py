# Added support for processing all daily patient files in order.
# Records field changes, new patients, discharges, and returns.
# Holds batches with missing columns and quarantines duplicate or invalid rows,
# birth-date/sex changes, coverage reversals on consecutive processed days, and
# coverage changes still waiting for the Insurance Verifier.
# Saves change history, human-review flags, trusted rows, and a release summary.
# Preserves both identical duplicate rows in quarantine without adding copies on reruns.
from pathlib import Path
import pandas as pd
import json
import argparse
import re
import sys

# Find the main project folder, two levels above this script's folder.
ROOT = Path(__file__).resolve().parents[2]

# Load the shared patient checks from the engineering folder.
sys.path.insert(0, str(ROOT / 'engineering'))
from patient_checks import MISSING, as_text, as_date, batch_date, duplicate_status, check_rows, read_batch, day_files
import daily_inputs
from rows_to_check import Part

# By default every day in the daily inputs (DuckDB, see daily_inputs.py) is loaded in day order.
# --folder loads the dayN_patients.csv files of a folder instead (for example a test_files folder).
# --previous and --incoming load just one pair: a day's label (data/fixtures/dayN_patients.csv) is read
# from the daily inputs, any other path as that file.
# --only checks just the rows the quick check asks for (rows_to_check.py), with the same rules.
parser = argparse.ArgumentParser()
parser.add_argument('--folder')
parser.add_argument('--previous')
parser.add_argument('--incoming')
parser.add_argument('--only')
args = parser.parse_args()
part = Part(args.only) if args.only else None
OUT = part.out if part else ROOT / 'outputs'

# Patients back the day after a discharge whom a person confirmed as a real readmission (in the app),
# as {(patient_id, date)}. None for test folders, which aren't in the daily inputs.
confirmed = part.confirmed if part else set() if args.folder or not daily_inputs.database_exists() else daily_inputs.confirmed_readmissions()

# Coverage changes waiting for the Insurance Verifier (the app's coverage_cases), as {(patient_id, date): case}.
# Those rows are held (coverage_unverified) until the change is verified. None for test folders.
unverified = part.unverified if part else {} if args.folder or not daily_inputs.database_exists() else daily_inputs.unverified_coverage_rows()

# Held rows a reviewer accepted as they are (in the app), as {(patient_id, date, rule): row fingerprint}. Such a row
# is released instead of held while its values are unchanged. None for test folders.
accepted = part.accepted if part else {} if args.folder or not daily_inputs.database_exists() else daily_inputs.accepted_rows()


def not_accepted(k, date, row, held):
    """The holds in held that a reviewer hasn't accepted for this exact row."""
    values = {c: as_text(row.get(c)) if c != 'patient_id' else k for c in daily_inputs.ROW_KEY_COLUMNS}
    values = {c: ('' if v == MISSING else v) for c, v in values.items()}
    return [(r, d) for r, d in held if accepted.get((k, date, r)) != daily_inputs.row_sha(values)]

# Every daily file needs these columns. A file missing any of them is held whole.
required_columns = ['patient_id', 'birth_date', 'sex', 'region', 'coverage_type', 'extract_date']

# The only values these coded fields may take.
allowed_values = {
    'region': {'Northeast', 'South', 'Midwest', 'West'},
    'coverage_type': {'Medicare', 'Medicaid', 'Commercial'},
}

# The same for two columns a folder of test files may not have. The facilities are the admin's list.
FACILITIES = ROOT / 'data/bronze/facilities.csv'
if FACILITIES.exists():
    allowed_values['facility_id'] = set(pd.read_csv(FACILITIES, dtype=str)['facility_id'].dropna())
allowed_values['admission_type'] = {'Elective', 'Emergency', 'Urgent'}

# Fields that say who the patient is. They shouldn't change from one day to the next.
identity_columns = ['birth_date', 'sex']

# Fields compared between days. extract_date isn't compared, because it changes with each daily file.
tracked_columns = ['region', 'coverage_type', 'sex', 'birth_date']

# Load a saved CSV as text, or start an empty table with these columns.
# Columns added since the file was saved are filled in as blank.
def load_saved(path, columns):
    if path.exists():
        saved = pd.read_csv(path, dtype=str, keep_default_na=False)
        return saved.reindex(columns=columns, fill_value='')
    return pd.DataFrame(columns=columns)

# Combine saved rows with this run's rows, sort by date, and save the CSV.
# dedupe=False keeps identical rows, for files with one row per source row (quarantine).
# index=False prevents pandas from adding an extra row-number column.
def save_rows(path, saved, columns, rows, date_column='extract_date', dedupe=True):
    combined = pd.concat([saved, pd.DataFrame(rows, columns=columns)], ignore_index=True)
    if dedupe:
        combined = combined.drop_duplicates()
    combined = combined.sort_values(date_column, kind='stable')
    combined.to_csv(path, index=False)

# Check one daily file on its own, without looking at any other day.
# reasons holds every (rule, detail) a row is quarantined for, keyed by the row's position.
# review holds the problems a person has to resolve: [patient_id, event, detail, batch date].
def validate(path):
    raw, malformed = part.read(path) if part else read_batch(ROOT / path) if args.folder else daily_inputs.read_source(path)
    date = part.date(path) if part else batch_date(raw)
    ids = raw['patient_id'].map(as_text) if 'patient_id' in raw.columns else pd.Series(MISSING, index=raw.index)
    reasons = {i: [] for i in raw.index}
    review = []
    dups = {}
    missing_columns = [c for c in required_columns if c not in raw.columns]

    # A required column missing from the whole file means none of its rows can be trusted.
    if missing_columns:
        detail = f'required column {", ".join(missing_columns)} missing from {path}; whole batch held'
        for i in raw.index:
            reasons[i].append(('missing_required_column', detail))
        review.append(['ALL', 'batch_rejected', detail, date])

    # A file where no row lines up with the header has nothing to release.
    # (With --only, raw is some of the day's rows; a day like this is never checked that way.)
    elif raw.empty and malformed and not part:
        review.append(['ALL', 'batch_rejected', f'no row in {path} has the same number of fields as its header; whole batch held', date])

    else:
        # A patient should appear once per day. Every copy of a duplicated patient_id is
        # quarantined. We don't pick one, because a person has to decide which record is right.
        dups = duplicate_status(raw[ids != MISSING])
        for k, status in dups.items():
            detail = f'patient_id {k} appears {int((ids == k).sum())} times in {path}, {status.removeprefix("yes - ")}; all copies held'
            for i in raw.index[ids == k]:
                reasons[i].append(('duplicate_patient_id', detail))
            review.append([k, 'duplicated', detail + ', a person must decide which record is correct', date])

        for i, r in raw.iterrows():
            # A blank patient_id is never matched to a patient or given a made-up ID.
            if ids[i] == MISSING:
                reasons[i].append(('missing_patient_id', f'patient_id is blank in {path}; row not assigned to any patient'))

            elif not re.fullmatch(r'P[0-9]{3,}', ids[i].strip()):
                reasons[i].append(('invalid_patient_id', f'patient_id is {ids[i]!r}, expected P and at least 3 digits, in {path}'))

            # region, coverage_type, facility_id and admission_type must be filled in with an allowed value.
            for col, allowed in allowed_values.items():
                if col not in raw.columns:
                    continue
                value = as_text(r[col])
                if value == MISSING:
                    reasons[i].append((f'missing_{col}', f'{col} is MISSING in {path}'))
                elif value not in allowed:
                    reasons[i].append((f'invalid_{col}', f'{col} is {value!r}, expected one of {", ".join(sorted(allowed))}, in {path}'))

            # birth_date, sex and extract_date use the shared checks. An extract_date that is
            # a real date but not this file's batch date gets its own rule and a human review.
            for _, rule, detail, _ in check_rows(raw.loc[[i]], path, date):
                if rule == 'invalid_extract_date' and not pd.isna(as_date(r['extract_date'])):
                    rule = 'batch_date_mismatch'
                    review.append([ids[i], rule, detail, date])
                reasons[i].append((rule, detail))

            # A coverage change still waiting for the Insurance Verifier is kept out until it is verified.
            case = unverified.get((ids[i], date))
            if case:
                case_id, old, new, start = case
                reasons[i].append(('coverage_unverified', f'coverage_type {old} -> {new} for {ids[i]} from {start} is waiting '
                                                          f'for verification ({case_id}) in {path}; held until it is verified'))

    width = part.width(path) if part else len(raw.columns)
    # Rows that couldn't be read are quarantined with their raw text,
    # using the first field as the patient_id.
    unreadable = [
        (fields[0] if fields else '', f'row has {len(fields)} fields but the header has {width} in {path}: {",".join(fields)}')
        for fields in malformed
    ]

    return {
        'path': path, 'raw': raw, 'date': date, 'ids': ids, 'reasons': reasons, 'dups': dups,
        'unreadable': unreadable, 'review': review, 'rejected': bool(missing_columns) or (raw.empty and bool(malformed) and not part),
    }

# Every patient_id in a file, whether or not its row passed the checks.
def present(batch):
    ids = set(batch['ids']) | {as_text(k) for k, _ in batch['unreadable']}
    return ids - {MISSING}

# One quarantine row per held source row: the day it came from, why it was held, and its values.
def quarantine_rows(batch):
    rows = []
    for i, rs in batch['reasons'].items():
        if rs:
            r = batch['raw'].loc[i]
            rows.append(
                [batch['date'], batch['path'], '; '.join(dict.fromkeys(x for x, _ in rs)), '; '.join(dict.fromkeys(d for _, d in rs))]
                + [r.get(c, '') for c in required_columns]
            )
    for k, detail in batch['unreadable']:
        rows.append([batch['date'], batch['path'], 'malformed_row', detail, k] + [''] * (len(required_columns) - 1))
    return rows

# Create the outputs folder if it does not already exist.
OUT.mkdir(parents=True, exist_ok=True)

# Each patient's sex and birth_date from their most recent released row, over every day loaded so far
# in this run, and the day it came from. Only released rows go in, so a quarantined value never becomes
# the baseline. A row is checked against this when there is no released row the day before: the previous
# day's row was held, or the patient is back after an absence.
trusted_identity = {}

# A change to who the patient is gets quarantined for review. Several identity fields changing
# together may mean the ID belongs to a different person. identity is {column: (old, new)}, since is
# the date of the trusted row old came from, and against says what that row was when it isn't the
# previous day's.
def identity_holds(k, identity, since, against=''):
    described = '; '.join(f'{c} {o} -> {v}' for c, (o, v) in identity.items()) + against
    if len(identity) > 1:
        (old_sex, new_sex), (old_birth, new_birth) = identity['sex'], identity['birth_date']
        return [('possible_patient_id_mixup',
                 f'Patient {k}’s sex and birth date both differ from their last trusted record dated {since}. '
                 f'Sex: {old_sex} → {new_sex}. Birth date: {old_birth} → {new_birth}. '
                 'Check whether this is the correct patient ID or a data-entry error.')]
    if 'birth_date' in identity:
        return [('birth_date_changed', f'{described} for {k}; possible correction, entry error, or wrong patient_id')]
    if 'sex' in identity:
        return [('sex_changed', f'{described} for {k}; possible correction or identity conflict')]
    return []

# Load one day: check the incoming file against the day before it, update the saved
# quarantine / change history / human review files, and return that day's release summary.
def load_day(previous, incoming):
    # Check both files on their own first.
    prev, new = validate(previous), validate(incoming)
    prev_date, new_date = prev['date'], new['date']

    # Whether a patient_id is duplicated, preferring the incoming file's answer.
    def dup_flag(k):
        return new['dups'].get(k) or prev['dups'].get(k) or 'no'

    # Rows held from each day, with the day they came from and why.
    quarantine_path = OUT / 'quarantine.csv'
    quarantine_columns = ['batch_date', 'source_file', 'reason', 'detail'] + required_columns
    past_quarantine = load_saved(quarantine_path, quarantine_columns)

    # Every change observed between days. This run's batch date is rebuilt,
    # so a rerun after a file is fixed doesn't leave old rows behind.
    history_path = OUT / 'patient_change_history.csv'
    history_columns = ['patient_id', 'field_changed', 'old_value', 'new_value', 'extract_date', 'patient_id_duplicated']
    past_history = load_saved(history_path, history_columns)
    past_history = past_history[past_history['extract_date'] != new_date]

    # Rows that need a person to look at them.
    review_path = OUT / 'human_review.csv'
    review_columns = ['patient_id', 'event', 'detail', 'extract_date', 'patient_id_duplicated']
    past_review = load_saved(review_path, review_columns)
    review = [r + [dup_flag(r[0])] for r in new['review']]

    # The previous day's usable rows, keyed by patient_id. A row quarantined on that day,
    # by its own checks or by an earlier run's comparison, is never compared against.
    held_before = set(past_quarantine.loc[past_quarantine['source_file'] == previous, 'patient_id'])
    d1 = prev['raw'].loc[[
        i for i, rs in prev['reasons'].items() if not rs and prev['ids'][i] not in held_before
    ]].set_index('patient_id')
    for k, r in d1.iterrows():
        trusted_identity[k] = {**{c: as_text(r[c]) for c in identity_columns}, 'date': prev_date}

    inserts, updates, unchanged, not_compared, discharged, returned = [], [], [], [], [], []
    changes = []

    # A held batch isn't compared at all. Its rows can't be trusted,
    # so we can't say who was added, changed, or discharged.
    if not new['rejected']:
        # Patients in the previous file but not the incoming one are discharged.
        discharged = sorted(present(prev) - present(new))
        changes += [[k, 'patient_status', 'present', 'discharged', new_date, dup_flag(k)] for k in discharged]

        # Dates each patient was recorded as discharged on earlier days. Later days are
        # ignored, so rerunning an older day doesn't see discharges that came after it.
        discharge_dates = past_history[
            (past_history['field_changed'] == 'patient_status') & (past_history['new_value'] == 'discharged')
            & (past_history['extract_date'] < new_date)
        ].groupby('patient_id')['extract_date'].apply(list)

        for i, rs in new['reasons'].items():
            # Rows that already failed their own checks are quarantined and not compared.
            if rs:
                continue
            k, row = new['ids'][i], new['raw'].loc[i]

            # A patient not in the previous file is inserted. One who was discharged
            # before and is now back is recorded as returned. Only a patient missing for a single
            # day (discharged one day, back the next) needs a person to tell missing data from a
            # readmission; a longer gap is an ordinary readmission and isn't flagged.
            if k not in present(prev):
                # A patient_id seen before is checked against its last trusted sex / birth_date, however
                # long the absence. A new patient_id has nothing to compare with. Region, coverage,
                # facility and admission type may legitimately differ on a return and aren't compared.
                base = trusted_identity.get(k)
                identity = {c: (base[c], as_text(row[c])) for c in identity_columns if base and base[c] != as_text(row[c])}
                for rule, detail in not_accepted(k, new_date, row, identity_holds(k, identity, base and base['date'],
                                                   f' (vs the last trusted row on {base["date"]}; back after an absence)' if base else '')):
                    rs.append((rule, detail))
                    review.append([k, rule, detail, new_date, dup_flag(k)])
                inserts.append(k)
                if k in discharge_dates:
                    returned.append(k)
                    changes.append([k, 'patient_status', 'discharged', 'returned', new_date, dup_flag(k)])
                    # A person already confirmed this one is a real readmission (in the app), so it isn't flagged again.
                    if (as_date(new_date) - as_date(max(discharge_dates[k]))).days == 1 and (k, new_date) not in confirmed:
                        review.append([k, 're-added', f'discharged on {max(discharge_dates[k])}; back the next day in {incoming}; check whether data was missing or the patient was readmitted', new_date, dup_flag(k)])
                else:
                    changes.append([k, 'patient_status', 'absent', 'inserted', new_date, dup_flag(k)])
                continue

            # The previous row was quarantined (for example a duplicate or an identity change), so it
            # can't be compared with. sex and birth_date are checked against the patient's most recent
            # released row instead, so a conflicting value is held for as long as it persists, and a
            # return to the trusted value is released. No region / coverage change is inferred.
            if k not in d1.index:
                base = trusted_identity.get(k)
                identity = {c: (base[c], as_text(row[c])) for c in identity_columns if base and base[c] != as_text(row[c])}
                held = not_accepted(k, new_date, row, identity_holds(k, identity, base and base['date'],
                                      f' (vs the last trusted row on {base["date"]}; the {previous} row was quarantined)' if base else ''))
                for rule, detail in held:
                    rs.append((rule, detail))
                    review.append([k, rule, detail, new_date, dup_flag(k)])
                if held:
                    continue
                not_compared.append(k)
                matched = f'; sex and birth_date match the last trusted row on {base["date"]}' if base else ''
                review.append([k, 'previous_row_quarantined', f'{k} was quarantined in {previous}; the {incoming} row was validated on its own and no change was inferred{matched}', new_date, dup_flag(k)])
                continue

            # Record every field that changed: the old value, the new value, and the day it was seen.
            changed = {}
            for col in tracked_columns:
                old, val = as_text(d1.loc[k, col]), as_text(row[col])
                if old != val:
                    changed[col] = (old, val)
                    changes.append([k, col, old, val, new_date, dup_flag(k)])

            # A change to who the patient is gets quarantined for review.
            held = identity_holds(k, {c: changed[c] for c in identity_columns if c in changed}, prev_date)

            # Coverage that changed on the previous day and changes back today is kept in the
            # history, but the row is held until a person confirms which coverage is right.
            if 'coverage_type' in changed:
                old, val = changed['coverage_type']
                flipped = past_history[
                    (past_history['patient_id'] == k) & (past_history['field_changed'] == 'coverage_type')
                    & (past_history['old_value'] == val) & (past_history['new_value'] == old)
                    & (past_history['extract_date'] == prev_date)
                ]
                if len(flipped):
                    held.append(('coverage_reverted', f'coverage_type {val} -> {old} on {prev_date}, then back to {val} on {new_date} for {k}'))

            held = not_accepted(k, new_date, row, held)
            for rule, detail in held:
                rs.append((rule, detail))
                review.append([k, rule, detail, new_date, dup_flag(k)])
            if not held:
                (updates if changed else unchanged).append(k)

    # The previous day's own flags are only added if that day was never saved.
    if not (past_review['extract_date'] == prev_date).any():
        review += [r + [dup_flag(r[0])] for r in prev['review']]

    # Copies of a duplicated row raise the same flag twice, so keep each flag once.
    review = [list(r) for r in dict.fromkeys(map(tuple, review))]

    # Rows from the incoming file that passed every check. If the whole batch was held,
    # the last released file is left as it is.
    ready_path = OUT / 'decision_ready_admissions.csv'
    ready = new['raw'].loc[[i for i, rs in new['reasons'].items() if not rs]].reindex(columns=required_columns)
    if not new['rejected']:
        ready.sort_values('patient_id').to_csv(ready_path, index=False)

    # Save this run's quarantine. The incoming file's rows are rebuilt. The previous file's
    # rows are only added if that day was never saved, so its earlier comparison results are kept.
    # Rows aren't deduplicated: two identical source rows are two held rows, and rebuilding
    # rather than appending is what keeps a rerun from adding copies.
    new_quarantine = quarantine_rows(new)
    # A day checked on its own (previous is the same file) already has its rows in new_quarantine.
    if previous != incoming and not (past_quarantine['source_file'] == previous).any():
        new_quarantine += quarantine_rows(prev)
    save_rows(quarantine_path, past_quarantine[past_quarantine['source_file'] != incoming],
              quarantine_columns, new_quarantine, 'batch_date', dedupe=False)

    # Save the change history.
    save_rows(history_path, past_history, history_columns, changes)

    # Save this run's review flags. Saved rows for the incoming day are rebuilt.
    # added / dropped rows saved by older versions of this script are removed.
    stale = (past_review['extract_date'] == new_date) | past_review['event'].isin(['added', 'dropped'])
    save_rows(review_path, past_review[~stale], review_columns, review)

    # Every problem found in the incoming batch, counted once per patient and rule. Like the
    # medallion pipeline, anything that holds rows is HIGH. A flag that only asks a person
    # to look (a patient back after discharge, or one whose previous row was held) is MEDIUM.
    # A held batch counts once as batch_rejected, and a duplicate counts once for all its copies.
    review_only = {'re-added', 'previous_row_quarantined'}
    issues = {}
    for i, rs in new['reasons'].items():
        k = new['ids'][i] if new['ids'][i] != MISSING else f'row {i + 1}'
        for rule, _ in rs:
            if rule != 'missing_required_column':
                issues[(k, rule)] = 'HIGH'
    for k, _ in new['unreadable']:
        issues[(k, 'malformed_row')] = 'HIGH'
    for k, event, _, date, _ in review:
        if date == new_date and event != 'duplicated':
            issues[(k, event)] = 'MEDIUM' if event in review_only else 'HIGH'

    # Summarise the incoming batch the same way the medallion pipeline's release_summary does.
    high = sum(sev == 'HIGH' for sev in issues.values())
    med = sum(sev == 'MEDIUM' for sev in issues.values())
    release = 'RED' if high else ('YELLOW' if med else 'GREEN')
    out = {
        'release_status': release,
        'high_issues': high,
        'medium_issues': med,
        'issue_count': len(issues),
        'human_review_required': release != 'GREEN',
        'gold_rows': 0 if new['rejected'] else len(ready),
    }
    return out

# With --previous and --incoming, load just that day. Otherwise load every day in order,
# each one compared with the day before it, so a newly added day file is picked up automatically.
if part:
    pairs = part.pairs
elif args.previous and args.incoming:
    if not args.folder:
        daily_inputs.require_database()
    pairs = [(args.previous, args.incoming)]
else:
    if args.folder:
        days = [str(f.relative_to(ROOT)) for f in day_files(ROOT / args.folder)]
    else:
        daily_inputs.require_database()
        days = [d.source for d in daily_inputs.days()]
    if not days:
        sys.exit(f'no dayN_patients.csv files in {args.folder}' if args.folder else 'no days in the daily inputs')
    # With only one day there is nothing to compare it with, so it is checked on its own
    # (compared with itself: its row checks run, and no change, discharge or return is found).
    pairs = list(zip(days, days[1:])) or [(days[0], days[0])]

    # Every day is reloaded, so these files are rebuilt from scratch. Rows from a day
    # file that has since been fixed or removed would otherwise stay in them.
    for name in ['quarantine.csv', 'human_review.csv', 'patient_change_history.csv']:
        (OUT / name).unlink(missing_ok=True)

for previous, incoming in pairs:
    out = load_day(previous, incoming)
    print(f'{incoming} (compared with {previous}):')
    print(json.dumps(out, indent=2))

# Save the latest day's release summary, the same day decision_ready_admissions.csv describes.
(OUT / 'incremental_result.json').write_text(
    json.dumps(out, indent=2)
)





















# from pathlib import Path
# import pandas as pd,json,argparse
# ROOT=Path(__file__).resolve().parents[2]
# parser=argparse.ArgumentParser()
# parser.add_argument('--previous',default='data/fixtures/day1_patients.csv')
# parser.add_argument('--incoming',default='data/fixtures/day2_patients.csv')
# args=parser.parse_args()
# # Relative paths resolve against ROOT; absolute paths are used as given.
# d1=pd.read_csv(ROOT/args.previous).set_index('patient_id')
# d2=pd.read_csv(ROOT/args.incoming).set_index('patient_id')
# inserts=sorted(set(d2.index)-set(d1.index))
# common=sorted(set(d1.index)&set(d2.index))
# tracked_columns=['region','coverage_type','sex','birth_date']
# updates=[k for k in common if d1.loc[k,tracked_columns].to_dict()!=d2.loc[k,tracked_columns].to_dict()]
# unchanged=[k for k in common if k not in updates]
# out={'inserts':inserts,'updates':updates,'unchanged':unchanged,'reconciliation':len(inserts)+len(updates)+len(unchanged)}
# history_columns=['patient_id','field_changed','old_value','new_value','extract_date']
# def as_text(v): return '' if pd.isna(v) else str(v)
# changes=[]
# for k in common:
#     for col in tracked_columns:
#         old,new=d1.loc[k,col],d2.loc[k,col]
#         if pd.isna(old) and pd.isna(new): continue
#         if as_text(old)!=as_text(new):
#             changes.append([k,col,as_text(old),as_text(new),as_text(d2.loc[k,'extract_date'])])
# (ROOT/'outputs').mkdir(parents=True,exist_ok=True)
# history_path=ROOT/'outputs/patient_change_history.csv'
# history=pd.read_csv(history_path,dtype=str,keep_default_na=False) if history_path.exists() else pd.DataFrame(columns=history_columns)
# recorded=set(map(tuple,history[history_columns].values.tolist()))
# new_rows=[r for r in changes if tuple(r) not in recorded]
# pd.concat([history,pd.DataFrame(new_rows,columns=history_columns)],ignore_index=True).to_csv(history_path,index=False)
# (ROOT/'outputs/incremental_result.json').write_text(json.dumps(out,indent=2))
# print(json.dumps(out,indent=2))
