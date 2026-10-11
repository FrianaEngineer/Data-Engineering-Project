from pathlib import Path
import pandas as pd,json
ROOT=Path(__file__).resolve().parents[2]
a=pd.read_csv(ROOT/'data/silver/admissions.csv')
a['admit_date']=pd.to_datetime(a.admit_date); a['discharge_date']=pd.to_datetime(a.discharge_date)
a=a.sort_values(['patient_id','admit_date'])
# prior_admissions is strictly based on earlier records in patient sequence
a['prior_admissions']=a.groupby('patient_id').cumcount()
a['feature_as_of']=a['admit_date']
a[['admission_id','patient_id','feature_as_of','prior_admissions']].to_csv(ROOT/'data/gold/leakage_safe_features.csv',index=False)
print(json.dumps({'rows':len(a),'future_fields_used':False},indent=2))
