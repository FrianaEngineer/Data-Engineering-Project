# Friana Card — SLICE-03: Time, Changes and Leakage

### What am I learning?
The different kinds of time (when something happened, when it took effect, when the file arrived, and the "as of" time of a decision); change data capture (CDC); late-arriving records; replay / restatement; using only information that was known at decision time.

### Why does it matter?
A decision must only use information that was true and known at the moment it was made. Late or corrected changes must be kept without quietly rewriting history.

### Before the session
1. Read this card.
2. Open the three files listed below.
3. Write one prediction about what `cdc_pipeline.py` will print before you run it.
4. Note anything that confused you.

### Files to open
- `2_PROJECT/engineering/cdc/cdc_pipeline.py`
- `2_PROJECT/engineering/python/leakage_safe_features.py`
- `2_PROJECT/engineering/sql/temporal_labels.sql`

### What do I do on my own?
Name the decision time. Name one field that is only known in the future. Describe a feature that would use it by mistake, then remove it. Add one late-arriving record and choose: replay, restate, version, or hold.

### What do I change and test?
- **Change:** replace one future-informed feature or join with an "as of" version.
- **Debug:** trace when each field became known, and find the first step that used future information.
- **Test:** one late-arrival test and one decision-time leakage test.

### What shows I have it?
Find and remove one leakage case, reason through a late arrival, change and test the time behaviour, and explain what changes for a next-day dashboard instead of a real-time one.
