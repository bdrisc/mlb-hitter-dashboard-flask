"""Audit the uploaded original 119-column ZIP snapshots and partial backfills.

This runs independently of the user's local database. It checks that records
across both source tiers have valid keys, stable IDs/dates, plausible numerical
ranges, and a detailed account of null tracking fields. It is *not* proof
that MLB's live feed contains no additional events.
"""
from __future__ import annotations
import argparse
import gzip
import hashlib
import io
import json
import zipfile
from collections import Counter
from pathlib import Path
import pandas as pd

FIELDS = ['game_date','game_pk','at_bat_number','pitch_number','pitcher','batter','pitch_type','description',
 'game_type','events','balls','strikes','stand','p_throws','inning','inning_topbot','outs_when_up',
 'home_team','away_team','bb_type','release_speed','release_spin_rate','launch_speed','launch_angle',
 'hc_x','hc_y','estimated_ba_using_speedangle','estimated_slg_using_speedangle',
 'estimated_woba_using_speedangle','woba_value','woba_denom','bat_speed','swing_length',
 'plate_x','plate_z','sz_top','sz_bot','hit_distance_sc']
INPLAY = ['hit_into_play','hit_into_play_no_out','hit_into_play_score']
SWING=['swinging_strike','swinging_strike_blocked','foul','foul_tip',*INPLAY,'missed_bunt','foul_bunt','bunt_foul_tip']
TRACK=['launch_speed','launch_angle','hc_x','hc_y','bat_speed','estimated_woba_using_speedangle']


def read_year(archive, partial):
 frames=[]
 with zipfile.ZipFile(archive) as z:
  members=[m for m in z.namelist() if m.endswith('.csv.gz') and not m.endswith('statcast_2026-09-11_2026-09-14.csv.gz')]
  for member in members:
   with gzip.open(io.BytesIO(z.read(member)), 'rt') as f:
    t=pd.read_csv(f, usecols=lambda n: n in FIELDS, low_memory=False)
   if len(t):
    t['source_tier']='full_119_columns'
    frames.append(t)
 partial_frame=pd.read_csv(partial, low_memory=False)
 partial_frame['source_tier']='partial_research_event'
 frames.append(partial_frame)
 d=pd.concat(frames,ignore_index=True, sort=False)
 return d,len(members)


def analyze(d,year,n_files):
 r={'year':year,'files':n_files,'total_rows':len(d),
    'full_column_rows':int((d.source_tier=='full_119_columns').sum()),
    'partial_event_rows':int((d.source_tier=='partial_research_event').sum())}
 nums=['game_pk','at_bat_number','pitch_number','pitcher','batter','balls','strikes','inning','outs_when_up']
 for n in nums:
  d[n]=pd.to_numeric(d[n],errors='coerce')
 r['duplicate_pitch_key_rows']=int(d.duplicated(['game_pk','at_bat_number','pitch_number']).sum())
 r['invalid_pitch_key_rows']=int((d[['game_pk','at_bat_number','pitch_number']].isna().any(axis=1) | (d[['game_pk','at_bat_number','pitch_number']]<1).any(axis=1)).sum())
 r['invalid_ball_strike_count_rows']=int((~d.balls.between(0,3) | ~d.strikes.between(0,2)).sum())
 r['nonpositive_player_ids']=int((d.batter.le(0)|d.pitcher.le(0)|d.batter.isna()|d.pitcher.isna()).sum())
 r['regular_season_non_R_rows']=int((d.game_type!='R').sum())
 r['date_not_year_rows']=int((pd.to_datetime(d.game_date,errors='coerce').dt.year!=year).sum())
 r['games']=int(d.game_pk.nunique());r['batters']=int(d.batter.nunique());r['pitchers']=int(d.pitcher.nunique())
 r['game_date_conflicts']=int((d.groupby('game_pk').game_date.nunique()>1).sum())
 r['different_batters_same_atbat']=int((d.groupby(['game_pk','at_bat_number']).batter.nunique()>1).sum())
 d.sort_values(['game_pk','at_bat_number','pitch_number'],inplace=True)
 grp=d.groupby(['game_pk','at_bat_number'],sort=False)
 first=grp.pitch_number.first(); prev=grp.pitch_number.shift(1)
 r['plate_appearance_groups']=len(first)
 r['non_1_first_pitch_in_pa']=int((first!=1).sum())
 r['pitch_number_gap_rows']=int(((d.pitch_number-prev)>1).sum())
 r['pitch_number_nonincreasing_rows']=int(((d.pitch_number-prev)<=0).sum())
 for c in TRACK:
  r.setdefault('tracked_non_null',{})[c]=int(d[c].notna().sum())
 r['pitch_type_null']=int(d.pitch_type.isna().sum())
 r['explicit_unclassified_code_rows']=int(d.pitch_type.eq('UN').sum())
 r['normalized_unclassified_event_rows']=r['pitch_type_null']+r['explicit_unclassified_code_rows']
 r['classified_missing_release_speed']=int((d.pitch_type.notna()&d.release_speed.isna()).sum())
 r['null_pitch_type_with_release_speed']=int((d.pitch_type.isna()&d.release_speed.notna()).sum())
 r['unclassified_description_counts']={str(k):int(v) for k,v in d.loc[d.pitch_type.isna(),'description'].fillna('(none)').value_counts().items()}
 r['partial_description_counts']={str(k):int(v) for k,v in d.loc[d.source_tier=='partial_research_event','description'].fillna('(none)').value_counts().items()}
 bbe=d.description.isin(INPLAY)|d.bb_type.notna()
 swing=d.description.isin(SWING)
 r['bbe_description_or_bb_type']=int(bbe.sum());r['swings']=int(swing.sum())
 r['bbe_without_launch_speed']=int((bbe&d.launch_speed.isna()).sum())
 r['bbe_without_hc_x']=int((bbe&d.hc_x.isna()).sum())
 r['swing_without_bat_speed']=int((swing&d.bat_speed.isna()).sum())
 event_per_pa=d.events.notna().groupby([d.game_pk,d.at_bat_number],sort=False).sum()
 r['atbat_groups_with_no_terminal_event']=int((event_per_pa==0).sum())
 r['atbat_groups_with_multiple_events']=int((event_per_pa>1).sum())
 anomaly_cols={
    'release_speed':(0,130),'release_spin_rate':(0,6000),'launch_speed':(0,145),
    'launch_angle':(-90,90),'plate_x':(-15,15),'plate_z':(-15,20),
    'sz_top':(0,8),'sz_bot':(0,7),'bat_speed':(0,125),'swing_length':(0,17),
    'estimated_ba_using_speedangle':(0,1),'estimated_slg_using_speedangle':(0,4.5),
    'estimated_woba_using_speedangle':(0,3),'woba_value':(0,4),
    'woba_denom':(0,1),'hit_distance_sc':(0,800)}
 issues={};examples={}
 for c,(low,high) in anomaly_cols.items():
  s=pd.to_numeric(d[c],errors='coerce')
  m=s.notna() & ~s.between(low,high)
  if m.any():
   issues[c]=int(m.sum()); examples[c]=d.loc[m,['game_pk','at_bat_number','pitch_number',c]].head(8).to_dict('records')
 r['gross_numeric_range_flags']=issues;r['gross_numeric_range_examples']=examples
 return r


def main():
 parser=argparse.ArgumentParser(description=__doc__)
 parser.add_argument('--source-dir',type=Path,default=Path('/mnt/data'))
 parser.add_argument('--cert-dir',type=Path,default=Path('/mnt/data/statcast_certification'))
 parser.add_argument('--output',type=Path,default=Path('supplied_source_deep_audit.json'))
 parser.add_argument('--years',type=int,nargs='+',default=[2025,2026])
 args=parser.parse_args()
 result={'audit':'uploaded_full_119_column_source_plus_recovered_partial_event_2025_2026','seasons':{}}
 if args.output.is_file():
  try: result=json.loads(args.output.read_text())
  except Exception: pass
 for year in args.years:
  print('Scanning',year,flush=True)
  d,n=read_year(args.source_dir/f'{year}.zip',args.cert_dir/f'{year}_missing_pitch_events_partial.csv.gz')
  result['seasons'][str(year)]=analyze(d,year,n)
  result.setdefault('provenance',{})[str(year)]={'archive_name':f'{year}.zip',
    'archive_sha256':hashlib.sha256((args.source_dir/f'{year}.zip').read_bytes()).hexdigest(),
    'partial_backfill_name':f'{year}_missing_pitch_events_partial.csv.gz',
    'partial_backfill_sha256':hashlib.sha256((args.cert_dir/f'{year}_missing_pitch_events_partial.csv.gz').read_bytes()).hexdigest(),
    'exclude_from_2026': 'statcast_2026-09-11_2026-09-14.csv.gz' if year==2026 else None}
  print('Year',year,'total',len(d),'gaps',result['seasons'][str(year)]['pitch_number_gap_rows'],flush=True)
  del d
 args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2,default=str),encoding='utf8')
 print('Saved',args.output)

if __name__=='__main__':main()
