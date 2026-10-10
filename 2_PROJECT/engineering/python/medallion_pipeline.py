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
    # quarantined rows are tracked by their row index in the bronze frame, so the full original row is kept
    issues=[]; audit=[]; q_pat=set(); q_adm=set()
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
                for i,r in bad.iterrows():
                    issues.append({'severity':'HIGH','rule':'NOT_NULL','detail':f'{c} blank for {r.get("patient_id","UNKNOWN")}'})
                    q_pat.add(i)
        # PK: quarantine every copy of a duplicated patient_id (can't tell which copy is correct)
        if 'patient_id' in patients.columns:
            dup=patients[patients['patient_id'].duplicated(keep=False)]
            for pid,rows in dup.groupby('patient_id'):
                issues.append({'severity':'HIGH','rule':'PATIENT_PK_UNIQUE','detail':f'duplicate patient_id {pid} ({len(rows)} rows)'})
                q_pat.update(rows.index)
    # Facility dimension uniqueness / join-cardinality protection
    # quarantine admissions that point at an ambiguous facility_id
    dup_fac=sorted(facilities.loc[facilities['facility_id'].duplicated(keep=False),'facility_id'].unique())
    for fid in dup_fac:
        hit=admissions[admissions['facility_id']==fid]
        issues.append({'severity':'HIGH','rule':'FACILITY_KEY_UNIQUE','detail':f'duplicate facility_id {fid}; held admissions: {",".join(hit["admission_id"]) or "none"}'})
        q_adm.update(hit.index)
    # Temporal validity
    ad=pd.to_datetime(admissions['admit_date'],format='%Y-%m-%d',errors='coerce')
    dd=pd.to_datetime(admissions['discharge_date'],format='%Y-%m-%d',errors='coerce')
    # unparseable or blank dates become NaT, and NaT comparisons are always False,
    # so they must be caught here or they slip past the discharge/admit check below
    bad_date=admissions[ad.isna()|dd.isna()]
    for i,r in bad_date.iterrows():
        cols=[c for c,s in (('admit_date',ad),('discharge_date',dd)) if pd.isna(s[i])]
        issues.append({'severity':'HIGH','rule':'DATE_VALID','detail':f'{r.admission_id} invalid {",".join(cols)}: '+', '.join(repr(r[c]) for c in cols)})
        q_adm.add(i)
    bad_time=admissions[dd<ad]
    for i,r in bad_time.iterrows():
        issues.append({'severity':'HIGH','rule':'DISCHARGE_AFTER_ADMIT','detail':f'{r.admission_id} discharge before admit'})
        q_adm.add(i)
    # lineage
    if 'source_run_id' in admissions.columns:
        badlin=admissions[admissions['source_run_id'].astype(str).str.strip()=='']
        for i,r in badlin.iterrows():
            issues.append({'severity':'HIGH','rule':'LINEAGE_REQUIRED','detail':f'{r.admission_id} missing source_run_id'})
            q_adm.add(i)
    # facility required: an admission with no facility_id can't be joined to the facility dimension
    badfac=admissions[admissions['facility_id'].astype(str).str.strip()=='']
    for i,r in badfac.iterrows():
        issues.append({'severity':'HIGH','rule':'FACILITY_REQUIRED','detail':f'{r.admission_id} missing facility_id'})
        q_adm.add(i)
    # pack4 drift
    baseline_path=ROOT/'data/fixtures/baseline_admissions.csv'
    if baseline_path.exists():
        base=pd.read_csv(baseline_path,keep_default_na=False)
        now_rate=(admissions['facility_id'].astype(str).str.strip()=='').mean()
        base_rate=(base['facility_id'].astype(str).str.strip()=='').mean()
        delta=float(now_rate-base_rate)
        if delta>=0.40:
            issues.append({'severity':'MEDIUM','rule':'MISSINGNESS_DRIFT','detail':f'facility_id missingness delta={delta:.3f}'})
    # Split bronze into silver (trusted) and quarantine. Every bronze row lands in exactly one of the two.
    if missing:
        # schema broken: nothing in the batch can be trusted, so hold every row
        q_pat=set(patients.index); q_adm=set(admissions.index)
    else:
        # admissions belonging to a quarantined patient are held too
        bad_pids=set(patients.loc[list(q_pat),'patient_id'])
        q_adm.update(admissions.index[admissions['patient_id'].isin(bad_pids)])
    patients_q=patients.loc[sorted(q_pat)]
    admissions_q=admissions.loc[sorted(q_adm)]
    patients.drop(index=list(q_pat)).to_csv(SILVER/'patients.csv',index=False)
    trusted_adm=admissions.drop(index=list(q_adm)).copy()
    fac_bad=facilities['facility_id'].isin(dup_fac)
    facilities[~fac_bad].to_csv(SILVER/'facilities.csv',index=False)
    facilities[fac_bad].to_csv(SILVER/'facilities_quarantine.csv',index=False)
    trusted_adm.to_csv(SILVER/'admissions.csv',index=False)
    patients_q.to_csv(SILVER/'patients_quarantine.csv',index=False)
    admissions_q.to_csv(SILVER/'admissions_quarantine.csv',index=False)
    # Gold summary / queue
    high=sum(i['severity']=='HIGH' for i in issues); med=sum(i['severity']=='MEDIUM' for i in issues)
    release='RED' if high else ('YELLOW' if med else 'GREEN')
    # Release gate: a RED batch publishes no gold rows (trusted rows stay in silver for review)
    gold_adm=trusted_adm.iloc[0:0].copy() if release=='RED' else trusted_adm
    # CODE ADDED TO show quarantine patients
    if len(patients_q):
        print("quarantined patients:")
        print(patients_q)
    if len(admissions_q):
        print("quarantined admissions:")
        print(admissions_q)

    queue=pd.DataFrame([{
        'queue_id':f'Q{i+1:03d}','priority':'P1' if x['severity']=='HIGH' else 'P2',
        'rule':x['rule'],'reason':x['detail'],'recommended_action':'HOLD_AND_REVIEW' if x['severity']=='HIGH' else 'REVIEW',
        'human_decision':'PENDING'
    } for i,x in enumerate(issues)])
    queue.to_csv(GOLD/'review_queue.csv',index=False)
    summary={'release_status':release,'high_issues':high,'medium_issues':med,'issue_count':len(issues),
             'human_review_required':release!='GREEN','gold_rows':len(gold_adm)}
    (GOLD/'release_summary.json').write_text(json.dumps(summary,indent=2))
    for i in issues: audit.append(audit_event('VALIDATION','pack','BATCH',i['rule'],'FAIL',i['detail']))
    audit.append(audit_event('RELEASE','pack','BATCH','RELEASE_GATE',release,json.dumps(summary)))
    pd.DataFrame(audit).to_csv(GOLD/'audit_trail.csv',index=False)
    gold_adm.to_csv(GOLD/'decision_ready_admissions.csv',index=False)
    (OUT/'demo_result.json').write_text(json.dumps(summary,indent=2))
    return summary

if __name__=='__main__':
    print(json.dumps(run(),indent=2))
