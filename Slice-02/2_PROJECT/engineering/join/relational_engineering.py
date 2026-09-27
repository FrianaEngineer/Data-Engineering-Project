from pathlib import Path
import pandas as pd, json
ROOT=Path(__file__).resolve().parents[2]
p=pd.read_csv(ROOT/'data/bronze/patients.csv',keep_default_na=False)
f=pd.read_csv(ROOT/'data/bronze/facilities.csv',keep_default_na=False)
a=pd.read_csv(ROOT/'data/bronze/admissions.csv',keep_default_na=False)
before=len(a)
duplicated_rows=f[f.duplicated(subset=['facility_id'],keep=False)]
print("Duplicated rows in facilities:")
print(duplicated_rows)
f=f.drop_duplicates(subset=['facility_id'],keep='first')
joined=a.merge(f,on='facility_id',how='left')

print(joined)
result={'engine':'pandas runnable fallback','admission_rows':before,'joined_rows':len(joined),
        'join_multiplier':len(joined)/before if before else None,
        'duplicate_dimension_keys':int(f.facility_id.duplicated().sum())}
try:
    import pyspark
    result['pyspark_runtime']='AVAILABLE'
except Exception:
    result['pyspark_runtime']='OPTIONAL_DEPENDENCY_NOT_AVAILABLE'
(ROOT/'outputs').mkdir(exist_ok=True)
(ROOT/'outputs/relational_engineering.json').write_text(json.dumps(result,indent=2))
print(json.dumps(result,indent=2))
