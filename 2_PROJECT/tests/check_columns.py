# Checks that data/bronze/patients.csv has every column in required_columns of
# engineering/contracts/data_contract.json. A missing required column breaks the contract, so
# medallion_pipeline.py runs this first and builds nothing if it fails.
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONTRACT = ROOT / 'engineering/contracts/data_contract.json'
PATIENTS = ROOT / 'data/bronze/patients.csv'


def missing_columns():
    required = json.loads(CONTRACT.read_text())['required_columns']
    with PATIENTS.open(newline='') as f:
        header = next(csv.reader(f), [])
    return [c for c in required if c not in header]


if __name__ == '__main__':
    if not PATIENTS.exists():
        sys.exit(f'{PATIENTS} not found')
    missing = missing_columns()
    print(f'Checked {PATIENTS.relative_to(ROOT)} against {CONTRACT.relative_to(ROOT)}')
    for c in missing:
        print(f'  MISSING COLUMN  {c}')
    sys.exit(1 if missing else 0)
