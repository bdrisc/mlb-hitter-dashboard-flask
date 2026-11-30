"""Verify original Decision+ V11 freeze and re-evaluate saved September 2026 pitch scores.

NEVER deserializes the model bundle.  A verified checksum is not proof that a
pickle is safe to unpickle or that the counterfactual estimator is valid.
No new Decision+ hitter score is exported by this gate.
"""
from __future__ import annotations
import argparse, gzip, hashlib, json
from pathlib import Path

EXPECTED_N=59573
EXPECTED_GAIN=.3484
SEPT_START,SEPT_END='2026-09-01','2026-09-30'
REQUIRED={'game_pk','at_bat_number','pitch_number','game_date','swung','e','reconstructed_rv',
          'delta_run_exp','heuristic','direct_savant_policy','savant_swing','savant_take'}


def sha256(path):
    h=hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda:stream.read(2**20),b''):h.update(block)
    return h.hexdigest()


def examine_freeze(folder):
    folder=Path(folder)
    protocol,bundle=folder/'protocol.json',folder/'models.pkl.gz'
    if not protocol.is_file() or not bundle.is_file():
        return {'status':'DECISION_PLUS_BLOCKED_MISSING_FROZEN_ARTIFACTS',
                'path':str(folder),'required':['protocol.json','models.pkl.gz'],
                'model_scores_released':False}
    meta=json.loads(protocol.read_text(encoding='utf-8'))
    if meta.get('synthetic') is not False:raise ValueError('Synthetic or unspecified V11 freeze is not publishable')
    if sha256(bundle)!=meta.get('bundle_sha256'):raise ValueError('V11 bundle SHA-256 mismatch')
    rules=meta.get('rules',{})
    for k,v in {'primary_overlap':.1,'primary_reward':'savant','primary_policy':'direct_savant',
                'primary_baseline':'heuristic','primary_estimator':'doubly_robust'}.items():
        if rules.get(k)!=v:raise ValueError(f'V11 release protocol mismatch: {k}')
    if meta.get('candidate_window')!=['2026-04-01','2026-05-31'] or meta.get('nuisance_reference_end')!='2026-07-15':
        raise ValueError('V11 freeze training/reference temporal specification differs')
    if list(rules.get('window',[]))!=['2027-08-01','2027-09-30']:
        raise ValueError('Expected prospective holdout is August–September 2027')
    records=meta.get('reproduction',[])
    if len(records)!=1 or int(records[0].get('n',-1))!=EXPECTED_N or abs(float(records[0].get('gain',1e10))-EXPECTED_GAIN)>.0002:
        raise ValueError('Original 2026 September reproduction does not match V11 published protocol')
    sources=meta.get('source_2026',[])
    if not isinstance(sources,list) or not sources:
        raise ValueError('V11 input provenance source_2026 is missing')
    matched_sources=0; missing_sources=[]
    for item in sources:
        if not isinstance(item,dict) or not isinstance(item.get('file'),str) or not isinstance(item.get('sha256'),str):
            raise ValueError('Malformed V11 input source record')
        file=Path(item['file'])
        if file.is_file():
            if sha256(file)!=item['sha256']:
                raise ValueError('2026 source input checksum mismatch: '+str(file))
            matched_sources+=1
        else:
            missing_sources.append(item['file'])
    result={'status':'DECISION_PLUS_V11_FREEZE_HASH_PASS_TEMPORAL_REPLAY_PENDING',
            'path':str(folder),'bundle_sha256':sha256(bundle),
            'original_temporal_n':EXPECTED_N,'original_temporal_gain_runs_per_100':float(records[0]['gain']),
            'frozen_versions':meta.get('versions',{}),'model_scores_released':False,
            'source_2026_expected_files':len(sources),'source_2026_files_hash_verified':matched_sources,
            'source_2026_unavailable_paths':missing_sources[:5],
            'input_provenance_reverified':len(missing_sources)==0,
            'note':'This confirms byte integrity and protocol settings only; no pickle is loaded or trusted.'}
    export=folder/'september_2026_reproduction_pitches.csv.gz'
    if export.is_file():
        result.update(replay_september(export))
    else:
        result['status']='DECISION_PLUS_BLOCKED_MISSING_SEPTEMBER_REPLAY_EXPORT'
        result['needed']='september_2026_reproduction_pitches.csv.gz from the original V11 freeze'
    return result


def replay_september(export, draws=1000):
    import pandas as pd
    import numpy as np
    df=pd.read_csv(export,compression='gzip',low_memory=False)
    missing=REQUIRED.difference(df)
    if missing:raise ValueError('Missing original scoring columns: '+', '.join(sorted(missing)))
    if df.duplicated(['game_pk','at_bat_number','pitch_number']).any():raise ValueError('Duplicate pitch keys in V11 export')
    dates=pd.to_datetime(df.game_date,errors='coerce')
    if dates.isna().any() or not dates.between(SEPT_START,SEPT_END).all():raise ValueError('Temporal leakage: replay has non-September 2026 pitch')
    valid=df.reconstructed_rv.notna() & df.delta_run_exp.notna() & df.e.between(.1,.9)
    x=df.loc[valid].copy()
    if len(x)!=EXPECTED_N:raise ValueError(f'V11 supported pitch count {len(x)} differs from {EXPECTED_N}')
    if not x.swung.isin([0,1]).all() or not x.heuristic.isin([0,1]).all() or not x.direct_savant_policy.isin([0,1]).all():
        raise ValueError('Invalid recorded swing or policy actions')
    if x[list(REQUIRED.difference({'game_date','game_pk','at_bat_number','pitch_number'}))].isna().any().any():
        raise ValueError('Missing required numeric scores in supported September pitches')
    e=x.e.to_numpy(dtype=float);a=x.swung.to_numpy(dtype=int);y=x.delta_run_exp.to_numpy(dtype=float)
    mu_s=x.savant_swing.to_numpy(dtype=float);mu_t=x.savant_take.to_numpy(dtype=float)
    if not np.isfinite(np.column_stack([e,a,y,mu_s,mu_t])).all():raise ValueError('Nonfinite counterfactual/reward values')
    mu_a=np.where(a==1,mu_s,mu_t)
    def dr(policy):
        pi=policy.to_numpy(dtype=float)
        importance=np.where(a==1,pi,1-pi)/np.where(a==1,e,1-e)
        return pi*mu_s+(1-pi)*mu_t+importance*(y-mu_a)
    gains=100*(dr(x.direct_savant_policy)-dr(x.heuristic))
    point=float(gains.mean())
    if abs(point-EXPECTED_GAIN)>.0002:raise ValueError(f'2026 September temporal reward mismatch: {point:.6f} vs {EXPECTED_GAIN:.4f}')
    games=pd.DataFrame({'game_pk':x.game_pk,'gain':gains}).groupby('game_pk').gain.agg(['sum','size'])
    rng=np.random.default_rng(817)
    simulations=[]
    sums=games['sum'].to_numpy();cnt=games['size'].to_numpy();ng=len(games)
    for _ in range(draws):
        ix=rng.integers(0,ng,size=ng)
        simulations.append(float(sums[ix].sum()/cnt[ix].sum()))
    lo,hi=np.quantile(simulations,[.025,.975])
    return {'status':'DECISION_PLUS_V11_SEPTEMBER_2026_REPLAY_PASS_RESEARCH_ONLY',
            'replay_source_sha256':sha256(export),'scored_september_pitches':len(df),
            'dual_label_pitches':int((df.reconstructed_rv.notna() & df.delta_run_exp.notna()).sum()),
            'supported_september_pitches':len(x),'supported_games':ng,
            'coverage_of_eligible_pct':round(100*len(x)/len(df),2) if len(df) else None,
            'gain_runs_per_100_pitches':round(point,6),
            'game_cluster_95_ci_runs_per_100':[round(float(lo),5),round(float(hi),5)],
            'heldout_period':'September 2026; train April–May, other nuisance/propensity through August',
            'model_scores_released':False,
            'release_limit':'Retrospective policy replay only. 2027 prospective holdout, player repeatability and video confirmation remain unproven.'}


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--freeze-dir',default='decision_plus_data/outputs/v11_prospective/frozen_2026')
    parser.add_argument('--output',default='phase7_decision_freeze_audit.json')
    args=parser.parse_args()
    report=examine_freeze(args.freeze_dir)
    Path(args.output).write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    print(json.dumps({**report,'report':args.output},indent=2))

if __name__=='__main__':main()
