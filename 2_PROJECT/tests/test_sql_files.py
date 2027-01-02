# engineering/sql/run_sql_file.py and the two query files it comes with.
# Usage:  uv run pytest 2_PROJECT/tests/test_sql_files.py   (from the repo root)
import subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_the_sql_files_can_be_run():
    for name in ('temporal_labels.sql', 'quality_and_gold.sql'):
        assert (ROOT / 'engineering/sql' / name).exists()
    made = all((ROOT / 'data/bronze' / f).exists() for f in ('patients.csv', 'admissions.csv'))
    r = subprocess.run([sys.executable, str(ROOT / 'engineering/sql/run_sql_file.py'), 'quality_and_gold.sql'], capture_output=True, text=True)
    assert (r.returncode == 0 and '--- Query 6 ---' in r.stdout) if made else 'run the pipeline first' in r.stderr
