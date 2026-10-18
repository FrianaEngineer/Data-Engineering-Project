from pathlib import Path
import pandas as pd,json
ROOT=Path(__file__).resolve().parents[2]
d1=pd.read_csv(ROOT/'data/fixtures/day1_patients.csv').set_index('patient_id')
d2=pd.read_csv(ROOT/'data/fixtures/day2_patients.csv').set_index('patient_id')
changes=[]
for k in sorted(set(d1.index)|set(d2.index)):
    if k not in d1.index: typ='INSERT'
    elif k not in d2.index: typ='DELETE'
    elif d1.loc[k,['region','coverage_type']].to_dict()!=d2.loc[k,['region','coverage_type']].to_dict(): typ='UPDATE'
    else: typ='UNCHANGED'
    changes.append({'patient_id':k,'change_type':typ})
pd.DataFrame(changes).to_csv(ROOT/'data/silver/cdc_changes.csv',index=False)
summary=pd.Series([x['change_type'] for x in changes]).value_counts().to_dict()
(ROOT/'outputs/cdc_summary.json').write_text(json.dumps(summary,indent=2))
print(json.dumps(summary,indent=2))
