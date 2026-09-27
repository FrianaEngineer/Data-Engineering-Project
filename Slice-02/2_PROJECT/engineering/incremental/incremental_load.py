from pathlib import Path
import pandas as pd,json
ROOT=Path(__file__).resolve().parents[2]
d1=pd.read_csv(ROOT/'data/fixtures/day1_patients.csv').set_index('patient_id')
d2=pd.read_csv(ROOT/'data/fixtures/day2_patients.csv').set_index('patient_id')
inserts=sorted(set(d2.index)-set(d1.index))
common=sorted(set(d1.index)&set(d2.index))
updates=[k for k in common if d1.loc[k,['region','coverage_type']].to_dict()!=d2.loc[k,['region','coverage_type']].to_dict()]
unchanged=[k for k in common if k not in updates]
out={'inserts':inserts,'updates':updates,'unchanged':unchanged,'reconciliation':len(inserts)+len(updates)+len(unchanged)}
(ROOT/'outputs/incremental_result.json').write_text(json.dumps(out,indent=2))
print(json.dumps(out,indent=2))
