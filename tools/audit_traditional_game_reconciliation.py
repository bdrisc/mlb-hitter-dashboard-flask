"""Read-only targeted game-level comparison for season counting discrepancies.
Uses MLB player game logs, local terminal rows, and cached live feeds for mismatched games.
No automatic fixes. Run from project root after traditional audit.
"""
from __future__ import annotations
import argparse, hashlib, json, sqlite3
from collections import defaultdict
from pathlib import Path
from urllib.parse import urlencode
from tools.audit_traditional_woba import COUNT_KEYS, MLB_COUNTS, get, local_values, num

KEYS=tuple(sorted(COUNT_KEYS))

def differences(local,official):
    return {k:local[k]-official[k] for k in KEYS if local.get(k) is not None and official.get(k) is not None and local[k]!=official[k]}

def counts(stat):
    d={k:num(stat.get(v)) for k,v in MLB_COUNTS.items()}
    for k in ('h','double','triple','hr'):
        if d[k] is None: raise ValueError(f'Missing game count: {k}')
    d['single']=d['h']-d['double']-d['triple']-d['hr'];d['xbh']=d['double']+d['triple']+d['hr']
    for k,v in d.items():
        if v is not None and (v<0 or v!=int(v)):raise ValueError(f'Invalid {k}: {v}')
    return d

def parse_log(raw,year,pid):
    blocks=[b for b in json.loads(raw)['stats'] if b.get('type',{}).get('displayName')=='gameLog' and b.get('group',{}).get('displayName')=='hitting']
    if len(blocks)!=1:raise ValueError('Expected exactly one hitting gameLog block')
    out={}
    for row in blocks[0]['splits']:
        if str(row.get('season',year))!=str(year) or row.get('gameType','R')!='R' or row.get('sport',{}).get('id',1)!=1:raise ValueError('Unexpected game log scope')
        if row.get('player',{}).get('id',pid)!=pid:raise ValueError('Unexpected player')
        game=int(row['game']['gamePk'])
        if game in out:raise ValueError(f'Duplicate game {game}')
        out[game]=counts(row['stat'])
    if not out:raise ValueError('Empty game log')
    return out

def totals(games):
    return {k:sum(v[k] for v in games.values()) if all(v.get(k) is not None for v in games.values()) else None for k in KEYS}

def cached(url,path,offline):
    raw=path.read_bytes() if offline else get(url)
    if not offline:path.write_bytes(raw)
    return raw,{'url':url,'file':str(path),'sha256':hashlib.sha256(raw).hexdigest()}

def feed_plays(raw,pids):
    d=json.loads(raw);out=[]
    for play in d['liveData']['plays']['allPlays']:
        match=play.get('matchup',{});result=play.get('result',{});about=play.get('about',{});batter=match.get('batter',{}).get('id')
        actions=[{'event':e.get('details',{}).get('event'),'eventType':e.get('details',{}).get('eventType'),'description':e.get('details',{}).get('description'),'player':e.get('player'),'replacedPlayer':e.get('replacedPlayer'),'count':e.get('count')} for e in play.get('playEvents',[]) if e.get('type')=='action']
        # Retain all substitutions and plays where affected player is listed as batter.
        if batter in pids or any('substitution' in str(a).lower() or 'switch' in str(a).lower() for a in actions):
            out.append({'atBatIndex':about.get('atBatIndex'),'inning':about.get('inning'),'halfInning':about.get('halfInning'),'batter':match.get('batter'),'pitcher':match.get('pitcher'),'eventType':result.get('eventType'),'description':result.get('description'),'actions':actions})
    return out

def run(args):
    baseline=json.loads(args.baseline.read_text(encoding='utf-8-sig'))
    if baseline.get('status')!='TRADITIONAL_WOBA_AUDIT_COMPLETE':raise ValueError('Expected completed season audit')
    if args.output.resolve()==args.database.resolve() or args.output.resolve()==args.baseline.resolve():raise ValueError('Output must be separate')
    args.source_dir.mkdir(parents=True,exist_ok=True);report={'status':'TRADITIONAL_GAME_RECONCILIATION_COMPLETE','scope':'Read-only; season-discrepant players only; no fixes; official game log totals checked against season snapshot; feed atBatIndex is zero-based, local at_bat_number convention may differ.','players':[],'feeds':{},'errors':[]};affected=defaultdict(set)
    with sqlite3.connect(args.database.resolve(strict=True).as_uri()+'?mode=ro',uri=True) as conn:
        conn.row_factory=sqlite3.Row;conn.execute('PRAGMA query_only=ON')
        for y,s in baseline['seasons'].items():
            year=int(y)
            for r in s['records']:
                delta=differences(r['local'],r['mlb'] or {})
                if not delta:continue
                pid=r['mlbam_id'];print(f'{year} {r["name"]}: {delta}',flush=True)
                entry={'season':year,'mlbam_id':pid,'name':r['name'],'season_difference':delta,'games':[]};report['players'].append(entry)
                try:
                    url=f'https://statsapi.mlb.com/api/v1/people/{pid}/stats?'+urlencode(dict(stats='gameLog',group='hitting',season=year,gameType='R',sportIds=1,limit=1000))
                    raw,meta=cached(url,args.source_dir/f'game_log_{year}_{pid}.json',args.offline);entry['source']=meta
                    official=parse_log(raw,year,pid)
                    season_game_ids={row[0] for row in conn.execute("SELECT game_pk FROM games WHERE season=? AND game_type='R'",(year,))}
                    if set(official)-season_game_ids:raise ValueError(f'Official game log contains games outside local regular-season registry: {sorted(set(official)-season_game_ids)}')
                    bygame=defaultdict(list)
                    for row in conn.execute("SELECT p.* FROM pitches p JOIN games g ON p.game_pk=g.game_pk WHERE g.season=? AND g.game_type='R' AND p.batter_id=? AND p.events IS NOT NULL AND p.events!='' ORDER BY p.game_pk,p.at_bat_number,p.pitch_number",(year,pid)):
                        bygame[row['game_pk']].append(dict(row))
                    local={g:local_values(rows,year)[0] for g,rows in bygame.items()}
                    entry['official_game_sum_difference_vs_season']=differences(totals(official),r['mlb']);entry['local_game_sum_difference_vs_season']=differences(totals(local),r['local'])
                    entry['official_count_fields_unavailable']=[k for k,v in totals(official).items() if v is None]
                    zero={k:0 for k in KEYS}
                    for g in sorted(set(official)|set(local)):
                        a=local.get(g,zero);b=official.get(g,zero);diff=differences(a,b)
                        if not diff:continue
                        affected[g].add(pid)
                        entry['games'].append({'game_pk':g,'difference':diff,'local':{k:a.get(k) for k in KEYS},'official':b,'official_game_log_present':g in official,'local_terminal_rows':[{k:v.get(k) for k in ('game_pk','at_bat_number','pitch_number','batter_id','pitcher_id','events','description','pitch_type','balls','strikes','inning','inning_topbot')} for v in bygame.get(g,[])]})
                    entry['game_difference_sum']={k:sum(g['difference'].get(k,0) for g in entry['games']) for k in KEYS}
                    entry['reconciles_season_delta']=not (set(delta)&set(entry['official_count_fields_unavailable'])) and not entry['official_game_sum_difference_vs_season'] and not entry['local_game_sum_difference_vs_season'] and all(entry['game_difference_sum'][k]==delta.get(k,0) for k in KEYS)
                except Exception as e:entry['error']=str(e);report['errors'].append({'season':year,'mlbam_id':pid,'error':str(e)})
    if not args.skip_feeds:
        for g,pids in sorted(affected.items()):
            try:
                raw,meta=cached(f'https://statsapi.mlb.com/api/v1.1/game/{g}/feed/live',args.source_dir/f'game_feed_{g}.json',args.offline)
                report['feeds'][str(g)]={'source':meta,'affected_players':sorted(pids),'plays':feed_plays(raw,pids)}
            except Exception as e:report['errors'].append({'game_pk':g,'error':str(e)})
    report['summary']={'affected_profiles':len(report['players']),'reconciled_game_deltas':sum(bool(r.get('reconciles_season_delta')) for r in report['players']),'mismatched_games':len(affected),'feeds_saved':len(report['feeds']),'errors':len(report['errors'])}
    args.output.parent.mkdir(parents=True,exist_ok=True);args.output.write_text(json.dumps(report,indent=2,allow_nan=False),encoding='utf-8');print(json.dumps({'status':report['status'],**report['summary']},indent=2));print('Report:',args.output)

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--database',type=Path,default=Path('instance/hitter_dashboard.sqlite3'));p.add_argument('--baseline',type=Path,default=Path('traditional_woba_audit.json'));p.add_argument('--output',type=Path,default=Path('traditional_game_reconciliation.json'));p.add_argument('--source-dir',type=Path,default=Path('data/cache/traditional_game_reconciliation'));p.add_argument('--offline',action='store_true');p.add_argument('--skip-feeds',action='store_true');run(p.parse_args())
if __name__=='__main__':main()
