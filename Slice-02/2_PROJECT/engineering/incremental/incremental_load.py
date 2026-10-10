from pathlib import Path
import pandas as pd
import json
import argparse
import sys

# Find the main project folder, two levels above this script's folder.
ROOT = Path(__file__).resolve().parents[2]

# Load the shared patient checks from the engineering folder.
sys.path.insert(0, str(ROOT / 'engineering'))
from patient_checks import MISSING, as_text, as_date, batch_date, duplicate_status, check_rows

# Let us choose the previous and incoming CSV files in the terminal.
# If we do not specify files, compare day one with day two.
parser = argparse.ArgumentParser()
parser.add_argument('--previous', default='data/fixtures/day1_patients.csv')
parser.add_argument('--incoming', default='data/fixtures/day2_patients.csv')
args = parser.parse_args()

# Load a saved CSV as text, or start an empty table with these columns.
# Columns added since the file was saved are filled in as blank.
def load_saved(path, columns):
    if path.exists():
        saved = pd.read_csv(path, dtype=str, keep_default_na=False)
        return saved.reindex(columns=columns, fill_value='')
    return pd.DataFrame(columns=columns)

# Combine saved rows with this run's rows, sort by date, and save the CSV.
# index=False prevents pandas from adding an extra row-number column.
def save_rows(path, saved, columns, rows):
    combined = pd.concat([saved, pd.DataFrame(rows, columns=columns)], ignore_index=True)
    combined = combined.drop_duplicates().sort_values('extract_date', kind='stable')
    combined.to_csv(path, index=False)

# Create the outputs folder if it does not already exist.
(ROOT / 'outputs').mkdir(parents=True, exist_ok=True)

# Rows that need a person to look at them. Earlier runs are loaded so we can
# tell when a patient who was dropped before comes back.
review_path = ROOT / 'outputs/human_review.csv'
review_columns = ['patient_id', 'event', 'detail', 'extract_date', 'patient_id_duplicated']
past_review = load_saved(review_path, review_columns)
review = []

# Read both files. Relative file paths start from ROOT. Absolute paths are used directly.
raw1 = pd.read_csv(ROOT / args.previous)
raw2 = pd.read_csv(ROOT / args.incoming)
prev_date, new_date = batch_date(raw1), batch_date(raw2)
dups1, dups2 = duplicate_status(raw1), duplicate_status(raw2)

# Whether a patient_id is duplicated, preferring the incoming file's answer.
def dup_flag(k):
    return dups2.get(k) or dups1.get(k) or 'no'

# Check both files. A patient should appear once per day, so every duplicated
# patient_id is flagged, then the first copy is kept so each patient has one row to compare.
for raw, path, date, dups in ((raw1, args.previous, prev_date, dups1), (raw2, args.incoming, new_date, dups2)):
    for k, status in dups.items():
        count = int((raw['patient_id'] == k).sum())
        review.append([k, 'duplicated', f'{count} rows in {path}; first row used', date, status])
    for k, event, detail, d in check_rows(raw, path, date):
        review.append([k, event, detail, d, dups.get(k, 'no')])

# Use patient_id to look up each patient's row.
d1 = raw1.drop_duplicates('patient_id').set_index('patient_id')
d2 = raw2.drop_duplicates('patient_id').set_index('patient_id')

# stores the new patients that appear in the incoming file but not the previous file.
inserts = sorted(set(d2.index) - set(d1.index))

# stores the patients that were in the previous file but are missing from the incoming file.
dropped = sorted(set(d1.index) - set(d2.index))

# stores the patients that appear in both files- so we can compare their info.
common = sorted(set(d1.index) & set(d2.index))

# A newly added patient is normal and isn't flagged. Only a patient an earlier
# run flagged as dropped, who is now back, needs review: they are re-added.
drop_dates = past_review[past_review['event'] == 'dropped'].groupby('patient_id')['extract_date'].apply(list)
for k in inserts:
    if k in drop_dates:
        review.append([k, 're-added', f'dropped on {", ".join(drop_dates[k])}; back in {args.incoming}', new_date, dup_flag(k)])

# Flag patients who disappeared between the two days.
for k in dropped:
    review.append([k, 'dropped', f'in {args.previous}; missing from {args.incoming}', new_date, dup_flag(k)])

# Copies of a duplicated row raise the same flag twice, so keep each flag once.
review = [list(r) for r in dict.fromkeys(map(tuple, review))]

# Compare these four fields.
# Dont compare extract_date, because it changes with each daily file.
# A field missing from either file can't be compared, so it is skipped.
tracked_columns = [
    c for c in ['region', 'coverage_type', 'sex', 'birth_date']
    if c in d1.columns and c in d2.columns
]

# A patient is updated if at least one tracked field is different.
updates = [
    k for k in common
    if [as_text(v) for v in d1.loc[k, tracked_columns]]
    != [as_text(v) for v in d2.loc[k, tracked_columns]]
]

# Patients in both files who have no tracked changes are unchanged.
unchanged = [k for k in common if k not in updates]

# Build a summary of patient IDs in each group.
# Reconciliation counts the incoming patients classified into these groups.
out = {
    'inserts': inserts,
    'updates': updates,
    'unchanged': unchanged,
    'reconciliation': len(inserts) + len(updates) + len(unchanged),
    'dropped': dropped,
    'duplicated': sorted(set(dups1) | set(dups2)),
    'human_review_rows': len(review)
}

# Define the columns for the detailed change-history CSV.
history_columns = [
    'patient_id', 'field_changed', 'old_value', 'new_value', 'extract_date', 'patient_id_duplicated'
]

# Inserted and dropped patients get a patient_status row, so the history
# covers the same patients as the inserts / updates / dropped lists in the summary.
# Every row uses the incoming batch date, the day the change was observed.
changes = [[k, 'patient_status', 'absent', 'inserted', new_date, dup_flag(k)] for k in inserts]
changes += [[k, 'patient_status', 'present', 'dropped', new_date, dup_flag(k)] for k in dropped]

# Collect one history row for each field that changed.
for k in common:
    for col in tracked_columns:
        # Get this field's previous and incoming values.
        old, new = as_text(d1.loc[k, col]), as_text(d2.loc[k, col])

        # Record the patient, changed field, before/after values,
        # the batch date, and whether the patient_id was duplicated.
        if old != new:
            changes.append([k, col, old, new, new_date, dup_flag(k)])

# Add this run's changes to the saved change history. A saved row for the same
# change is replaced, so a rerun updates it instead of adding it again.
history_path = ROOT / 'outputs/patient_change_history.csv'
history = load_saved(history_path, history_columns)
change_keys = history_columns[:-1]
history = history.merge(
    pd.DataFrame(changes, columns=history_columns)[change_keys],
    on=change_keys, how='left', indicator=True
)
history = history[history['_merge'] == 'left_only'].drop(columns='_merge')
save_rows(history_path, history, history_columns, changes)

# Add this run's flags to the human review file. Saved rows about these two
# batches are rebuilt, so a rerun after a file is fixed doesn't leave old flags.
# dropped / re-added rows from the previous batch's own run are kept.
# added rows saved by older versions of this script are removed.
pair_events = ['dropped', 're-added']
stale = (past_review['extract_date'] == new_date) | (past_review['event'] == 'added') | (
    (past_review['extract_date'] == prev_date) & ~past_review['event'].isin(pair_events)
)
save_rows(review_path, past_review[~stale], review_columns, review)

# Save the patient classification summary as a readable JSON file.
(ROOT / 'outputs/incremental_result.json').write_text(
    json.dumps(out, indent=2)
)

# Show the same summary in the terminal.
print(json.dumps(out, indent=2))





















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
