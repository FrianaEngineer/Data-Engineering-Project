from pathlib import Path
import pandas as pd, json, sys
from datetime import datetime, timezone
ROOT=Path(__file__).resolve().parents[2]
GOLD=ROOT/'data/gold'
# shared patient checks, the same ones incremental_load.py uses
sys.path.insert(0,str(ROOT/'engineering'))
from patient_checks import as_text, batch_date, duplicate_status, check_rows
# each daily file and the date its rows become effective
days=[('data/fixtures/day1_patients.csv','2026-01-01'),('data/fixtures/day2_patients.csv','2026-01-02')]
def audit_event(stage, dataset, record_key, rule, status, detail):
    return {
        'timestamp':datetime.now(timezone.utc).isoformat(),
        'stage':stage,'dataset':dataset,'record_key':record_key,
        'rule':rule,'status':status,'detail':detail
    }
# Split each day into trusted rows and quarantine, like medallion_pipeline.
# A flagged patient has all of that day's rows held, so only trusted rows reach SCD1/SCD2.
audit=[]; quarantine=[]; trusted_days=[]
for path,date in days:
    raw=pd.read_csv(ROOT/path,dtype=str,keep_default_na=False)
    flags=[(k,'duplicated',f'{(raw.patient_id==k).sum()} rows in {path}, {s.removeprefix("yes - ")}') for k,s in duplicate_status(raw).items()]
    flags+=[tuple(f[:3]) for f in check_rows(raw,path,batch_date(raw))]
    # copies of a duplicated row raise the same flag twice, so record each reason once
    for k,rule,detail in dict.fromkeys(flags):
        audit.append(audit_event('SCD',path,k,rule,'QUARANTINED',detail))
    held=raw.patient_id.isin({f[0] for f in flags})
    quarantine.append(raw[held])
    for c in ['region','coverage_type']: raw[c]=raw[c].map(as_text)
    trusted_days.append((raw[~held],date))
# SCD1 current state
scd1={}
for day,_ in trusted_days:
    for _,r in day.iterrows(): scd1[r.patient_id]=[r.region,r.coverage_type]
scd1=pd.DataFrame([[k]+v for k,v in scd1.items()],columns=['patient_id','region','coverage_type'])
# SCD2 coverage history
hist=[]; prev_date=None
for day,date in trusted_days:
    for _,r in day.iterrows():
        cur=next((x for x in hist if x[0]==r.patient_id and x[4]==1),None)
        if cur and cur[1]!=r.coverage_type:
            # close the old version on the day before the new one starts
            cur[3]=prev_date; cur[4]=0; cur=None
        if cur is None:
            hist.append([r.patient_id,r.coverage_type,date,'9999-12-31',1])
    prev_date=date
hist=pd.DataFrame(hist,columns=['patient_id','coverage_type','effective_from','effective_to','current_flag'])
quarantine=pd.concat(quarantine,ignore_index=True)
scd1.to_csv(GOLD/'scd1_patient_current.csv',index=False)
hist.to_csv(GOLD/'scd2_coverage_history.csv',index=False)
quarantine.to_csv(GOLD/'scd2_coverage_history_quarantine.csv',index=False)
pd.DataFrame(audit,columns=['timestamp','stage','dataset','record_key','rule','status','detail']).to_csv(GOLD/'audit_trail.csv',index=False)
print(json.dumps({'scd1_rows':len(scd1),'scd2_rows':len(hist),'p002_versions':int((hist.patient_id=='P002').sum()),
                  'quarantined_rows':len(quarantine)},indent=2))
