"""Read-only Phase 8 local release candidate audit; no deployment or model fitting."""
from __future__ import annotations
import argparse
import json
import math
import statistics
import time
from collections import Counter, defaultdict
from pathlib import Path

EXPECTED = {2025: (2430, 673), 2026: (2429, 662)}
ENDPOINTS = ('stats', 'analysis', 'visuals', 'swing-mechanics')


def percentile(values, p):
    values = sorted(values)
    return values[max(0, math.ceil(len(values)*p)-1)] if values else None


def rate_errors(stats):
    """Check rate arithmetic only for explicitly ratio-defined metric groups."""
    errors = []
    for section in ('discipline', 'traditional', 'power', 'batted_ball', 'contact_quality'):
        for name, m in stats[section].items():
            if section == 'traditional' and name in ('ops','iso'): continue
            if section == 'contact_quality' and name in ('avg_ev','ev90','avg_la'): continue
            n, d, v = m.get('numerator'), m.get('denominator'), m.get('value')
            if n is None or d is None: continue
            if d == 0:
                if v is not None: errors.append(section+'.'+name+': zero denominator not null')
            elif v is None or abs(v - n/d) > 0.000001:
                errors.append(section+'.'+name+': ratio mismatch')
    return errors


def visual_tracking_errors(stats, visuals, mechanics, season):
    """Cross-module competitive-swing parity and exact 13-region conservation."""
    errors=[]
    if visuals.get('sample',{}).get('bbe')!=stats.get('counts',{}).get('bbe'):errors.append('contact BBE/chart parity')
    zone=visuals['location']['zone_grid']; cells=zone['cells']
    if len(cells)!=13 or {c['zone'] for c in cells}!=set(range(1,10))|set(range(11,15)):
        errors.append('zone cell identities')
    if sum(c['pitches'] for c in cells)!=zone['located_with_zone'] or any(not 0<=c['whiffs']<=c['swings']<=c['pitches'] for c in cells):
        errors.append('zone pitch/swing/whiff conservation')
    if zone['located_with_zone']+zone['located_missing_zone']>visuals['sample']['pitch_rows'] or zone['plane']!=('middle' if season==2026 else 'front'):
        errors.append('zone sample/plane')
    if (not math.isclose(zone['plate_width_ft'],17/12) or not .5<=zone['display_height_ft']<=4
            or zone['dimension_sample']+zone['missing_dimensions']!=zone['located_with_zone']):
        errors.append('zone dimensions')
    inside=[c for c in cells if 1<=c['zone']<=9];outside=[c for c in cells if 11<=c['zone']<=14]
    discipline=stats['discipline'];den=stats['denominators']
    if (zone['classification']!='statcast_zone_code'
            or sum(c['pitches'] for c in inside)!=den['in_zone_pitches']
            or sum(c['pitches'] for c in outside)!=den['out_zone_pitches']
            or sum(c['swings'] for c in inside)!=discipline['z_swing_pct']['numerator']
            or sum(c['swings'] for c in outside)!=discipline['chase_pct']['numerator']
            or zone['located_with_zone']+zone['located_missing_zone']!=den['pitch_rate']):
        errors.append('zone discipline/chart parity')
    t=mechanics['bat_tracking']['overall']; b=stats['bat_tracking']; n=t['competitive_swings']
    if n!=stats['denominators']['competitive_swings'] or n!=b['fast_swing_pct']['denominator'] or n!=t['metrics']['bat_speed']['included'] or n!=b['avg_bat_speed']['denominator']:
        errors.append('competitive swing denominator parity')
    if t['metrics']['swing_len']['included']!=b['avg_swing_length']['numerator']:
        errors.append('competitive swing length count parity')
    for left,right in [(b['avg_bat_speed']['value'],t['metrics']['bat_speed']['value']),(b['avg_swing_length']['value'],t['metrics']['swing_len']['value'])]:
        if (left is None)!=(right is None) or (left is not None and abs(left-right)>.00056):
            errors.append('competitive tracking mean parity')
    f=b['fast_swing_pct']
    if n and (not 0<=f['numerator']<=n or f['value'] is None or abs(f['value']-f['numerator']/n)>1e-6):
        errors.append('fast swing rate arithmetic')
    if not n and f['value'] is not None:errors.append('undefined fast swing rate')
    return errors


def query_count(rows, params):
    """Independent plain-Python pitch-row selection; no dashboard filter helper."""
    def match(r):
        half = (r['inning_half'] or '').lower()
        loc = 'away' if half.startswith('top') else 'home' if half.startswith('bot') else None
        team = r['away_team'] if loc == 'away' else r['home_team'] if loc == 'home' else None
        opp = r['home_team'] if loc == 'away' else r['away_team'] if loc == 'home' else None
        vals = {'pitcher_hand':r['pitcher_throws'], 'batter_side':r['batter_side'],
                'count':f"{r['balls']}-{r['strikes']}", 'team':(team or '').upper(), 'opponent':(opp or '').upper(), 'home_away':loc}
        if any(params.get(k) and params[k] != v for k,v in vals.items()): return False
        day = str(r['game_date'])
        if params.get('date_from') and day < params['date_from']: return False
        if params.get('date_to') and day > params['date_to']: return False
        if not params.get('bucket'): return True
        typ = (r['pitch_type'] or 'UN').upper()
        mode = params.get('group_by','families')
        if mode == 'types': key = typ
        elif mode == 'families':
            key = ('Fastballs' if typ in ('FF','FA','FT','SI','FC') else
                   'Breaking Balls' if typ in ('SL','ST','CU','KC','CS','SV') else
                   'Offspeed' if typ in ('CH','FS','FO','SC') else 'Other/Unknown')
        else:
            v=r['release_speed']
            key=('missing' if v is None or not 0<v<130 else 'lt80' if v<80 else '80_84' if v<85 else
                 '85_89' if v<90 else '90_94' if v<95 else '95_99' if v<100 else 'ge100')
        return key == params['bucket']
    return sum(match(r) for r in rows)


def load_audit_references(contact_report=None):
    """Load distinct snapshot types; the contact reference must never shadow bat tracking."""
    from app.services.savant_bat_tracking import load_snapshot as load_bat_tracking_snapshot
    bat_tracking_snapshot=load_bat_tracking_snapshot()
    contact_reference=None
    if contact_report is not None:
        import hashlib
        from app.services.contact_quality_reconciliation import load_snapshot as load_contact_snapshot
        raw=Path(contact_report).read_bytes()
        if hashlib.sha256(raw).hexdigest()!=load_contact_snapshot()['report_sha256']:
            raise ValueError('Contact report hash mismatch')
        doc=json.loads(raw)
        contact_reference={(int(y),r['id']):r['fresh'] for y,ss in doc['seasons'].items() for r in ss['records']}
    return bat_tracking_snapshot, contact_reference


def run(full=False, traditional_report=None, contact_report=None, advanced_report=None):
    from sqlalchemy import select, func, or_, case
    from app import create_app
    from app.extensions import db
    from app.models import Game, HitterSeason, Pitch, Player, FanGraphsSeason
    from app.services.phase7_scores import SCORE_FILE
    from app.services.savant_bat_tracking import published_tracking
    from app.services.hitter_stats import OFFICIAL_PA_EVENTS
    from app.services.traditional_scoring import load_ledger, OUTCOME_COUNTS
    reference=None
    if traditional_report is not None:
        doc=json.loads(Path(traditional_report).read_text(encoding='utf-8'))
        if doc.get('scoring_reconciliation_status')!='PASS':
            raise ValueError('Traditional reference report has not passed reconciliation')
        reference={(int(y),r['mlbam_id']):r['mlb'] for y,ss in doc['seasons'].items() for r in ss['records']}
    snapshot, contact_reference=load_audit_references(contact_report)
    if contact_reference is not None:
        from tools.verify_contact_reconciliation import compare_metrics
    advanced_reference=None
    if advanced_report is not None:
        from tools.verify_advanced_swing import load_reference,compare_summary,population_errors
        from tools.prepare_advanced_swing_snapshot import build
        from app.services.savant_advanced_swing import load_advanced_snapshot,published_advanced
        advanced_reference=load_reference(advanced_report)
        advanced_snapshot=build(Path('data/cache/advanced_swing_audit'),snapshot)
        if load_advanced_snapshot()!=advanced_snapshot:raise ValueError('Advanced swing snapshot does not match verified CSVs')
    app=create_app({'TESTING':True})
    failures=[]; timings=defaultdict(list); payload_sizes=defaultdict(list); checks=0
    def check(ok, name, scope='global'):
        nonlocal checks
        checks+=1
        if not ok: failures.append({'scope':str(scope),'check':name})
    def request(c, path, params=None, expected=200, timing=None):
        start=time.perf_counter()
        try: res=c.get(path,query_string=params) if params is not None else c.get(path)
        except Exception as exc:
            check(False,path+': '+type(exc).__name__);return None
        elapsed=(time.perf_counter()-start)*1000
        if timing:
            timings[timing].append(elapsed);payload_sizes[timing].append(len(res.data))
        check(res.status_code==expected, f'{path}: HTTP {res.status_code}, expected {expected}')
        if res.status_code!=expected or expected!=200:return None
        if path.startswith('/api/'):
            try:
                return json.loads(res.data,parse_constant=lambda s: (_ for _ in ()).throw(ValueError(s)))
            except ValueError:check(False,path+': invalid strict JSON');return None
        return res
    coverage={}; score_counts=Counter(); filter_cases=0; profiles=0
    with app.app_context(), app.test_client() as c:
        # Never print connection details or credentials.
        dialect=db.engine.dialect.name
        credit_delta=Counter()
        for e in load_ledger()['strikeout_transfers']:
            credit_delta[(e['season'],e['batter_id'])]-=1
            credit_delta[(e['season'],e['credited_batter_id'])]+=1
        check(snapshot is not None,'official Savant bat tracking snapshot present')
        registry=set(db.session.execute(select(HitterSeason.season,HitterSeason.mlb_id)).all())
        check(set(y for y,_ in registry)==set(EXPECTED),'registry seasons')
        check(db.session.scalar(select(func.count()).select_from(Game).where(or_(Game.game_type!='R',Game.game_type.is_(None))))==0,'regular season only')
        for y,(expected_games,expected_hitters) in EXPECTED.items():
            q=(select(Pitch.batter_id,func.count(),func.sum(case((Pitch.events.in_(list(OFFICIAL_PA_EVENTS)),1),else_=0)))
               .join(Game,Game.game_pk==Pitch.game_pk).where(Game.season==y).group_by(Pitch.batter_id))
            groups={int(p):(int(n),int(pa or 0)) for p,n,pa in db.session.execute(q)}
            reg={p for yr,p in registry if yr==y}
            published_ids=set(map(int,(snapshot or {}).get('seasons',{}).get(str(y),{}).get('players',{})))
            check(len(published_ids)==(671 if y==2025 else 660) and published_ids<=reg,'Savant bat tracking snapshot coverage',y)
            games=db.session.scalar(select(func.count()).select_from(Game).where(Game.season==y))
            fg=set(db.session.scalars(select(FanGraphsSeason.mlb_id).where(FanGraphsSeason.season==y)))
            unresolved=db.session.scalar(select(func.count()).select_from(Player).join(HitterSeason,HitterSeason.mlb_id==Player.mlb_id).where(HitterSeason.season==y,or_(Player.player_name.is_(None),Player.player_name=='')))
            coverage[str(y)]={'games':games,'registry':len(reg),'pitch_hitters':len(groups),'pitches':sum(n for n,_ in groups.values()),'terminal_pa':sum(pa for _,pa in groups.values()),'fangraphs_rows':len(fg),'unresolved_names':unresolved,'registry_without_pitches':sorted(reg-set(groups)),'pitches_without_registry':sorted(set(groups)-reg),'fangraphs_missing':sorted(reg-fg),'fangraphs_extra':sorted(fg-reg)}
            check(games==expected_games,'game count',y);check(len(reg)==expected_hitters,'registry count',y);check(set(groups)==reg,'pitch/registry parity',y)
            directory=request(c,'/api/v1/hitters',{'season':y,'limit':3000})
            if directory is not None:check({r['mlbam_id'] for r in directory['hitters']}==reg,'directory identity parity',y)
            ranked=sorted(groups,key=lambda p:(-groups[p][0],p)); small=sorted(groups,key=lambda p:(groups[p][0],p))
            sample=set(ranked[:3]+small[:2]+[p for p in (592450,665742,660271,547180,621493,691406) if p in reg])
            ids=sorted(reg if full else sample)
            for i,pid in enumerate(ids):
                scope=f'{y}/{pid}'; n,pa=groups.get(pid,(0,0)); params={'season':y}
                a=request(c,f'/api/v1/hitters/{pid}/analysis',params,timing='analysis')
                s=request(c,f'/api/v1/hitters/{pid}/stats',params,timing='stats')
                v=request(c,f'/api/v1/hitters/{pid}/visuals',params,timing='visuals')
                m=request(c,f'/api/v1/hitters/{pid}/swing-mechanics',params,timing='swing-mechanics')
                profiles+=1
                if None in (a,s,v,m):continue
                if reference is not None:
                    official=reference.get((y,pid))
                    check(official is not None and all(official.get(k) is None or a['stats']['counts'][k]==official[k] for k in OUTCOME_COUNTS),'official MLB season counting parity',scope)
                if contact_reference is not None:
                    ref=contact_reference.get((y,pid))
                    check(ref is not None and not compare_metrics(a['stats'],ref),'fresh Savant contact replay parity',scope)
                if advanced_reference is not None:
                    tracking=m['bat_tracking'];refs=advanced_reference[y];key=str(pid)
                    check(not population_errors(tracking),'advanced swing population contract',scope)
                    check(key in refs['all'] and not compare_summary(tracking['overall'],refs['all'][key]),'advanced swing independent season replay',scope)
                    for side in ('L','R'):
                        check(not compare_summary(tracking['batting_side'][side],refs[side].get(key)),'advanced swing independent side replay '+side,scope)
                    check(m.get('published_advanced_swing')==published_advanced(pid,y,is_full_season=True,snapshot=advanced_snapshot),'published advanced swing parity',scope)
                delta=credit_delta[(y,pid)]
                check(a['selected_pitches']==n and a['stats']['counts']['pa']==pa+delta,'independent SQL counts plus official credit delta',scope)
                if delta:
                    credit=a['stats'].get('official_batting_credit',{})
                    check(credit.get('physical_terminal_pa')==pa and credit.get('pa_delta')==delta,'separate physical and official PA credit',scope)
                check(all(a['stats'][k]==s[k] for k in a['stats']),'Phase 2/3 metric parity',scope)
                check(v['sample']['pitch_rows']==n and m['bat_tracking']['overall']['pitches']==n,'cross-module count parity',scope)
                problems=visual_tracking_errors(a['stats'],v,m,y)
                check(not problems,'visual/tracking parity: '+str(problems),scope)
                check(sum(g['pitches'] for g in a['groups'])==n,'group partition',scope)
                check(not rate_errors(a['stats']),'rate arithmetic: '+str(rate_errors(a['stats'])),scope)
                check(a['published_fangraphs']==s['published_fangraphs'],'published stat parity',scope)
                pub=published_tracking(pid,y,is_full_season=True,snapshot=snapshot)
                check(a['stats'].get('published_bat_tracking')==s.get('published_bat_tracking')==m.get('published_bat_tracking')==pub,'published bat tracking parity',scope)
                check((pid in fg)==(a['published_fangraphs']['status']=='published_full_season'),'FG availability',scope)
                scores=a['phase7_scores']
                for k,row in scores.items():
                    score_counts[(y,k,row['status'])]+=1
                    check(row['scope']=='full_season','score scope '+k,scope)
                    if row['status']=='retrospective_export':
                        check(isinstance(row['score'],(int,float)) and math.isfinite(row['score']),'finite '+k,scope)
                        if k=='decision_plus':check(isinstance(row.get('display_index'),(int,float)) and math.isfinite(row['display_index']),'finite Decision+ index',scope)
                    else:check(row['score'] is None and row['status']!='snapshot_unavailable','unavailable '+k,scope)
                if pid not in sample:continue
                cols=[Pitch.pitch_type,Pitch.release_speed,Pitch.pitcher_throws,Pitch.batter_side,Pitch.balls,Pitch.strikes,Pitch.inning_half,Game.game_date,Game.home_team,Game.away_team]
                rows=[dict(r) for r in db.session.execute(select(*cols).join(Game,Game.game_pk==Pitch.game_pk).where(Game.season==y,Pitch.batter_id==pid)).mappings()]
                cases=[{'pitcher_hand':h} for h in ('L','R')]+[{'batter_side':h} for h in ('L','R')]+[{'count':f'{b}-{t}'} for b in range(4) for t in range(3)]
                cases += [{'home_away':h} for h in ('home','away')]+[{'date_from':f'{y}-06-01','date_to':f'{y}-06-30'},{'date_from':f'{y}-01-01','date_to':f'{y}-01-01'},{'pitcher_hand':'R','count':'0-0','home_away':'away'}]
                cases += [{'team':t} for t in a['available_teams'][:2]]+ [{'opponent':t} for t in a['available_opponents'][:2]]
                for mode in ('families','types','velocity'):
                    b=request(c,f'/api/v1/hitters/{pid}/analysis',dict(params,group_by=mode),timing='analysis_filtered')
                    if b is None:continue
                    check(b['selected_pitches']==n and b['is_full_season'],'group mode scope',scope)
                    check(b['stats'].get('published_bat_tracking')==pub,'group mode preserves published tracking',scope)
                    cases.extend({'group_by':mode,'bucket':g['key']} for g in b['groups'] if g['pitches']>0)
                for f in cases:
                    filter_cases+=1; par=dict(params,**f); label=scope+' '+str(f); wanted=query_count(rows,f)
                    b=request(c,f'/api/v1/hitters/{pid}/analysis',par,timing='analysis_filtered')
                    w=request(c,f'/api/v1/hitters/{pid}/visuals',par,timing='visuals_filtered')
                    z=request(c,f'/api/v1/hitters/{pid}/swing-mechanics',par,timing='swing-mechanics_filtered')
                    if None in (b,w,z):continue
                    check(b['selected_pitches']==wanted and w['sample']['pitch_rows']==wanted and z['bat_tracking']['overall']['pitches']==wanted,'independent filter count parity',label)
                    problems=visual_tracking_errors(b['stats'],w,z,y)
                    check(not problems,'filtered visual/tracking parity: '+str(problems),label)
                    check(b['phase7_scores']==scores,'full-season scores invariant',label)
                    check(b['stats'].get('published_bat_tracking')==z.get('published_bat_tracking')=={'status':'not_applicable_filtered_scope'},'published bat tracking filter suppression',label)
                    if advanced_reference is not None:
                        check(not population_errors(z['bat_tracking']),'filtered advanced swing population contract',label)
                        check(z.get('published_advanced_swing')=={'status':'not_applicable_filtered_scope'},'published advanced swing filter suppression',label)
                        if set(f)=={'batter_side'}:
                            check(not compare_summary(z['bat_tracking']['overall'],advanced_reference[y][f['batter_side']].get(str(pid))),'filtered advanced batting side replay',label)
                    check(b['published_fangraphs']['status']=='not_applicable_filtered_scope','FG filtered suppression',label)
                    if set(f)!={'batter_side'}:check(z['published_swing_plus']['status']=='not_applicable_filtered_scope','Swing+ filtered suppression',label)
                    check(not rate_errors(b['stats']),'filtered rate arithmetic',label)
                for f in ({'pitcher_hand':'X'},{'count':'4-2'},{'date_from':f'{y-1}-01-01'},{'group_by':'unknown'},{'home_away':'neutral'},{'bucket':'__missing__'}):
                    for end in ('analysis','visuals','swing-mechanics'):request(c,f'/api/v1/hitters/{pid}/{end}',dict(params,**f),expected=400)
            if full:
                for k,expected in [('decision_plus',441 if y==2026 else 0),('respected_plus',489 if y==2025 else 494)]:
                    check(score_counts[(y,k,'retrospective_export')]==expected,'qualified snapshot count '+k,y)
        for path in ('/','/hitter-dashboard','/contact-explorer/?compact=1','/projection-lab/','/projection-lab/cohort.json','/api/v1/ready','/api/v1/coverage','/api/v1/seasons'):
            request(c,path)
        compact=request(c,'/projection-lab/',{'compact':1,'mlbam_id':592450})
        if compact is not None:check(compact.headers.get('X-Frame-Options')=='SAMEORIGIN' and compact.headers.get('Content-Security-Policy')=="frame-ancestors 'self'",'compact projection same-origin security')
        for path in ('/projection-lab/engine.py','/projection-lab/integration_manifest.json','/api/v1/hitters/1/analysis?season=2026'):
            request(c,path,expected=404)
        check(SCORE_FILE.is_file(),'installed Phase 7 score snapshot exists')
    perf={k:{'requests':len(v),'median_ms':round(statistics.median(v),2),'p95_ms':round(percentile(v,.95),2),'max_ms':round(max(v),2),'max_payload_bytes':max(payload_sizes[k])} for k,v in timings.items()}
    return {'status':'PHASE8_LOCAL_API_PASS' if not failures else 'PHASE8_LOCAL_API_FAIL','mode':'all' if full else 'sample','database_dialect':dialect,'coverage':coverage,'profiles_checked':profiles,'filter_cases':filter_cases,'checks':checks,'failure_count':len(failures),'failure_counts_by_check':dict(sorted(Counter(f['check'] for f in failures).items())), 'failures':failures,'score_status_counts':{'/'.join(map(str,k)):v for k,v in score_counts.items()},'performance':perf,'performance_scope':'Sequential in-process Flask requests, no network/browser timing; report-only baseline','limitations':['Full mode covers all hitter-season default endpoints; independent multi-filter matrix is sampled, not all combinations.','No actual public parity or deployment. No model refit or DB changes.','Source certification and browser audit are separate gates.']}


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--all-db-hitters',action='store_true');p.add_argument('--output',type=Path,default=Path('phase8_local_sample.json'));p.add_argument('--traditional-report',type=Path);p.add_argument('--contact-report',type=Path);p.add_argument('--advanced-report',type=Path);a=p.parse_args()
    report=run(a.all_db_hitters,a.traditional_report,a.contact_report,a.advanced_report);a.output.write_text(json.dumps(report,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    print(json.dumps({k:v for k,v in report.items() if k!='failures'}|{'first_failures':report['failures'][:20]},indent=2));raise SystemExit(bool(report['failure_count']))
if __name__=='__main__':main()
