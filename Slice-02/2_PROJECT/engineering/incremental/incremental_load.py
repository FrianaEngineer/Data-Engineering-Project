from pathlib import Path
import pandas as pd
import json
import argparse

# Find the main project folder, two levels above this script's folder.
ROOT = Path(__file__).resolve().parents[2]

# Let us choose the previous and incoming CSV files in the terminal.
# If we do not specify files, compare day one with day two.
parser = argparse.ArgumentParser()
parser.add_argument('--previous', default='data/fixtures/day1_patients.csv')
parser.add_argument('--incoming', default='data/fixtures/day2_patients.csv')
args = parser.parse_args()

# Read both files and use patient_id to look up each patient's row.
# Relative file paths start from ROOT. Absolute paths are used directly.
d1 = pd.read_csv(ROOT / args.previous).set_index('patient_id')
d2 = pd.read_csv(ROOT / args.incoming).set_index('patient_id')

# stores the new patients that appear in the incoming file but not the previous file.
inserts = sorted(set(d2.index) - set(d1.index))

# stores the patients that appear in both files- so we can compare their info.
common = sorted(set(d1.index) & set(d2.index))

# Compare these four fields.
# Dont compare extract_date, because it changes with each daily file.
tracked_columns = ['region', 'coverage_type', 'sex', 'birth_date']

# A patient is updated if at least one tracked field is different.
updates = [
    k for k in common
    if d1.loc[k, tracked_columns].to_dict()
    != d2.loc[k, tracked_columns].to_dict()
]

# Patients in both files who have no tracked changes are unchanged.
unchanged = [k for k in common if k not in updates]

# Build a summary of patient IDs in each group.
# Reconciliation counts the incoming patients classified into these groups.
out = {
    'inserts': inserts,
    'updates': updates,
    'unchanged': unchanged,
    'reconciliation': len(inserts) + len(updates) + len(unchanged)
}

# Define the columns for the detailed change-history CSV.
history_columns = [
    'patient_id', 'field_changed', 'old_value', 'new_value', 'extract_date'
]

# Convert values to text so we can compare and save them consistently.
# Save missing values as empty text.
def as_text(v):
    return '' if pd.isna(v) else str(v)

# Collect one history row for each field that changed.
changes = []
for k in common:
    for col in tracked_columns:
        # Get this field's previous and incoming values.
        old, new = d1.loc[k, col], d2.loc[k, col]

        # If both values are missing, there is no change to record.
        if pd.isna(old) and pd.isna(new):
            continue

        # Record the patient, changed field, before/after values,
        # and the incoming extract date when the change was observed.
        if as_text(old) != as_text(new):
            changes.append([
                k,
                col,
                as_text(old),
                as_text(new),
                as_text(d2.loc[k, 'extract_date'])
            ])

# Create the outputs folder if it does not already exist.
(ROOT / 'outputs').mkdir(parents=True, exist_ok=True)

# Choose where to save the change history.
history_path = ROOT / 'outputs/patient_change_history.csv'

# Load earlier history if the CSV exists.
# Otherwise, start an empty table with the required column names.
# Read saved values as text and keep empty values as empty text.
history = (
    pd.read_csv(history_path, dtype=str, keep_default_na=False)
    if history_path.exists()
    else pd.DataFrame(columns=history_columns)
)

# Put existing history rows into a set so we can check for duplicates.
# Each tuple contains all five values from one history row.
recorded = set(map(tuple, history[history_columns].values.tolist()))

# Keep only changes that are not already in the saved history.
# This prevents the same changes being added again on a rerun.
new_rows = [r for r in changes if tuple(r) not in recorded]

# Combine earlier history with the new changes and save the CSV.
# index=False prevents pandas from adding an extra row-number column.
pd.concat(
    [history, pd.DataFrame(new_rows, columns=history_columns)],
    ignore_index=True
).to_csv(history_path, index=False)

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
