from pathlib import Path
import pandas as pd,json
ROOT=Path(__file__).resolve().parents[2]
a=pd.read_csv(ROOT/'data/silver/admissions.csv')
a['admit_date']=pd.to_datetime(a.admit_date); a['discharge_date']=pd.to_datetime(a.discharge_date)
a=a.sort_values(['patient_id','admit_date'])
# prior_admissions is strictly based on earlier records in patient sequence
a['prior_admissions']=a.groupby('patient_id').cumcount()
a['feature_as_of']=a['admit_date']
# total_visits counts visits known at admit time: prior admissions plus the current one
a['total_visits']=a['prior_admissions']+1
# avg_length_of_stay uses only prior stays already discharged by this admit_date (current LOS is future info)
a['avg_length_of_stay']=[a[(a.patient_id==r.patient_id)&(a.discharge_date<=r.admit_date)&(a.admission_id!=r.admission_id)].length_of_stay.mean() for r in a.itertuples()]
a[['admission_id','patient_id','feature_as_of','prior_admissions','total_visits','avg_length_of_stay']].to_csv(ROOT/'data/gold/leakage_safe_features.csv',index=False)
print(json.dumps({'rows':len(a),'future_fields_used':False},indent=2))
