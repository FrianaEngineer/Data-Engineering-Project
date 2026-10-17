# Added support for tracking patient coverage across all daily files.
# Validates rows and quarantines duplicates, invalid coverage, and birth-date changes.
# Builds current patient coverage (SCD1) and dated coverage history (SCD2)
# using trusted rows, with separate quarantine and audit outputs.
# Currently quarantines patients with more than one coverage change across the files.
from pathlib import Path
import pandas as pd, json, sys
from datetime import datetime, timezone
ROOT=Path(__file__).resolve().parents[2]
GOLD=ROOT/'data/gold'
# shared patient checks, the same ones incremental_load.py uses
sys.path.insert(0,str(ROOT/'engineering'))
from patient_checks import MISSING, COVERAGE_TYPES, as_text, batch_date, duplicate_status, check_rows, read_batch, day_files
# every dayN_patients.csv in the fixtures folder, in day order, so a newly added day is picked up
days=[str(f.relative_to(ROOT)) for f in day_files(ROOT/'data/fixtures')]
required=['patient_id','birth_date','sex','region','coverage_type','extract_date']
def audit_event(stage, dataset, record_key, rule, status, detail):
    return {
        'timestamp':datetime.now(timezone.utc).isoformat(),
        'stage':stage,'dataset':dataset,'record_key':record_key,
        'rule':rule,'status':status,'detail':detail
    }
# Split each day into trusted rows and quarantine, like medallion_pipeline.
# A flagged patient has all of that day's rows held, so only trusted rows reach SCD1/SCD2.
audit=[]; quarantine=[]; trusted=[]; seen={}
# each patient's birth_date from their first trusted row, to catch it changing on a later day
birth_dates={}
for path in days:
    raw,malformed=read_batch(ROOT/path)
    date=batch_date(raw)
    missing=[c for c in required if c not in raw.columns]
    for c in missing: raw[c]=''
    raw=raw[required]
    ids=raw.patient_id.map(as_text)
    # a required column missing from the file means none of its rows can be trusted
    if missing:
        audit.append(audit_event('SCD',path,'BATCH','missing_required_column','QUARANTINED',f'{", ".join(missing)} missing from {path}; whole day held'))
        held=pd.Series(True,index=raw.index)
    else:
        # a patient_id must appear once per day; every copy of a duplicate is held
        flags=[(k,'duplicated',f'{(ids==k).sum()} rows in {path}, {s.removeprefix("yes - ")}') for k,s in duplicate_status(raw[ids!=MISSING]).items()]
        flags+=[tuple(f[:3]) for f in check_rows(raw,path,date)]
        coverage=raw.coverage_type.map(as_text)
        flags+=[(k,'missing_coverage_type',f'coverage_type is MISSING in {path}') for k in ids[coverage==MISSING]]
        flags+=[(k,'invalid_coverage_type',f'coverage_type is {v!r}, expected one of {", ".join(sorted(COVERAGE_TYPES))}, in {path}')
                for k,v in zip(ids,coverage) if v!=MISSING and v not in COVERAGE_TYPES]
        # a birth_date that differs from the patient's earlier trusted one is held for a person to check
        ok=~ids.isin({f[0] for f in flags})
        flags+=[(k,'birth_date_changed',f'birth_date {birth_dates[k]} -> {b} in {path}; possible correction, entry error, or wrong patient_id')
                for k,b in zip(ids[ok],raw.birth_date[ok].map(as_text)) if k in birth_dates and birth_dates[k]!=b]
        # copies of a duplicated row raise the same flag twice, so record each reason once
        for k,rule,detail in dict.fromkeys(flags):
            audit.append(audit_event('SCD',path,k,rule,'QUARANTINED',detail))
        held=ids.isin({f[0] for f in flags})|(ids==MISSING)
        for i in raw.index[ids==MISSING]:
            audit.append(audit_event('SCD',path,f'row {i+1}','missing_patient_id','QUARANTINED',f'patient_id is blank in {path}'))
    # rows that don't line up with the header are held with their raw text in the audit trail
    for fields in malformed:
        audit.append(audit_event('SCD',path,fields[0] if fields else '','malformed_row','QUARANTINED',f'{len(fields)} fields, header has {len(required)-len(missing)}: {",".join(fields)}'))
        quarantine.append(pd.DataFrame([[fields[0] if fields else '']+['']*(len(required)-1)],columns=required))
    quarantine.append(raw[held])
    for k in ids: seen.setdefault(k,[]).append(path)
    day=raw[~held].copy()
    for k,b in zip(day.patient_id,day.birth_date.map(as_text)): birth_dates.setdefault(k,b)
    for c in ['region','coverage_type']: day[c]=day[c].map(as_text)
    trusted.append(day.assign(effective_date=date))
trusted=pd.concat(trusted,ignore_index=True)
# Match each patient_id across the days. A patient missing from some days is flagged in the
# audit trail but not held, since a gap alone doesn't make the other days' rows wrong.
for k,paths in seen.items():
    absent=[p for p in days if p not in paths]
    if k!=MISSING and absent:
        audit.append(audit_event('SCD','all days',k,'patient_not_in_every_day','FLAGGED',f'in {", ".join(paths)}; missing from {", ".join(absent)}'))
# Coverage per patient across the trusted days. One change is a normal SCD2 version change.
# More than one change (for example Medicaid -> Medicare -> Medicaid) can't be trusted as
# history without a person checking it, so all of that patient's rows are held.
flipping=set()
for k,rows in trusted.groupby('patient_id',sort=False):
    runs=rows[rows.coverage_type!=rows.coverage_type.shift()]
    if len(runs)>2:
        flipping.add(k)
        path=' -> '.join(f'{r.coverage_type} ({r.effective_date})' for r in runs.itertuples())
        audit.append(audit_event('SCD','all days',k,'coverage_changed_multiple_times','QUARANTINED',f'coverage changed {len(runs)-1} times: {path}'))
quarantine.append(trusted[trusted.patient_id.isin(flipping)][required])
trusted=trusted[~trusted.patient_id.isin(flipping)]
# SCD1 current state: each patient's latest trusted row
scd1=trusted.groupby('patient_id',sort=False).last().reset_index()[['patient_id','region','coverage_type']]
# SCD2 coverage history: a new version starts on the day coverage changes,
# and the old version ends on the last day it was seen
hist=[]
for k,rows in trusted.groupby('patient_id',sort=False):
    for r in rows.itertuples():
        if hist and hist[-1][0]==k and hist[-1][1]==r.coverage_type:
            hist[-1][5]=r.effective_date; continue
        if hist and hist[-1][0]==k:
            hist[-1][3]=hist[-1][5]; hist[-1][4]=0
        hist.append([k,r.coverage_type,r.effective_date,'9999-12-31',1,r.effective_date])
hist=pd.DataFrame([h[:5] for h in hist],columns=['patient_id','coverage_type','effective_from','effective_to','current_flag'])
quarantine=pd.concat(quarantine,ignore_index=True)
scd1.to_csv(GOLD/'scd1_patient_current.csv',index=False)
hist.to_csv(GOLD/'scd2_coverage_history.csv',index=False)
quarantine.to_csv(GOLD/'scd2_coverage_history_quarantine.csv',index=False)
pd.DataFrame(audit,columns=['timestamp','stage','dataset','record_key','rule','status','detail']).to_csv(GOLD/'audit_trail.csv',index=False)
print(json.dumps({'scd1_rows':len(scd1),'scd2_rows':len(hist),'p002_versions':int((hist.patient_id=='P002').sum()),
                  'quarantined_rows':len(quarantine)},indent=2))
