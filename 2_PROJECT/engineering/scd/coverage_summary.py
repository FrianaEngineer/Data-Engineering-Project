# Counts patients by coverage type, and how many changed coverage type, from coverage_history.py's history.
# Reads  data/gold/scd2_coverage_history.csv (engineering/scd/coverage_history.py)
# Writes outputs/coverage_summary.json
#   patients_by_current_coverage  patients per coverage type, using each patient's current version
#   patients_who_changed_coverage patients with more than one coverage version, and what they changed from/to
# Usage:  python engineering/scd/coverage_summary.py   (from inside 2_PROJECT)
from pathlib import Path
import pandas as pd, json, sys

ROOT = Path(__file__).resolve().parents[2]
HISTORY = ROOT / 'data/gold/scd2_coverage_history.csv'
if not HISTORY.exists():
    sys.exit(f'{HISTORY.relative_to(ROOT)} not found; run engineering/scd/coverage_history.py first')

hist = pd.read_csv(HISTORY, dtype=str, keep_default_na=False).sort_values(['patient_id', 'effective_from'])
current = hist[hist['current_flag'] == '1']
changed = hist.groupby('patient_id').filter(lambda rows: len(rows) > 1)

summary = {
    'total_patients': int(hist['patient_id'].nunique()),
    'patients_by_current_coverage': {k: int(v) for k, v in current['coverage_type'].value_counts().sort_index().items()},
    'patients_who_changed_coverage': int(changed['patient_id'].nunique()),
    'coverage_changes': {k: ' -> '.join(rows['coverage_type']) for k, rows in changed.groupby('patient_id')},
}
(ROOT / 'outputs').mkdir(exist_ok=True)
(ROOT / 'outputs/coverage_summary.json').write_text(json.dumps(summary, indent=2))
print(json.dumps(summary, indent=2))
