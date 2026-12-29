# The time period picked at the top of every page (streamlit_app.py draws the bar). Pure date logic, no Streamlit, so
# it can be tested on its own. "Today" and "This month" are real calendar dates, ending today.
# "Last 7 days" is the last 7 days that have patients, so it starts further back when some dates have none; it also ends
# today, so what was done since the last of them (a run, a request) is still in it.
#   first, last  the first and last date in the period, as YYYY-MM-DD
#   day          the date "as of" figures use: the last stored day in the period (its last date when none is stored)
#   everything   All dates was picked, so nothing is left out, whatever its date
from dataclasses import dataclass
from datetime import date, timedelta

import pandas as pd

ALL, CUSTOM = 'All dates', 'Pick dates'
CHOICES = ['Today', 'Last 7 days', 'This month', ALL, CUSTOM]


@dataclass(frozen=True)
class Period:
    choice: str
    first: str
    last: str
    day: str
    days: tuple = ()        # the stored days inside the period

    @property
    def everything(self):
        return self.choice == ALL

    # Is a date (or a time, by its date) in the period? A value that isn't a date ('', 'all days', MISSING) always is:
    # it belongs to no day, so no period may hide it.
    def has(self, value):
        d = str(value or '')[:10]
        if self.everything or pd.isna(pd.to_datetime(d, format='%Y-%m-%d', errors='coerce')):
            return True
        return self.first <= d <= self.last

    # The rows of a data frame whose column col is in the period.
    def rows(self, df, col):
        return df if self.everything or df.empty else df[df[col].map(self.has).astype(bool)]

    @property
    def text(self):
        return f'on {self.first}' if self.first == self.last else f'from {self.first} to {self.last}'


# stored: the stored days, oldest first. recent: the last 7 with patients (store.recent_dates()). picked: (first, last) dates for "Pick dates".
def make(choice, stored, today, picked=None, recent=()):
    today = date.fromisoformat(str(today))
    first = last = today
    if choice == 'Last 7 days':
        first = min([today - timedelta(days=6), *map(date.fromisoformat, recent[:1])])
        stored = recent or stored       # a day saved without patients isn't one of the 7
    elif choice == 'This month':
        first = today.replace(day=1)
    elif choice == CUSTOM and picked:
        first, last = min(picked), max(picked)
    elif choice != 'Today':
        choice = ALL
        if stored:
            first, last = date.fromisoformat(stored[0]), date.fromisoformat(stored[-1])
    first, last = first.isoformat(), last.isoformat()
    days = tuple(d for d in stored if first <= d <= last)
    return Period(choice, first, last, days[-1] if days else last, days)
