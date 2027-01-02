# The rows the quick check (quick_check.py) asks incremental_load.py and coverage_history.py to look at, in place of every row of
# every day: `--only part.json`. The two scripts apply the same rules either way; only what they read, and the folder
# they write to, differ. The file holds
#   out                                         where the results go
#   days                                        [{source, date, index, rows, malformed, width}], oldest first
#   pairs                                       [[previous source, incoming source]] for incremental_load.py
#   confirmed, unverified, accepted, verified   the decisions people made in the app
from pathlib import Path
import json

import pandas as pd

from stored_rows import ENTERED_COLUMNS


class Part:
    def __init__(self, path):
        given = json.loads(Path(path).read_text())
        self.out = Path(given['out'])
        self.days = {d['source']: d for d in given['days']}
        self.pairs = [tuple(p) for p in given['pairs']]
        self.confirmed = {tuple(r) for r in given['confirmed']}
        self.verified = {tuple(r) for r in given['verified']}
        self.unverified = {(p, d): tuple(case) for p, d, *case in given['unverified']}
        self.accepted = {(p, d, rule): sha for p, d, rule, sha in given['accepted']}

    def read(self, source):
        """(rows, malformed), as daily_inputs.read_source gives them; each row keeps its place in the whole day."""
        d = self.days[source]
        return pd.DataFrame(d['rows'], columns=ENTERED_COLUMNS, index=d['index'], dtype=str), d['malformed']

    def width(self, source):
        """How many columns the day's header has, which a malformed row's message names."""
        return self.days[source]['width']

    def date(self, source):
        return self.days[source]['date']
