"""Pass 5: independent filtered ledger and cross-section API audit, SQLite read-only."""
from __future__ import annotations
import argparse,json,math,sqlite3,statistics,time
from collections import Counter,defaultdict
from pathlib import Path

SW=set('swinging_strike swinging_strike_blocked foul foul_tip hit_into_play hit_into_play_no_out hit_into_play_score missed_bunt foul_bunt bunt_foul_tip swinging_pitchout'.split())
WH=set('swinging_strike swinging_strike_blocked foul_tip missed_bunt swinging_pitchout'.split())
CO=SW-WH
PH=SW|set('ball blocked_ball called_strike hit_by_pitch pitchout'.split())
INPLAY=set('hit_into_play hit_into_play_no_out hit_into_play_score'.split())
K={'strikeout','strikeout_double_play'}; BB={'walk','intent_walk'}; SF={'sac_fly','sac_fly_double_play'}; SH={'sac_bunt','sac_bunt_double_play'}; H={'single','double','triple','home_run'}
PA=K|BB|SF|SH|H|set('hit_by_pitch catcher_interf field_out force_out grounded_into_double_play field_error fielders_choice double_play fielders_choice_out triple_play'.split())
NOAB=BB|SF|SH|{'catcher_interf','hit_by_pitch'}
WEIGHTS={2025:(.691,.722,.882,1.252,1.584,2.037),2026:(.698,.729,.890,1.261,1.596,2.049)}
ADV={'attack_angle':'attack_angle','tilt':'swing_path_tilt','attack_direction':'attack_direction','contact_x':'intercept_ball_minus_batter_pos_x_inches','contact_y':'intercept_ball_minus_batter_pos_y_inches'}
KEYS=('game_pk','at_bat_number','pitch_number','batter_id','pitcher_id')
EXPECTED={2025:(2430,673,712528),2026:(2429,662,716792)}

def desc(r):return (r.get('description') or '').lower()
def code(r):return (r.get('pitch_type') or '').upper()
def valid(v,lo,hi,strict=False):return isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v) and (lo<v<hi if strict else lo<=v<=hi)
def key(r):return tuple(r.get(k) for k in KEYS)
def family(r):
    t=code(r)
    return 'Fastballs' if t in {'FF','FA','FT','SI','FC'} else 'Breaking Balls' if t in {'SL','ST','CU','KC','CS','SV'} else 'Offspeed' if t in {'CH','FS','FO','SC'} else 'Other/Unknown'
def bucket(r,mode):
    if mode=='families':return family(r)
    if mode=='types':return code(r) or 'UN'
    v=r.get('release_speed')
    if not valid(v,0,130,True):return 'missing'
    return next((k for hi,k in [(80,'lt80'),(85,'80_84'),(90,'85_89'),(95,'90_94'),(100,'95_99')] if v<hi),'ge100')
def attributes(r):
    half=(r.get('inning_half') or '').lower(); loc='away' if half.startswith('top') else 'home' if half.startswith('bot') else None
    team=r.get(loc+'_team') if loc else None; opp=r.get(('home' if loc=='away' else 'away')+'_team') if loc else None
    return {'pitcher_hand':r.get('pitcher_throws'),'batter_side':r.get('batter_side'),'count':f"{r.get('balls')}-{r.get('strikes')}",'home_away':loc,'team':(team or '').upper(),'opponent':(opp or '').upper()}
def select_rows(rows,f):
    out=[]
    for r in rows:
        if any(f.get(k) is not None and f[k]!=v for k,v in attributes(r).items()):continue
        d=str(r.get('game_date') or '')
        if f.get('date_from') and d<f['date_from'] or f.get('date_to') and (not d or d>f['date_to']):continue
        if f.get('bucket') and bucket(r,f.get('group_by','families'))!=f['bucket']:continue
        out.append(r)
    return out

def competitive_keys(rows):
    measured=[r for r in rows if desc(r) in SW-{'missed_bunt','foul_bunt','bunt_foul_tip'} and valid(r.get('bat_speed'),0,130,True)]
    speeds=sorted((r['bat_speed'] for r in measured),reverse=True)
    if not speeds:return set()
    threshold=speeds[math.ceil(.9*len(speeds))-1]
    return {key(r) for r in measured if r['bat_speed']>=threshold or (r['bat_speed']>=60 and (r.get('is_bbe') or desc(r) in INPLAY) and valid(r.get('launch_speed'),90,131) and r['launch_speed']<131)}

def discipline(rows,include_untyped=False):
    pitches=[r for r in rows if desc(r) in PH and (include_untyped or code(r) not in ('','UN','IN'))]
    s=[r for r in pitches if desc(r) in SW]; w=sum(desc(r) in WH for r in s); c=sum(desc(r) in CO for r in s)
    inside=[r for r in pitches if r.get('zone') in range(1,10)]; outside=[r for r in pitches if r.get('zone') in range(11,15)]
    izs=sum(desc(r) in SW for r in inside); ozs=sum(desc(r) in SW for r in outside)
    return {'swing_pct':(len(s),len(pitches)),'whiff_pct':(w,len(s)),'swstr_pct':(w,len(pitches)),'contact_pct':(c,len(s)),'zone_pct':(len(inside),len(inside)+len(outside)),'chase_pct':(ozs,len(outside)),'z_swing_pct':(izs,len(inside)),'o_contact_pct':(sum(desc(r) in CO for r in outside),ozs),'z_contact_pct':(sum(desc(r) in CO for r in inside),izs)}

def ledger(rows,year):
    events=Counter(r['events'] for r in rows if r.get('events') in PA)
    ab=sum(r.get('events') in PA-NOAB and not r.get('_official_no_ab') for r in rows)
    n=sum(events.values()); h=sum(events[k] for k in H); bb=sum(events[k] for k in BB); k=sum(events[x] for x in K); sf=sum(events[x] for x in SF); hbp=events['hit_by_pitch']; tb=sum(i*events[e] for i,e in enumerate(('single','double','triple','home_run'),1)); ubb=events['walk']; hr=events['home_run']; wden=ab+ubb+hbp+sf
    w=sum(x*v for x,v in zip(WEIGHTS[year],(ubb,hbp,events['single'],events['double'],events['triple'],hr)))
    return {'pa':n,'ab':ab,'h':h,'tb':tb,'so':k,'bb':bb,'hr':hr,'single':events['single'],'double':events['double'],'triple':events['triple'],'ibb':events['intent_walk'],'hbp':hbp,'sf':sf,'sh':sum(events[x] for x in SH),'ci':events['catcher_interf'],'xbh':h-events['single']}, {'avg':(h,ab),'obp':(h+bb+hbp,ab+bb+hbp+sf),'slg':(tb,ab),'babip':(h-hr,ab-k-hr+sf),'k_pct':(k,n),'bb_pct':(bb,n),'woba_fg_weights':(w,wden)}

def expected_ratios(rows,year):
    vals={k:[] for k in ('xba','xslg','xwoba')}
    for r in rows:
        event=r.get('events')
        if event not in PA or r.get('_official_no_ab'):continue
        if event not in NOAB:
            for k,col,limit in [('xba','estimated_ba_using_speedangle',1),('xslg','estimated_slg_using_speedangle',4)]:
                v=r.get(col)
                if event in K:vals[k].append(0.)
                elif valid(v,0,limit):vals[k].append(v)
        if event in SH|{'catcher_interf','intent_walk'}:continue
        v=r.get('estimated_woba_using_speedangle'); actual=r.get('woba_value')
        if event in K:vals['xwoba'].append(0.)
        elif event in ('walk','hit_by_pitch'):
            vals['xwoba'].append(actual if valid(actual,0,3) and actual>0 else v if valid(v,0,3) and v>0 else WEIGHTS[year][int(event=='hit_by_pitch')])
        elif valid(v,0,3):vals['xwoba'].append(v)
    return {k:(sum(v),len(v)) for k,v in vals.items()}

def equal(a,b,tol=1e-6):return a is None and b is None or a is not None and b is not None and abs(a-b)<=tol

def ratio_errors(actual,ref):
    errors=[]
    for name,(n,d) in ref.items():
        m=actual.get(name,{})
        if not equal(m.get('numerator'),n) or m.get('denominator')!=d or not equal(m.get('value'),n/d if d else None):errors.append(name)
    return errors

def contact_metrics(rows,year):
    # Certified source event membership is shared reference data, not a second live source.
    from app.services.contact_quality_reconciliation import contact_view
    b=[v for r in rows if (v:=contact_view(r,year)) is not None]; n=len(b)
    ev=[r['launch_speed'] for r in b if not r['_contact_bunt'] and valid(r.get('launch_speed'),0,130) and r['launch_speed']>0]
    la=[r['launch_angle'] for r in b if not r['_contact_bunt'] and valid(r.get('launch_angle'),-90,90)]
    q=Counter(r.get('bb_type') for r in b); types=('ground_ball','line_drive','fly_ball','popup'); d=sum(q[t] for t in types)
    rates={'hard_hit_pct':(sum(valid(r.get('launch_speed'),95,130) for r in b),n),'barrel_pct':(sum(r.get('launch_speed_angle')==6 for r in b),n),'sweet_spot_pct':(sum(r['_contact_sweet'] is True or (r['_contact_sweet'] is None and valid(r.get('launch_angle'),8,32)) for r in b),n)}
    means={'avg_ev':(statistics.mean(ev) if ev else None,len(ev),n),'avg_la':(statistics.mean(la) if la else None,len(la),n),'ev90':(statistics.quantiles(ev,n=10,method='inclusive')[8] if len(ev)>1 else ev[0] if ev else None,len(ev),n)}
    return b,rates,means,{t+'_pct':(q[t],d) for t in types}

def stats_errors(s,rows,year):
    counts,trad=ledger(rows,year); b,rates,means,types=contact_metrics(rows,year)
    counts.update(pitches=len(rows),bbe=len(b),tracked_eligible_pitches=discipline(rows)['swing_pct'][1]); errors=[]
    for k,v in counts.items():
        if s['counts'].get(k)!=v:errors.append('counts.'+k)
    for section,ref in [('traditional',trad),('discipline',discipline(rows)),('contact_quality',rates),('batted_ball',types),('expected',expected_ratios(rows,year))]:errors.extend(section+'.'+k for k in ratio_errors(s[section],ref))
    for k,(v,n,d) in means.items():
        m=s['contact_quality'][k]
        if not equal(m['value'],v,.000501) or m['numerator']!=n or m['denominator']!=d:errors.append('contact_quality.'+k)
    return errors

def mechanics_errors(m,rows,flags):
    chosen=[r for r in rows if key(r) in flags]; errors=[]
    if m['pitches']!=len(rows) or m['competitive_swings']!=len(chosen):errors.append('sample')
    for name,col in {**ADV,'bat_speed':'bat_speed','swing_len':'swing_length'}.items():
        lo,hi=(0,130) if name=='bat_speed' else (0,15) if name=='swing_len' else (-200,200) if name.startswith('contact') else (-181,181)
        vals=[r[col] for r in chosen if valid(r.get(col),lo,hi,True)]; a=m['metrics'][name]
        if a['included']!=len(vals) or not equal(a['value'],statistics.mean(vals) if vals else None,.000051):errors.append(name)
    return errors

def edge_report(rows):
    out=Counter(); examples=[]
    for r in rows:
        d=desc(r); unknown=code(r) in ('','UN','IN'); physical=d in PH
        if 'pitch_family' in r and r['pitch_family']!=family(r):out['stored_family_mismatch']+=1
        if physical:out['physical_description_rows']+=1
        if physical and not unknown:out['installed_eligible_rows']+=1
        if unknown and physical:
            out['untyped_physical']+=1;out['untyped_description:'+d]+=1
            out['untyped_with_velocity']+=valid(r.get('release_speed'),0,130,True)
            out['untyped_with_location']+=valid(r.get('plate_x'),-10,10) and valid(r.get('plate_z'),-5,10)
            out['untyped_with_zone']+=r.get('zone') in set(range(1,10))|set(range(11,15))
            out['untyped_bbe']+=bool(r.get('is_bbe')) or d in INPLAY
        if any(bool(r.get(f))!=e for f,e in [('is_swing',d in SW),('is_whiff',d in WH),('is_contact',d in CO)]):
            out['stored_flag_mismatch']+=1;out['flag_description:'+d]+=1
            if len(examples)<20:examples.append({'key':key(r),'description':d,'stored':{f:r.get(f) for f in ('is_swing','is_whiff','is_contact')}})
    return out,examples

SQL='SELECT p.*,g.game_date,g.home_team,g.away_team FROM pitches p JOIN games g ON p.game_pk=g.game_pk WHERE g.season=? AND p.batter_id=? ORDER BY p.game_pk,p.at_bat_number,p.pitch_number'
def run(database):
    from app import create_app
    from app.services.traditional_scoring import correct_rows,load_ledger
    from tools.audit_phase8_local import visual_tracking_errors
    dbpath=database.resolve(strict=True); uri=dbpath.as_uri()+'?mode=ro'
    app=create_app({'TESTING':True,'SQLALCHEMY_DATABASE_URI':'sqlite:///'+uri+'&uri=true'})
    failures=[]; counts=Counter(); seasons={}; timings=defaultdict(list)
    def check(ok,category,scope,detail=None):
        counts[category]+=1
        if not ok:failures.append({'check':category,'scope':scope,'detail':detail})
    def get(c,pid,y,end,f):
        start=time.perf_counter(); response=c.get(f'/api/v1/hitters/{pid}/{end}',query_string={'season':y,**f});timings[end].append((time.perf_counter()-start)*1000)
        if response.status_code!=200:raise RuntimeError(f'{y}/{pid}/{end}/{f}: HTTP {response.status_code}')
        return json.loads(response.data,parse_constant=lambda x: (_ for _ in ()).throw(ValueError(x)))
    with sqlite3.connect(uri,uri=True) as con, app.test_client() as c:
        con.row_factory=sqlite3.Row;con.execute('PRAGMA query_only=ON')
        if con.execute("SELECT count(*) FROM games WHERE game_type IS NULL OR game_type!='R'").fetchone()[0]:raise ValueError('Nonregular games')
        for y,target in EXPECTED.items():
            print(f'Auditing {y} edge cases and filtered endpoints',flush=True)
            pids=[int(r[0]) for r in con.execute('SELECT mlb_id FROM hitter_seasons WHERE season=? ORDER BY mlb_id',(y,))]
            sizes={int(p):n for p,n in con.execute('SELECT p.batter_id,count(*) FROM pitches p JOIN games g ON g.game_pk=p.game_pk WHERE g.season=? GROUP BY p.batter_id',(y,))}
            actual=(con.execute('SELECT count(*) FROM games WHERE season=?',(y,)).fetchone()[0],len(pids),sum(sizes.values()));check(actual==target and set(pids)==set(sizes),'coverage',str(y),actual)
            ranked=sorted(pids,key=lambda p:(sizes[p],p)); edge=Counter(); examples=[]; edge_players=[]; switches=[]; traded=[]
            for pid in pids:
                rows=[dict(r) for r in con.execute(SQL,(y,pid))]; e,ex=edge_report(rows);edge.update(e);examples.extend(ex[:max(0,20-len(examples))]);
                if e['untyped_physical']:edge_players.append((e['untyped_physical'],pid))
                if {r.get('batter_side') for r in rows}>={'L','R'}:switches.append(pid)
                if len({attributes(r)['team'] for r in rows}-{''})>1:traded.append(pid)
            scoring={p for r in load_ledger()['strikeout_transfers']+load_ledger()['row_corrections'] if r['season']==y for p in (r['batter_id'],r.get('credited_batter_id',r['batter_id']))}
            sample=set(ranked[:3]+ranked[-4:]+[ranked[len(ranked)//2]]+[p for _,p in sorted(edge_players,reverse=True)[:3]]+sorted(switches,key=lambda p:sizes[p],reverse=True)[:2]+sorted(traded,key=lambda p:sizes[p],reverse=True)[:2]+list(scoring))
            sample|={e['key'][3] for e in examples}; sample&=set(pids)
            total_cases=0; empty=0
            for pid in sorted(sample):
                raw=[dict(r) for r in con.execute(SQL,(y,pid))];rows=correct_rows(raw,y);flags=competitive_keys(raw)
                base=get(c,pid,y,'analysis',{});base_scores=base['phase7_scores']
                cases=[{'pitcher_hand':h} for h in ('L','R')]+[{'batter_side':h} for h in ('L','R')]+[{'count':f'{b}-{s}'} for b in range(4) for s in range(3)]+[{'home_away':h} for h in ('home','away')]+[{'date_from':f'{y}-01-01','date_to':f'{y}-01-01'}]
                a=attributes(raw[len(raw)//2]);day=str(raw[len(raw)//2]['game_date']);cases += [{'team':a['team']},{'opponent':a['opponent']},{'date_from':day,'date_to':day},{'pitcher_hand':a['pitcher_hand'],'count':a['count'],'home_away':a['home_away'],'date_from':day,'date_to':day}]
                for mode in ('families','types','velocity'):
                    keys={bucket(r,mode) for r in raw};cases.extend({'group_by':mode,'bucket':k} for k in sorted(keys));
                    if a['pitcher_hand'] and a['count']:
                        sub={'pitcher_hand':a['pitcher_hand'],'count':a['count']}; subset=select_rows(raw,sub);cases.extend({**sub,'group_by':mode,'bucket':k} for k in sorted({bucket(r,mode) for r in subset})[:2])
                seen=set()
                for f in cases:
                    f={k:v for k,v in f.items() if v};sig=tuple(sorted(f.items()))
                    if not f or sig in seen:continue
                    seen.add(sig);sel=select_rows(rows,f);scope=f'{y}/{pid}/{f}';total_cases+=1;empty+=not sel
                    try:
                        ana=get(c,pid,y,'analysis',f);vis=get(c,pid,y,'visuals',f);mech=get(c,pid,y,'swing-mechanics',f)
                    except (RuntimeError,ValueError) as exc:
                        check(False,'filtered endpoint response',scope,str(exc));continue
                    s=ana['stats'];errs=stats_errors(s,sel,y);check(not errs,'independent filtered stats',scope,errs)
                    errs=mechanics_errors(mech['bat_tracking']['overall'],sel,flags);check(not errs,'independent filtered advanced mechanics',scope,errs)
                    errs=visual_tracking_errors(s,vis,mech,y);check(not errs,'existing cross-section contract',scope,errs)
                    check(ana['selected_pitches']==vis['sample']['pitch_rows']==len(sel),'selected rows',scope)
                    check(ana['phase7_scores']==base_scores and not ana['is_full_season'],'frozen score scope',scope)
                    check(all(s['expected'][k]['source']=='calculated_statcast' for k in ('xba','xslg','xwoba')) and all(x['status']=='not_applicable_filtered_scope' for x in (ana['published_fangraphs'],s['published_bat_tracking'],mech['published_bat_tracking'],mech['published_advanced_swing'])),'published scope',scope)
                    nonbucket={k:v for k,v in f.items() if k!='bucket'};parent=select_rows(rows,nonbucket);groups={}
                    for r in parent:groups.setdefault(bucket(r,f.get('group_by','families')),[]).append(r)
                    actualgroups={g['key']:g for g in ana['groups']};check(set(groups)==set(actualgroups) and ana['base_pitches']==len(parent) and len(actualgroups)==len(ana['groups']),'group identities',scope)
                    for k,rr in groups.items():
                        g=actualgroups.get(k,{});cc,tt=ledger(rr,y);bb,cr,cm,_=contact_metrics(rr,y);dd=discipline(rr)
                        check(g.get('pitches')==len(rr) and g.get('pa_ended')==cc['pa'] and g.get('bbe')==len(bb) and g.get('tracked_pitches')==dd['swing_pct'][1] and equal(g.get('share_pct'),100*len(rr)/len(parent),.000501),'group ledger',scope,k)
                        check(not ratio_errors(g.get('traditional',{}),{i:tt[i] for i in ('avg','obp','slg','k_pct','bb_pct')}) and not ratio_errors(g.get('discipline',{}),{i:dd[i] for i in ('swing_pct','chase_pct','whiff_pct','contact_pct')}) and not ratio_errors(g.get('contact_quality',{}),{i:cr[i] for i in ('hard_hit_pct','barrel_pct')}),'group ratios',scope,k)
                        check(not ratio_errors(g.get('expected',{}),expected_ratios(rr,y)),'group expected ratios',scope,k)
                    check(sum(x['pitches'] for x in vis['by_count'])==len(sel) and sum(x['tracked'] for x in vis['by_count'])==s['denominators']['pitch_rate'],'count chart conservation',scope)
                    for cell in vis['by_count']:
                        rr=[r for r in sel if attributes(r)['count']==cell['count']];dd=discipline(rr)
                        check((cell['pitches'],cell['tracked'],cell['swings'],cell['whiffs'],cell['out_zone'],cell['chases'])==(len(rr),dd['swing_pct'][1],dd['swing_pct'][0],dd['whiff_pct'][0],dd['chase_pct'][1],dd['chase_pct'][0]),'count chart bin',scope,cell['count'])
                    bb=contact_metrics(sel,y)[0]; chart_counts={'spray':sum(valid(r.get('hc_x'),0,250) and valid(r.get('hc_y'),0,250) for r in bb),'ev_la':sum(valid(r.get('launch_speed'),1,130) and valid(r.get('launch_angle'),-90,90) for r in bb)}
                    for chart,field in [('spray','spray_valid'),('ev_la','ev_la_valid')]:
                        ch=vis[chart];check(ch['measured']==chart_counts[chart]==vis['sample'][field] and ch['plotted']==len(ch['points'])==min(2000,ch['measured']),'chart sample '+chart,scope)
                    if set(f)=={'pitcher_hand'}:
                        ph=get(c,pid,y,'stats',f);check(all(ph[k]==s[k] for k in ('counts','traditional','discipline','contact_quality','expected','bat_tracking','denominators')),'stats/analysis pitcher split parity',scope)
            seasons[str(y)]={'coverage':actual,'all_profiles_edge_scan':len(pids),'edge_counts':dict(edge),'stored_flag_examples':examples,'sample_ids':sorted(sample),'filter_cases':total_cases,'empty_cases':empty}
    return {'status':'FILTERED_CONSISTENCY_PASS' if not failures else 'FILTERED_CONSISTENCY_FAIL','seasons':seasons,'checks':sum(counts.values()),'checks_by_category':dict(counts),'failure_count':len(failures),'failure_counts_by_check':dict(Counter(f['check'] for f in failures)),'failures':failures,'performance':{k:{'requests':len(v),'median_ms':round(statistics.median(v),2),'p95_ms':round(sorted(v)[math.ceil(.95*len(v))-1],2)} for k,v in timings.items()},'limitations':['Sampled filter matrix, not exhaustive; full league edge scan.','Source contact flags and scoring ledger are shared certified inputs; no new external validation.','Untyped physical description is diagnostic, not independently certified pitch identity; no eligibility changes.','No browser or public deployment; no model changes.']}
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--database',type=Path,default=Path('instance/hitter_dashboard.sqlite3'));p.add_argument('--output',type=Path,default=Path('filtered_consistency_audit.json'));a=p.parse_args();r=run(a.database);a.output.write_text(json.dumps(r,indent=2,allow_nan=False)+'\n',encoding='utf-8');print(json.dumps({k:v for k,v in r.items() if k!='failures'}|{'first_failures':r['failures'][:20]},indent=2));raise SystemExit(bool(r['failure_count']))
if __name__=='__main__':main()
