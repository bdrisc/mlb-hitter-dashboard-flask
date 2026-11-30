"""Read-only diagnostic of the original Phase 7 Respected+ DB reconciliation gate."""
from pathlib import Path
import argparse
import json
import pandas as pd
from sqlalchemy import and_, case, func, select, tuple_
from app import create_app
from app.extensions import db
from app.models import Game, Pitch
from app.services.phase7_queries import valid_zone_sql
from app.services.phase7_discipline import ORDINARY
from tools.audit_phase7_score_exports import sha

KEY = ['game_pk', 'at_bat_number', 'pitch_number']
GROUP = ['season', 'batter']
ROOT = Path(__file__).resolve().parents[1]


def run(folder, out):
    source = folder / 'held_out_pitch_predictions.parquet'
    pins = json.loads((ROOT/'docs'/'PHASE7_SCORE_EXPORT_SOURCE_AUDIT.json').read_text())['sources']
    if sha(source) != pins[source.name]:
        raise ValueError('Source parquet checksum mismatch')
    raw = pd.read_parquet(source, columns=KEY+GROUP+['pitcher','in_zone'])
    if raw.duplicated(KEY).any() or raw[KEY+GROUP].isna().any().any():
        raise ValueError('Unexpected source key problem')
    src = raw.loc[raw.in_zone.notna()].copy()
    expected = src.groupby(GROUP).in_zone.agg(n_source='size',z_source='sum')
    app = create_app({'TESTING':True})
    with app.app_context():
        zone = case((and_(func.abs(Pitch.plate_x)<=17/24,
                         Pitch.plate_z>=Pitch.sz_bot,Pitch.plate_z<=Pitch.sz_top),1),else_=0)
        eligible = and_(Game.season.in_([2025,2026]),Pitch.description.in_(ORDINARY),valid_zone_sql())
        base = select(Game.season,Pitch.batter_id,func.count(),func.sum(zone)).select_from(Pitch).join(Game,Game.game_pk==Pitch.game_pk).where(eligible).group_by(Game.season,Pitch.batter_id)
        observed = pd.DataFrame(db.session.execute(base).all(),columns=GROUP+['n_db','z_db']).set_index(GROUP)
        groups = expected.join(observed,how='outer').fillna(0).astype('int64')
        groups['n_delta'] = groups.n_db-groups.n_source
        groups['z_delta'] = groups.z_db-groups.z_source
        bad = groups.loc[groups.n_delta.ne(0)|groups.z_delta.ne(0)].reset_index()
        out.mkdir(parents=True,exist_ok=True)
        bad.to_csv(out/'hitter_season_differences.csv',index=False)
        counts = {'source_only_located':0,'db_only_located':0,'matched_zone_disagreement':0,'matched_identity_disagreement':0}
        issues = pd.DataFrame()
        if len(bad):
            pairs = [tuple(map(int,t)) for t in bad[GROUP].itertuples(index=False,name=None)]
            # Fetch eligible located DB pitches only for affected hitter-seasons.
            detail = select(Pitch.game_pk,Pitch.at_bat_number,Pitch.pitch_number,Game.season,Pitch.batter_id,Pitch.pitcher_id,zone,Pitch.plate_x,Pitch.plate_z,Pitch.sz_bot,Pitch.sz_top,Pitch.description).select_from(Pitch).join(Game,Game.game_pk==Pitch.game_pk).where(eligible,tuple_(Game.season,Pitch.batter_id).in_(pairs))
            names = KEY+['season_db','batter_db','pitcher_db','zone_db','plate_x_db','plate_z_db','sz_bot_db','sz_top_db','description_db']
            dbrows = pd.DataFrame(db.session.execute(detail).all(),columns=names)
            # Include source rows matching the affected groups OR DB pitch keys,
            # so an identity change is distinguishable from a missing key.
            source_group = src.merge(bad[GROUP],on=GROUP,how='inner',validate='many_to_one')
            source_key = src.merge(dbrows[KEY],on=KEY,how='inner',validate='one_to_one')
            selected = pd.concat([source_group,source_key],ignore_index=True).drop_duplicates(KEY).rename(columns={'season':'season_source','batter':'batter_source','pitcher':'pitcher_source','in_zone':'zone_source'})
            m = selected.merge(dbrows,on=KEY,how='outer',indicator=True,validate='one_to_one')
            both = m._merge.eq('both')
            flags = {'source_only_located':m._merge.eq('left_only'),'db_only_located':m._merge.eq('right_only'),'matched_zone_disagreement':both & m.zone_source.ne(m.zone_db),'matched_identity_disagreement':both & (m.season_source.ne(m.season_db)|m.batter_source.ne(m.batter_db)|m.pitcher_source.ne(m.pitcher_db))}
            for name, mask in flags.items():
                m[name] = mask
                counts[name] = int(mask.sum())
            issues = m.loc[m[list(flags)].any(axis=1)].copy()
            issues['abs_x_minus_zone_boundary'] = issues.plate_x_db.abs()-17/24
            issues['z_minus_bottom'] = issues.plate_z_db-issues.sz_bot_db
            issues['z_minus_top'] = issues.plate_z_db-issues.sz_top_db
        issues.to_csv(out/'pitch_differences.csv',index=False)
        report = {'status':'DIAGNOSTIC_COMPLETE_NO_INSTALL','source_sha256_verified':True,'affected_hitter_seasons':len(bad),'season_totals':{str(y):{str(k):int(v) for k,v in row.items()} for y,row in groups.groupby(level=0).sum().iterrows()},'pitch_issue_counts_in_affected_groups':counts,'first_15_hitter_season_differences':bad.head(15).to_dict('records'),'first_10_pitch_differences':json.loads(issues.head(10).to_json(orient='records')),'note':'Read-only; no model fitting, source changes, score installation or database writes. Pitch details limited to groups failing original aggregate gate.'}
        (out/'report.json').write_text(json.dumps(report,indent=2,allow_nan=False)+'\n',encoding='utf-8')
        print(json.dumps(report,indent=2,allow_nan=False))

if __name__ == '__main__':
    parser=argparse.ArgumentParser(); parser.add_argument('--respected-dir',required=True,type=Path);parser.add_argument('--output-dir',type=Path,default=Path('phase7_db_diagnostic'));args=parser.parse_args();run(args.respected_dir,args.output_dir)
