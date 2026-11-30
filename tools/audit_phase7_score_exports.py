"""Reproduce retrospective export aggregation; never load a model pickle or fit models."""
from __future__ import annotations
import argparse, hashlib, json
from pathlib import Path
import numpy as np
import pandas as pd

ROOT=Path(__file__).resolve().parents[1]
TARGET=ROOT/'app'/'research_data'/'phase7_scores.json'
KEY=['game_pk','at_bat_number','pitch_number']
GROUP=['season','batter']

def need(ok,msg):
    if not bool(ok): raise ValueError(msg)

def close(a,b,label,atol=1e-9):
    need(np.allclose(np.asarray(a,dtype=float),np.asarray(b,dtype=float),rtol=1e-9,atol=atol,equal_nan=True),label)

def sha(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda:f.read(2**20),b''): h.update(block)
    return h.hexdigest()

def unique(frame,keys,label):
    need(not frame[keys].isna().any().any() and not frame.duplicated(keys).any(),label)

def match(left,right,keys):
    unique(left,keys,'duplicate left');unique(right,keys,'duplicate right')
    x=left.merge(right,on=keys,how='outer',suffixes=('_a','_b'),indicator=True,validate='one_to_one')
    need(x._merge.eq('both').all(),'key coverage mismatch: '+str(keys));return x

def decision(folder):
    meta=json.loads((folder/'export_metadata.json').read_text())
    need(meta['season']==2026 and meta['overlap']==[.1,.9] and meta['requires_reconstructed_label'] is True and meta['minimum_supported_pitches']==300 and meta['minimum_supported_games']==20,'Decision metadata')
    need(meta['bundle_sha256']=='c9868c1ec8150bdc2d668cd5ef144a7c374d5e71987d7a45870fee172b240fbd','unexpected declared model hash')
    p=pd.read_csv(folder/'pitch_review_2026.csv.gz',low_memory=False)
    unique(p,KEY,'Decision duplicate keys');need(p.batter.notna().all(),'Decision hitter IDs')
    dates=pd.to_datetime(p.game_date);need(dates.between('2026-03-25','2026-09-27').all(),'Decision dates')
    need(p.swung.isin([0,1]).all() and p.league_swing_probability.between(.02,.98).all() and p.swing_propensity.between(0,1).all(),'Decision actions/probabilities')
    for col in ['supported','within_overlap','has_reconstructed_label','april_may_fit_window']:
        need(p[col].isin([True,False]).all(),'Decision boolean '+col)
    overlap=p.swing_propensity.between(.1,.9);supported=overlap & p.has_reconstructed_label
    need(overlap.eq(p.within_overlap).all() and supported.eq(p.supported).all() and dates.dt.month.isin([4,5]).eq(p.april_may_fit_window).all(),'Decision flags')
    gap=p.swing_value-p.take_value
    need(np.isfinite(gap).all() and np.isfinite(p.decision_runs).all(),'Decision finite scores')
    close(gap,p.swing_take_gap,'Decision gap');close((p.swung-p.league_swing_probability)*gap,p.decision_runs,'Decision pitch formula')
    need((len(p),int(supported.sum()),int((supported & dates.dt.month.eq(9)).sum()))==(699092,463184,59573),'Decision published coverage')
    cov=pd.read_csv(folder/'coverage_audit_2026.csv').set_index('period')
    for period,mask in [('season',pd.Series(True,index=p.index)),*((str(m),dates.dt.to_period('M').eq(m)) for m in sorted(dates.dt.to_period('M').unique()))]:
        n=int(mask.sum());s=int((mask&supported).sum());o=int((mask&overlap).sum());l=p.has_reconstructed_label
        expected=[n,s,o,int((mask&~overlap&l).sum()),int((mask&overlap&~l).sum()),int((mask&~overlap&~l).sum()),100*s/n]
        close(expected,cov.loc[period,['eligible','supported','overlap_only','excluded_overlap_only','excluded_label_only','excluded_both','supported_pct']],'Decision coverage '+period)
    def board(mask,name):
        b=pd.read_csv(folder/name); g=p.loc[mask].groupby('batter').agg(supported_pitches=('decision_runs','size'),supported_games=('game_pk','nunique'),decision_runs=('decision_runs','sum'),april_may_supported_pitches=('april_may_fit_window','sum'))
        a=p.groupby('batter').size().rename('eligible_pitches').to_frame().join(g)
        counts=['supported_pitches','supported_games','april_may_supported_pitches'];a[counts]=a[counts].fillna(0)
        a['supported_pct']=100*a.supported_pitches/a.eligible_pitches
        a['decision_runs_per_100']=100*a.decision_runs/a.supported_pitches.replace(0,np.nan)
        a['qualified']=(a.supported_pitches>=300)&(a.supported_games>=20)
        a['rank']=a.decision_runs_per_100.where(a.qualified).rank(ascending=False,method='min')
        x=match(a.reset_index(),b,['batter'])
        for col in list(a.columns):close(x[col+'_a'],x[col+'_b'],'Decision '+name+' '+col)
        q=b.loc[b.qualified];need(np.isfinite(q[['low_95','high_95']]).all().all() and q.low_95.le(q.high_95).all(),'Decision interval shape')
        return b
    b=board(supported,'leaderboard_2026.csv'); alt=board(overlap,'leaderboard_2026_overlap_only.csv')
    q=b[b.qualified].merge(alt[alt.qualified],on='batter',suffixes=('_a','_b'))
    sens=pd.read_csv(folder/'support_sensitivity_2026.csv').iloc[0]
    close([len(q),q.decision_runs_per_100_a.corr(q.decision_runs_per_100_b,method='spearman'),(q.decision_runs_per_100_a-q.decision_runs_per_100_b).abs().median(),(q.rank_a-q.rank_b).abs().median(),len(set(b.loc[b['rank'].le(25),'batter'])&set(alt.loc[alt['rank'].le(25),'batter']))],sens.tolist(),'Decision support sensitivity')
    records={str(int(r.batter)):{'score':float(r.decision_runs_per_100) if r.qualified else None,'qualified':bool(r.qualified),'supported_pitches':int(r.supported_pitches),'eligible_pitches':int(r.eligible_pitches),'games':int(r.supported_games),'coverage_pct':float(r.supported_pct),'interval':[float(r.low_95),float(r.high_95)] if r.qualified else None} for r in b.itertuples()}
    return records,p,{'rows':len(b),'qualified':int(b.qualified.sum()),'eligible':len(p),'supported':int(supported.sum()),'september_supported':59573,'declared_model_sha256':meta['bundle_sha256'],'model_replay':'not performed; original protocol/bundle absent','intervals':'exported game-bootstrap intervals; not independently replayed'}

def respected(folder,parquet=True):
    m=json.loads((folder/'run_manifest.json').read_text());need(m['mode']=='full_season_retrospective_game_held_out' and m['qualification']==[300,75] and m['required_seasons']==[2025,2026] and m['folds']==5,'Respected manifest')
    b=pd.read_csv(folder/'model_hitter_estimates.csv');r=pd.read_csv(folder/'respected_plus_hitter_report.csv').rename(columns={'Season':'season','MLB_ID':'batter'})
    need(set(b.season)=={2025,2026} and b.score_mode.eq(m['mode']).all(),'Respected scope')
    q=(b.retro_n>=300)&(b.retro_pa>=75);need(q.eq(b.retro_qualified).all(),'Respected qualification')
    close(b.retro_expected-b.retro_actual,b.retro_effect,'Respected gap');close(b.retro_effect*b.retro_reliability,b.retro_effect_shrunk,'Respected shrinkage')
    close((b.retro_tau2/(b.retro_tau2+b.retro_sampling_var)).fillna(0),b.retro_reliability,'Respected reliability')
    close(np.sqrt(b.retro_reliability*b.retro_sampling_var),b.retro_posterior_sd,'Respected SD');close(b.retro_effect_shrunk-1.96*b.retro_posterior_sd,b.retro_lo,'Respected lower');close(b.retro_effect_shrunk+1.96*b.retro_posterior_sd,b.retro_hi,'Respected upper')
    for y,g in b.groupby('season'):
        ref=g.loc[g.retro_n.ge(100)&g.retro_sampling_var.notna()];tau=max(0,float(ref.retro_effect.var(ddof=1)-ref.retro_sampling_var.mean()));close(g.retro_tau2,tau,'Respected tau')
        a=g[g.retro_qualified];center=a.retro_effect_shrunk.mean();scale=a.retro_effect_shrunk.std(ddof=0)
        for k,v in [('retro_effect_shrunk','Retrospective_plus'),('retro_lo','Retrospective_plus_lo'),('retro_hi','Retrospective_plus_hi')]:close(100+10*(a[k]-center)/scale,a[v],'Respected index '+v)
        need(g.loc[~g.retro_qualified,'Retrospective_plus'].isna().all(),'Respected unqualified score')
    x=match(b,r,GROUP)
    for a,c,mult in [('Retrospective_plus','Respected_plus',1),('Retrospective_plus_lo','Score_lo',1),('Retrospective_plus_hi','Score_hi',1),('retro_actual','Zone_pct',100),('retro_expected','Expected_zone_pct',100),('retro_effect','Gap_pp',100),('retro_effect_shrunk','Shrunk_gap_pp',100),('retro_n','Pitches',1),('retro_pa','PA',1),('retro_reliability','Reliability',1),('retro_qualified','Qualified',1)]:close(x[a]*mult,x[c],'Respected report '+c)
    cov=pd.read_csv(folder/'source_coverage.csv').set_index('season');fold=pd.read_csv(folder/'fold_provenance.csv')
    need(cov.coverage_passed.all() and fold[['outer_overlap_games','inner_overlap_games','inner_outer_overlap_games']].eq(0).all().all(),'Respected coverage/provenance')
    close(b.groupby('season').retro_n.sum(),[708367,712242],'Respected counts');close(fold.groupby('season').scored_n.sum(),cov.loc[[2025,2026],'located_eligible_pitches'],'Respected fold counts')
    p=None
    if parquet:
        p=pd.read_parquet(folder/'held_out_pitch_predictions.parquet');unique(p,KEY,'Respected pitch keys')
        loc=p.in_zone.notna();need(p.loc[loc,'prediction_count'].eq(1).all() and p.loc[loc,'retro_expected_zone'].between(0,1).all() and p.loc[~loc,'retro_expected_zone'].isna().all(),'Respected held-out predictions')
        p=p.loc[loc].copy();need(p.in_zone.isin([0,1]).all(),'Respected binary zone')
        assignments=pd.read_csv(folder/'game_assignments.csv'); unique(assignments,['season','game_pk'],'Respected game assignments'); need(assignments.outer_fold.between(0,4).all(),'Respected fold range')
        assignments['expected_fold']=assignments.season.astype(str)+'_retro_game_fold_'+(assignments.outer_fold+1).astype(str)
        observed=p[['season','game_pk','retro_fold']].drop_duplicates().merge(assignments[['season','game_pk','expected_fold']],on=['season','game_pk'],how='left',validate='many_to_one')
        need(observed.retro_fold.eq(observed.expected_fold).all(),'Respected assigned fold mismatch')
        need(p.pa_key.astype(str).eq(p.game_pk.astype(str)+'_'+p.at_bat_number.astype(str)).all(),'Respected PA keys')
        # Every located pitch must be assigned to its game’s sole held-out fold.
        need(p.groupby(['season','game_pk']).retro_fold.nunique().eq(1).all(),'Respected game fold consistency')
        p['residual']=p.retro_expected_zone-p.in_zone
        a=p.groupby(GROUP).agg(retro_n=('residual','size'),retro_actual=('in_zone','mean'),retro_expected=('retro_expected_zone','mean'),retro_effect=('residual','mean'))
        p['centered']=p.residual-p.groupby(GROUP).residual.transform('mean')
        cl=p.groupby(GROUP+['pa_key']).centered.sum().pow(2).groupby(level=[0,1]).agg(['sum','size'])
        a=a.join(cl);a['retro_pa']=a['size'];a['retro_sampling_var']=a['sum']/a.retro_n**2*a['size']/(a['size']-1).clip(lower=1);a.loc[a['size']<2,'retro_sampling_var']=np.nan
        x=match(a.drop(columns=['sum','size']).reset_index(),b,GROUP)
        for k in ['retro_n','retro_actual','retro_expected','retro_effect','retro_pa','retro_sampling_var']:close(x[k+'_a'],x[k+'_b'],'Respected pitch replay '+k)
    records={str(y):{str(int(t.batter)):{'score':float(t.Retrospective_plus) if t.retro_qualified else None,'qualified':bool(t.retro_qualified),'pitches':int(t.retro_n),'pa':int(t.retro_pa),'reliability':float(t.retro_reliability),'interval':[float(t.Retrospective_plus_lo),float(t.Retrospective_plus_hi)] if t.retro_qualified else None} for t in g.itertuples()} for y,g in b.groupby('season')}
    return records,p,{'rows':{str(y):len(g) for y,g in b.groupby('season')},'qualified':{str(y):int(g.retro_qualified.sum()) for y,g in b.groupby('season')},'located':{'2025':708367,'2026':712242},'pitch_replay':parquet,'model_refit':False}

# This is a single, directional, identity-bound exception established by the
# local 2026-11-27 diagnostic. No numeric tolerance or generic mismatch allowance.
KNOWN_ZONE_EXCEPTION = ((823192,83,2), (2026,701852,683734,0), 1)


def reconcile_pitch_rows(rows, wanted_decision, wanted_respected):
    """Consume expected keys, checking each located DB pitch and both identities.

    The expected dictionaries are disposable. No input scores or DB rows change.
    Each row: game, PA, pitch, season, batter, pitcher, located, zone.
    """
    exceptions=[]
    for g,a,p,y,b,pr,located,z in rows:
        key=(int(g),int(a),int(p))
        identity=(int(y),int(b),int(pr))
        if key in wanted_decision:
            need(wanted_decision.pop(key)==identity,'Decision DB pitch identity mismatch: '+str(key))
        if located:
            need(key in wanted_respected,'Unexpected located DB pitch: '+str(key))
            source=wanted_respected.pop(key)
            need(source[:3]==identity,'Respected DB pitch identity mismatch: '+str(key))
            need(z in (0,1),'Invalid DB zone: '+str(key))
            if source[3]!=z:
                need((key,source,int(z))==KNOWN_ZONE_EXCEPTION,'Unrecognized Respected zone disagreement: '+str(key))
                exceptions.append({'game_pk':key[0],'at_bat_number':key[1],'pitch_number':key[2],
                                   'season':identity[0],'batter':identity[1],'pitcher':identity[2],
                                   'source_zone':source[3],'db_zone':int(z),
                                   'disposition':'preserve original source label and score; leave database unchanged',
                                   'cause':'unresolved source snapshot discrepancy'})
        else:
            need(key not in wanted_respected,'Respected source located pitch not located in DB: '+str(key))
    need(not wanted_decision,'Missing Decision exported pitch keys in DB: '+str(len(wanted_decision)))
    need(not wanted_respected,'Missing Respected located pitch keys in DB: '+str(len(wanted_respected)))
    need(len(exceptions)<=1,'Duplicate documented exception')
    return exceptions


def check_db(dec,res,records):
    from sqlalchemy import select,func,case,and_
    from app import create_app
    from app.extensions import db
    from app.models import Game,Pitch,HitterSeason
    from app.services.phase7_queries import valid_zone_sql
    from app.services.phase7_discipline import ORDINARY
    app=create_app({'TESTING':True})
    with app.app_context():
        pairs=set((int(y),int(b)) for y,b in db.session.execute(select(HitterSeason.season,HitterSeason.mlb_id)))
        for model in records.values():
            for y,board in model.items():need(all((int(y),int(b)) in pairs for b in board),'Model hitter absent from DB '+y)
        zone=case((and_(func.abs(Pitch.plate_x)<=17/24,Pitch.plate_z>=Pitch.sz_bot,Pitch.plate_z<=Pitch.sz_top),1),else_=0)
        located=case((and_(Pitch.description.in_(ORDINARY),valid_zone_sql()),1),else_=0)
        wanted_decision={tuple(map(int,t[:3])):(2026,int(t[3]),int(t[4])) for t in dec[KEY+['batter','pitcher']].itertuples(index=False,name=None)}
        wanted_respected={tuple(map(int,t[:3])):tuple(map(int,t[3:])) for t in res[KEY+['season','batter','pitcher','in_zone']].itertuples(index=False,name=None)}
        query=(select(Pitch.game_pk,Pitch.at_bat_number,Pitch.pitch_number,Game.season,Pitch.batter_id,Pitch.pitcher_id,located,zone)
               .select_from(Pitch).join(Game,Game.game_pk==Pitch.game_pk).where(Game.season.in_([2025,2026])).execution_options(yield_per=10000))
        exceptions=reconcile_pitch_rows(db.session.execute(query),wanted_decision,wanted_respected)
    return {'hitter_seasons_checked':len(pairs),'respected_located_aggregates_checked':int(res.groupby(GROUP).ngroups),
            'decision_export_pitch_keys':len(dec),'respected_export_pitch_keys':len(res),
            'all_respected_located_pitch_keys_and_identities_match':True,
            'all_decision_export_pitch_keys_and_identities_match':True,
            'respected_zone_labels_compared':len(res),
            'respected_zone_labels_exact_matches':len(res)-len(exceptions),
            'respected_zone_exceptions':exceptions,
            'unexpected_respected_zone_disagreements':0,
            'zone_reconciliation':'exact per-pitch match except documented source snapshot discrepancy, if present'}

def build(d,r,parquet=True,db_check=False):
    pins=json.loads((ROOT/'docs'/'PHASE7_SCORE_EXPORT_SOURCE_AUDIT.json').read_text())['sources']
    sources={str(p.name):sha(p) for f in (d,r) for p in sorted(f.iterdir()) if p.is_file() and p.suffix in ('.csv','.gz','.json','.parquet')}
    need(all(sources.get(name)==digest for name,digest in pins.items()),'Original score export hash mismatch or missing file')
    drec,dp,da=decision(d);rrec,rp,ra=respected(r,parquet)
    records={'decision_plus':{'2026':drec},'respected_plus':rrec}
    report={'status':'PHASE7_RETROSPECTIVE_EXPORT_AGGREGATION_PASS','decision':da,'respected':ra,'db':check_db(dp,rp,records) if db_check else None,'sources':sources}
    return {'schema':1,'scope':'full_season_retrospective_export','models':records},report

def main():
    p=argparse.ArgumentParser();p.add_argument('--decision-dir',type=Path,required=True);p.add_argument('--respected-dir',type=Path,required=True);p.add_argument('--output',type=Path,default=Path('phase7_score_export_audit.json'));p.add_argument('--summary-only',action='store_true');p.add_argument('--skip-db',action='store_true');p.add_argument('--install',action='store_true');a=p.parse_args()
    if a.summary_only and not a.skip_db:p.error('--summary-only requires --skip-db')
    if a.install and (a.summary_only or a.skip_db):p.error('Installation requires full parquet and DB checks')
    bundle,report=build(a.decision_dir,a.respected_dir,not a.summary_only,not a.skip_db)
    if a.install:
        bundle['verification']={'export_aggregation':True,'respected_pitch_replay':True,'database_key_check':True,'decision_frozen_model_replayed':False,'source_hashes':report['sources'],'database_reconciliation':report['db']}
        TARGET.parent.mkdir(parents=True,exist_ok=True);tmp=TARGET.with_suffix('.tmp');tmp.write_text(json.dumps(bundle,allow_nan=False,separators=(',',':'))+'\n',encoding='utf-8');tmp.replace(TARGET)
    a.output.write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8');print(json.dumps(report,indent=2))
if __name__=='__main__':main()
