from pathlib import Path
import pandas as pd, json
ROOT=Path(__file__).resolve().parents[2]
d1=pd.read_csv(ROOT/'data/fixtures/day1_patients.csv')
d2=pd.read_csv(ROOT/'data/fixtures/day2_patients.csv')
# SCD1 current state
scd1=d1.set_index('patient_id')[['region','coverage_type']].copy()
for _,r in d2.iterrows(): scd1.loc[r.patient_id]=[r.region,r.coverage_type]
scd1=scd1.reset_index()
# SCD2 coverage history
hist=[]
for _,r in d1.iterrows():
    hist.append([r.patient_id,r.coverage_type,'2026-01-01','9999-12-31',1])
for _,r in d2.iterrows():
    prior=[x for x in hist if x[0]==r.patient_id and x[4]==1]
    if prior and prior[0][1]!=r.coverage_type:
        prior[0][3]='2026-01-01'; prior[0][4]=0
        hist.append([r.patient_id,r.coverage_type,'2026-01-02','9999-12-31',1])
    elif not prior:
        hist.append([r.patient_id,r.coverage_type,'2026-01-02','9999-12-31',1])
hist=pd.DataFrame(hist,columns=['patient_id','coverage_type','effective_from','effective_to','current_flag'])
scd1.to_csv(ROOT/'data/gold/scd1_patient_current.csv',index=False)
hist.to_csv(ROOT/'data/gold/scd2_coverage_history.csv',index=False)
print(json.dumps({'scd1_rows':len(scd1),'scd2_rows':len(hist),'p002_versions':int((hist.patient_id=='P002').sum())},indent=2))
