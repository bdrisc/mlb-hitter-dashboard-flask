"""Reproduce the exact executed descriptive notebook and export a portable JSON bundle.

Offline, reproducible build only. This does not import any unverified new data,
and it never writes to the dashboard's Statcast or FanGraphs tables.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_NOTEBOOK = ROOT / 'data/swing_plus/Swing_Models_Final.ipynb'
DEFAULT_SOURCE = ROOT / 'data/swing_plus/Updated_Swing_Descriptive_Counts.csv'
DEFAULT_OUTPUT = ROOT / 'data/swing_plus/descriptive_v1.json'


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def clean_number(x):
    if x is None or not np.isfinite(float(x)):
        return None
    return float(x)


def build(source=DEFAULT_SOURCE, notebook=DEFAULT_NOTEBOOK, output=DEFAULT_OUTPUT):
    source, notebook, output = Path(source).resolve(), Path(notebook).resolve(), Path(output).resolve()
    data = json.loads(notebook.read_text(encoding='utf8'))
    cells = data['cells']
    # This notebook is a source of record, not a rewritten approximation.
    assert len(cells) == 7 and all(c['cell_type'] == 'code' for c in cells)
    cell0 = ''.join(cells[0]['source'])
    cell1 = ''.join(cells[1]['source'])
    cell2 = ''.join(cells[2]['source'])
    cell3 = ''.join(cells[3]['source'])
    # Set the input path and turn off expensive HTML output. Do not alter model code.
    cell0 = cell0.replace('DATA_PATH = None', f'DATA_PATH = Path({str(source)!r})', 1)
    assert 'EXCLUDE_2023 = True' in cell0 and 'OUTER_FOLDS = 5' in cell0
    scope = {'__name__': 'phase5_notebook_training'}
    for code in (cell0,cell1,cell2,cell3):
        exec(compile(code, str(notebook), 'exec'),scope)
    d, results, scores, references = [scope[k] for k in ('df','results','scores','references')]
    features = list(scope['feature_columns'])
    if features != ['bat_speed','tilt','attack_angle','swing_len','contact_y','attack_direction','side_enc','contact_x']:
        raise ValueError(f'Unexpected notebook features: {features}')
    if len(d) != 1548 or d.player_key.nunique() != 686:
        raise ValueError('Training population differs from audited source.')
    expected = {'contact_rate':(0.04898,0.43978),'xwobacon':(0.03685,0.54757)}
    models, validations = {}, {}
    for target,result in results.items():
        frame = result['data']
        row_metrics = result['metrics'].query('Model == "Ridge" and Evaluation == "Player rows"').iloc[0]
        rmse, r2 = float(row_metrics['RMSE']), float(row_metrics['R²'])
        if abs(rmse-expected[target][0]) > 1e-5 or abs(r2-expected[target][1]) > 1e-4:
            raise ValueError(f'{target} does not reproduce notebook validation: {rmse}, {r2}')
        model = result['model']
        imp, scale, ridge = model.named_steps['imputer'],model.named_steps['scaler'],model.named_steps['ridge']
        # Validation of portable JSON inference against sklearn's exact fitted model.
        imputed = np.where(np.isnan(frame[features].to_numpy(dtype=float)),imp.statistics_,frame[features].to_numpy(dtype=float))
        recreated = ((imputed-scale.mean_)/scale.scale_)@ridge.coef_ + ridge.intercept_
        np.testing.assert_allclose(recreated, model.predict(frame[features]),rtol=0,atol=1e-12)
        validation_base = frame['estimate']
        if not np.isfinite(validation_base).all(): raise ValueError('OOF predictions missing')
        ref = references[target].set_index('year')
        models[target] = {
            'target': target, 'alpha':float(result['alpha']),
            'imputer_medians':[float(v) for v in imp.statistics_],
            'standardize_mean':[float(v) for v in scale.mean_],
            'standardize_scale':[float(v) for v in scale.scale_],
            'coefficients':[float(v) for v in ridge.coef_], 'intercept':float(ridge.intercept_),
            'reference_by_season':{str(year):{'mean':float(ref.loc[year,'mean']),'std':float(ref.loc[year,'std'])} for year in (2024,2025,2026)},
            'observed_bounds':{feat:{'minimum':clean_number(d[feat].min()),'maximum':clean_number(d[feat].max()),'p02':clean_number(d[feat].quantile(.02)),'p98':clean_number(d[feat].quantile(.98))} for feat in features if feat!='side_enc'},
            'validation':{'oof_rmse':rmse,'oof_r2':r2,'oof_mae':float(row_metrics['MAE']),
                          'season_baseline_rmse':float(result['metrics'].query('Model == "Season mean" and Evaluation == "Player rows"').iloc[0]['RMSE']),
                          'fold_type':'nested GroupKFold by MLBAM player (5 outer, 3 inner)'},
        }
        validations[target] = {'rmse':rmse,'r2':r2,'alpha':float(result['alpha'])}
    profiles=[]
    for i,row in d.iterrows():
        rec={'mlbam_id':int(row.player_key),'season':int(row.year),'side':row.side,
             'name':str(row['name']),
             'source':{'contact_rate_swings':int(row['contact_rate_swings']),
                       'contact_events':int(row['contact_events']),
                       'whiff_events':int(row['whiff_events']),
                       'foul_tip_events':int(row['foul_tip_events']),
                       'xwobacon_batted_balls':int(row['xwobacon_batted_balls']),
                       'tracked_swings':int(row['tracked_swings']),
                       'complete_tracking_swings':int(row['complete_tracking_swings']),
                       'tracking_coverage':clean_number(row['tracking_coverage']),
                       'xwobacon_coverage':clean_number(row['xwobacon_coverage']),
                       'competitive_swings':int(row['competitive_swings'])},
             'features':{feat:clean_number(row[feat]) for feat in features},
             'targets':{'contact_rate':clean_number(row.contact_rate),'xwobacon':clean_number(row.xwobacon)},
             'scores':{}}
        for target,result in results.items():
            match=result['data'].loc[result['data']['source_row'].eq(i)]
            if len(match)!=1: raise ValueError('Unexpected missing/duplicate model row')
            m=match.iloc[0];pos=match.index[0];ref=models[target]['reference_by_season'][str(row.year)]
            oof=float(m['estimate']);fit=float(m['fitted_estimate'])
            model=result['model']
            imp,sc,ridge=model.named_steps['imputer'],model.named_steps['scaler'],model.named_steps['ridge']
            vector=np.array([row[k] for k in features],dtype=float)
            vector=np.where(np.isnan(vector),imp.statistics_,vector)
            raw_contributions=((vector-sc.mean_)/sc.scale_)*ridge.coef_
            fit_from_parts=float(ridge.intercept_+raw_contributions.sum())
            np.testing.assert_allclose(fit_from_parts,fit,atol=1e-12)
            score_oof=100+10*(oof-ref['mean'])/ref['std']
            score_fitted=100+10*(fit-ref['mean'])/ref['std']
            rec['scores'][target]={
                'oof_prediction':oof,'oof_plus':float(score_oof),'fold':int(m['fold']),
                'fitted_prediction':fit,'fitted_plus':float(score_fitted),
                'fitted_base':float(ridge.intercept_),
                'fitted_contributions':{k:float(v) for k,v in zip(features,raw_contributions)},
            }
        profiles.append(rec)
    observed = {(r['season'],r['mlbam_id'],r['side']) for r in profiles}
    if len(observed)!=len(profiles): raise ValueError('Duplicate person-season-side')
    years=pd.Series([r['season'] for r in profiles]).value_counts().to_dict()
    if years!={2024:512,2025:514,2026:522}:raise ValueError(f'Wrong cohort sizes: {years}')
    output.parent.mkdir(parents=True,exist_ok=True)
    bundle={
        'schema':'phase5_descriptive_swing_plus_v1',
        'source':{'csv_sha256':sha256(source),'notebook_sha256':sha256(notebook),
                  'data_schema':'descriptive_counts_v1','contact_definition':'foul tips count as whiffs'},
        'notes':{'model_type':'same-season descriptive associations; not a future projection',
                 'oof':'reported plus scores use nested player-held-out OOF estimates',
                 'sensitivity':'hypothetical full-fit linear model response, not causal or prospective',
                 'normalization':'100 + 10 * (prediction - season OOF mean) / season OOF sample std'},
        'features':features,'models':models,'profiles':profiles,
        'counts':{'profiles':len(profiles),'unique_players':len({r['mlbam_id'] for r in profiles}),
                  'seasons':{str(k):v for k,v in sorted(years.items())}}
    }
    output.write_text(json.dumps(bundle,allow_nan=False,separators=(',',':')),encoding='utf8')
    return {'status':'EXACT_NOTEBOOK_VALIDATION_AND_JSON_EXPORT_PASS', 'model_output':str(output),
            'model_sha256':sha256(output),'source_sha256':sha256(source),'notebook_sha256':sha256(notebook),
            'profiles':len(profiles),'validation':validations,'size':output.stat().st_size}


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--source',type=Path,default=DEFAULT_SOURCE)
    ap.add_argument('--notebook',type=Path,default=DEFAULT_NOTEBOOK)
    ap.add_argument('--output',type=Path,default=DEFAULT_OUTPUT)
    args=ap.parse_args()
    print(json.dumps(build(args.source,args.notebook,args.output),indent=2))

if __name__ == '__main__': main()
