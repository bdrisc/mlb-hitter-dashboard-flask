"""Stdlib-only offline verification of the exact descriptive Swing+ source and export."""
import argparse
import csv
import hashlib
import json
import math
from collections import Counter
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
DATA=ROOT/'data/swing_plus'

def digest(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()

def prediction(model, features, keys, target):
    value=float(model['intercept'])
    for key,med,mu,sd,coef in zip(keys,model['imputer_medians'],model['standardize_mean'],model['standardize_scale'],model['coefficients']):
        if sd<=0:raise ValueError('Invalid scaler standard deviation')
        x=features[key]
        value+=((float(med) if x is None else float(x))-float(mu))/float(sd)*float(coef)
    return max(0,min(1,value)) if target=='contact_rate' else max(0,value)

def run():
    b=json.load((DATA/'descriptive_v1.json').open())
    assert b['schema']=='phase5_descriptive_swing_plus_v1'
    assert b['counts']['seasons']=={'2024':512,'2025':514,'2026':522}
    assert b['source']['csv_sha256']==digest(DATA/'Updated_Swing_Descriptive_Counts.csv')
    assert b['source']['notebook_sha256']==digest(DATA/'Swing_Models_GitHub_equivalent.ipynb')
    source={(int(r['year']),int(r['batter_id']),r['stand']):r for r in csv.DictReader((DATA/'Updated_Swing_Descriptive_Counts.csv').open(newline='',encoding='utf8')) if int(r['year'])>=2024}
    assert len(source)==1548
    records=set();max_error=0;checks=0
    for row in b['profiles']:
        key=(int(row['season']),int(row['mlbam_id']),row['side'])
        assert key not in records
        records.add(key)
        raw=source[key]
        for target,col in (('contact_rate','Contact_pct'),('xwobacon','xwOBAcon')):
            assert math.isclose(float(raw[col]),row['targets'][target],abs_tol=1e-10,rel_tol=0)
            fit=prediction(b['models'][target],row['features'],b['features'],target)
            error=abs(fit-row['scores'][target]['fitted_prediction']);max_error=max(max_error,error)
            assert error<1e-9,(key,target,error)
            assert math.isclose(b['models'][target]['intercept']+sum(row['scores'][target]['fitted_contributions'].values()),fit,abs_tol=1e-9)
            checks+=1
        for col in ('contact_rate_swings','contact_events','whiff_events','foul_tip_events','xwobacon_batted_balls'):
            assert int(raw[col])==row['source'][col],(key,col)
    assert records==set(source)
    m=b['models']
    assert math.isclose(m['contact_rate']['validation']['oof_rmse'],.04897638402193669,abs_tol=1e-12)
    assert math.isclose(m['xwobacon']['validation']['oof_rmse'],.036854497013976174,abs_tol=1e-12)
    assert len({r['mlbam_id'] for r in b['profiles'] if r['season']==2025})==482
    assert len({r['mlbam_id'] for r in b['profiles'] if r['season']==2026})==490
    return {'status':'PHASE5_FROZEN_MODEL_SOURCE_PASS','source_rows':len(source),
            'full_fit_checks':checks,'max_prediction_error':max_error,
            'model_sha256':digest(DATA/'descriptive_v1.json'),
            'input_sha256':digest(DATA/'Updated_Swing_Descriptive_Counts.csv'),
            'original_notebook_code':'GitHub my-portfolio Swing_Models.ipynb @ e6e8976f76ad643531ad76d523c33dab448d0c27',
            'validation':{t:m[t]['validation'] for t in m}}

def main():
    p=argparse.ArgumentParser();p.add_argument('--output',default='phase5_frozen_model_audit.json');a=p.parse_args()
    result=run();Path(a.output).write_text(json.dumps(result,indent=2),encoding='utf8')
    print(json.dumps({k:v for k,v in result.items() if k!='validation'},indent=2))

if __name__=='__main__':main()
