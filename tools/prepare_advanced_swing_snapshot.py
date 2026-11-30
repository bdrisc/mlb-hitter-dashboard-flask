"""Freeze six previously audited CSVs; no downloads or database writes."""
from __future__ import annotations
import argparse,json
from pathlib import Path
from tools.audit_advanced_swing_reference import load_csv,scope_check
from app.services.savant_advanced_swing import SNAPSHOT,validate_record
from app.services.savant_bat_tracking import load_snapshot as load_bat_tracking_snapshot

SOURCES = {'2025': {'all': {'sha256': '5c744d7dbdada039b8ddbff503506cfda1c2e9c4251faaefdc1bb2fcf4bece85', 'rows': 671, 'url': 'https://baseballsavant.mlb.com/leaderboard/bat-tracking/swing-path-attack-angle?type=batter&seasonStart=2025&seasonEnd=2025&gameType=Regular&minSwings=1&minGroupSwings=1&batSide=&team=&csv=true'}, 'L': {'sha256': 'cbae8d9ae55c9ff4f50fd61d18ccc65de91bb671104696a0ddb0c1374134d88c', 'rows': 304, 'url': 'https://baseballsavant.mlb.com/leaderboard/bat-tracking/swing-path-attack-angle?type=batter&seasonStart=2025&seasonEnd=2025&gameType=Regular&minSwings=1&minGroupSwings=1&batSide=L&team=&csv=true'}, 'R': {'sha256': '374f2355737db3d1c2cea6dcb6f7cb47feb7bb46dea2578f00228e8ba9a08716', 'rows': 435, 'url': 'https://baseballsavant.mlb.com/leaderboard/bat-tracking/swing-path-attack-angle?type=batter&seasonStart=2025&seasonEnd=2025&gameType=Regular&minSwings=1&minGroupSwings=1&batSide=R&team=&csv=true'}}, '2026': {'all': {'sha256': 'd0d9bd90bbbe1f38859a5635bebf7b3e1b0d206641cb9eb79a80bd6b20f83a33', 'rows': 660, 'url': 'https://baseballsavant.mlb.com/leaderboard/bat-tracking/swing-path-attack-angle?type=batter&seasonStart=2026&seasonEnd=2026&gameType=Regular&minSwings=1&minGroupSwings=1&batSide=&team=&csv=true'}, 'L': {'sha256': 'dfc4a7c94d37753d9d6fde8159070070ee497cd9bf2b061105ac51ec47e6e8c3', 'rows': 308, 'url': 'https://baseballsavant.mlb.com/leaderboard/bat-tracking/swing-path-attack-angle?type=batter&seasonStart=2026&seasonEnd=2026&gameType=Regular&minSwings=1&minGroupSwings=1&batSide=L&team=&csv=true'}, 'R': {'sha256': '98d94d9d2108bf711e4ab75b6fbe78783e4709d2e85a13ef9c12211099db8efb', 'rows': 429, 'url': 'https://baseballsavant.mlb.com/leaderboard/bat-tracking/swing-path-attack-angle?type=batter&seasonStart=2026&seasonEnd=2026&gameType=Regular&minSwings=1&minGroupSwings=1&batSide=R&team=&csv=true'}}}

EXPECTED_TWO_SIDE={'2025':68,'2026':77}

def build(source_dir,bat_snapshot):
    out={'schema_version':1,'scope':'regular_season_all_batting_sides','seasons':{}}
    if not bat_snapshot:raise ValueError('Prior published bat tracking snapshot required')
    for y,meta in SOURCES.items():
        refs={s:load_csv(source_dir/f'savant_swing_path_{y}_{s}.csv',m,s,m['rows']) for s,m in meta.items()}
        all_refs=refs['all']; prior=bat_snapshot['seasons'][y]['players']
        if set(all_refs)!=set(prior):raise ValueError(f'{y} published identity mismatch')
        if set(all_refs)!=set(refs['L'])|set(refs['R']):raise ValueError(f'{y} side union mismatch')
        for pid,row in all_refs.items():
            validate_record(row)
            if row['count']!=prior[pid]['competitive_swings']:raise ValueError(f'{y}/{pid} published count mismatch')
            if row['count']!=sum(refs[s].get(pid,{}).get('count',0) for s in ('L','R')):raise ValueError(f'{y}/{pid} side count mismatch')
        diag=scope_check(refs)
        expected=EXPECTED_TWO_SIDE[y]
        if diag['two_side_source_ids']!=expected:raise ValueError('Two-side coverage mismatch')
        for f in ('attack_angle','tilt','attack_direction'):
            if diag['all_vs_count_weighted_side_means'][f]['exact']!=expected:raise ValueError(f'Side mean mismatch {y}/{f}')
        out['seasons'][y]={'source_url':meta['all']['url'],'sha256':meta['all']['sha256'],'side_sources':meta,'players':all_refs}
    return out

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--source-dir',type=Path,default=Path('data/cache/advanced_swing_audit'));a=p.parse_args()
    data=build(a.source_dir,load_bat_tracking_snapshot())
    SNAPSHOT.parent.mkdir(parents=True,exist_ok=True)
    temp=SNAPSHOT.with_suffix('.tmp');temp.write_text(json.dumps(data,sort_keys=True,separators=(',',':'),allow_nan=False)+'\n',encoding='utf-8');temp.replace(SNAPSHOT)
    print(json.dumps({'status':'ADVANCED_SWING_SNAPSHOT_PASS','profiles':{y:len(s['players']) for y,s in data['seasons'].items()},'source_files_verified':6,'snapshot':str(SNAPSHOT)},indent=2))

if __name__=='__main__':main()
