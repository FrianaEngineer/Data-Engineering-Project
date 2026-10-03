from __future__ import annotations
from pathlib import Path
import pandas as pd, json, hashlib
from datetime import datetime, timezone

ROOT=Path(__file__).resolve().parents[2]
BRONZE=ROOT/'data/bronze'
SILVER=ROOT/'data/silver'
GOLD=ROOT/'data/gold'
OUT=ROOT/'outputs'
for d in [SILVER,GOLD,OUT]: d.mkdir(parents=True,exist_ok=True)

def audit_event(stage, dataset, record_key, rule, status, detail):
    return {
        'timestamp':datetime.now(timezone.utc).isoformat(),
        'stage':stage,'dataset':dataset,'record_key':record_key,
        'rule':rule,'status':status,'detail':detail
    }

def run():
    contract=json.loads((ROOT/'engineering/contracts/data_contract.json').read_text())
    patients=pd.read_csv(BRONZE/'patients.csv',dtype=str,keep_default_na=False)
    facilities=pd.read_csv(BRONZE/'facilities.csv',dtype=str,keep_default_na=False)
    admissions=pd.read_csv(BRONZE/'admissions.csv',dtype=str,keep_default_na=False)
    issues=[]; audit=[]; quarantine=[]
    required=contract['required_columns']
    missing=[c for c in required if c not in patients.columns]
    if missing:
        issues.append({'severity':'HIGH','rule':'SCHEMA_REQUIRED_COLUMNS','detail':'missing:'+','.join(missing)})
        audit.append(audit_event('BRONZE','patients','BATCH','SCHEMA_REQUIRED_COLUMNS','FAIL','missing:'+','.join(missing)))
    else:
        # null/blank checks
        for c,nullable in contract.get('nullable',{}).items():
            if c in patients.columns and not nullable:
                bad=patients[patients[c].astype(str).str.strip()=='']
                for _,r in bad.iterrows():
                    issues.append({'severity':'HIGH','rule':'NOT_NULL','detail':f'{c} blank for {r.get("patient_id","UNKNOWN")}'})
                    quarantine.append(dict(r))
        # PK
        if 'patient_id' in patients.columns and patients['patient_id'].duplicated().any():
            issues.append({'severity':'HIGH','rule':'PATIENT_PK_UNIQUE','detail':'duplicate patient_id'})
    # Facility dimension uniqueness / join-cardinality protection
    if facilities['facility_id'].duplicated().any():
        issues.append({'severity':'HIGH','rule':'FACILITY_KEY_UNIQUE','detail':'non-unique facility dimension key'})
    # Temporal validity
    ad=pd.to_datetime(admissions['admit_date'],errors='coerce')
    dd=pd.to_datetime(admissions['discharge_date'],errors='coerce')
    bad_time=admissions[dd<ad]
    for _,r in bad_time.iterrows():
        issues.append({'severity':'HIGH','rule':'DISCHARGE_AFTER_ADMIT','detail':f'{r.admission_id} discharge before admit'})
        quarantine.append(dict(r))
    # lineage
    if 'source_run_id' in admissions.columns:
        badlin=admissions[admissions['source_run_id'].astype(str).str.strip()=='']
        for _,r in badlin.iterrows():
            issues.append({'severity':'HIGH','rule':'LINEAGE_REQUIRED','detail':f'{r.admission_id} missing source_run_id'})
            quarantine.append(dict(r))
    # pack4 drift
    baseline_path=ROOT/'data/fixtures/baseline_admissions.csv'
    if baseline_path.exists():
        base=pd.read_csv(baseline_path,keep_default_na=False)
        now_rate=(admissions['facility_id'].astype(str).str.strip()=='').mean()
        base_rate=(base['facility_id'].astype(str).str.strip()=='').mean()
        delta=float(now_rate-base_rate)
        if delta>=0.40:
            issues.append({'severity':'MEDIUM','rule':'MISSINGNESS_DRIFT','detail':f'facility_id missingness delta={delta:.3f}'})
    # Silver only when schema allows; row-level quarantine excluded by admission_id
    if not missing:
        patients.to_csv(SILVER/'patients.csv',index=False)


    facilities.drop_duplicates('facility_id',keep='first').to_csv(SILVER/'facilities.csv',index=False)
    qadm={str(x.get('admission_id','')) for x in quarantine if isinstance(x,dict)}
    trusted_adm=admissions[~admissions['admission_id'].astype(str).isin(qadm)].copy()


########
    if missing:
        quarantine.extend(admissions.to_dict('records'))
        trusted_adm = admissions.iloc[0:0].copy()
        print(admissions.iloc[0:0])

# CODE ADDED TO make sure quarantine admissions dont show in decision_ready_admissions.csv
    
    if(not missing):
        for r in quarantine:
            if('patient_id' in r and 'admission_id' not in r):
                bad_id = r['patient_id']
                trusted_adm= trusted_adm.loc[trusted_adm['patient_id']!= bad_id].copy()

##############
    trusted_adm.to_csv(SILVER/'admissions.csv',index=False)
    pd.DataFrame(quarantine).to_csv(SILVER/'quarantine.csv',index=False)
    # Gold summary / queue
    high=sum(i['severity']=='HIGH' for i in issues); med=sum(i['severity']=='MEDIUM' for i in issues)
    release='RED' if high else ('YELLOW' if med else 'GREEN')
    # CODE ADDED TO show quarantine patients
    if quarantine:
        print("quarantined admissions:")
        print(pd.DataFrame(quarantine))

    queue=pd.DataFrame([{
        'queue_id':f'Q{i+1:03d}','priority':'P1' if x['severity']=='HIGH' else 'P2',
        'rule':x['rule'],'reason':x['detail'],'recommended_action':'HOLD_AND_REVIEW' if x['severity']=='HIGH' else 'REVIEW',
        'human_decision':'PENDING'
    } for i,x in enumerate(issues)])
    queue.to_csv(GOLD/'review_queue.csv',index=False)
    summary={'release_status':release,'high_issues':high,'medium_issues':med,'issue_count':len(issues),
             'human_review_required':release!='GREEN','gold_rows':len(trusted_adm)}
    (GOLD/'release_summary.json').write_text(json.dumps(summary,indent=2))
    for i in issues: audit.append(audit_event('VALIDATION','pack','BATCH',i['rule'],'FAIL',i['detail']))
    audit.append(audit_event('RELEASE','pack','BATCH','RELEASE_GATE',release,json.dumps(summary)))
    pd.DataFrame(audit).to_csv(GOLD/'audit_trail.csv',index=False)
    trusted_adm.to_csv(GOLD/'decision_ready_admissions.csv',index=False)
    (OUT/'demo_result.json').write_text(json.dumps(summary,indent=2))
    return summary

if __name__=='__main__':
    print(json.dumps(run(),indent=2))
