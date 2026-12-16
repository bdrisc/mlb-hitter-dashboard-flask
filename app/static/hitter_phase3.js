'use strict';
(() => {
  const $ = id => document.getElementById(id);
  const fmt = n => Number(n || 0).toLocaleString('en-US');
  let selectedId = null, roster = [], lastAnalysis = null, requestId = 0, controller = null;
  let searchTimer = null;
  const countGroups = {
    '1-0,2-0,2-1,3-0,3-1':'Hitter Ahead',
    '0-1,0-2,1-2':'Hitter Behind',
    '0-0,1-1,2-2':'Even Count',
    '0-2,1-2,2-2,3-2':'Two Strikes',
  };
  const spec = {
    overall: [
      ['avg','AVG','ratio'],['obp','OBP','ratio'],['slg','SLG','ratio'],
      ['ops','OPS','ratio'],['iso','ISO','ratio'],['babip','BABIP','ratio'],
      ['woba_fg_weights','wOBA','ratio'],['bb_pct','BB%','pct'],['k_pct','K%','pct']],
    discipline: [
      ['swing_pct','Swing%','pct'],['chase_pct','Chase%','pct'],['z_swing_pct','Z-Swing%','pct'],
      ['whiff_pct','Whiff%','pct'],['swstr_pct','SwStr%','pct'],
      ['z_contact_pct','Z-Contact%','pct'],['o_contact_pct','O-Contact%','pct']],
    contact_quality: [
      ['avg_ev','Avg EV','one'],['ev90','90th EV','one'],['avg_la','Avg LA','one'],
      ['hard_hit_pct','Hard Hit%','pct'],['barrel_pct','Barrel%','pct'],['sweet_spot_pct','Sweet Spot%','pct']],
    expected: [['xba','xBA','ratio'],['xslg','xSLG','ratio'],['xwoba','xwOBA','ratio']],
    batted_ball: [['ground_ball_pct','GB%','pct'],['line_drive_pct','LD%','pct'],['fly_ball_pct','FB%','pct'],['popup_pct','PU%','pct']],
    bat_tracking: [['avg_bat_speed','Avg Bat Speed','one'],['fast_swing_pct','Fast Swing%','pct'],['avg_swing_length','Swing Length','two']],
  };
  const option = (val, text) => {const el=document.createElement('option'); el.value=String(val);el.textContent=String(text);return el;};
  async function api(path, signal=null) {
    const res=await fetch('/api/v1/'+path,{headers:{Accept:'application/json'},signal});
    const obj=await res.json();
    if(!res.ok)throw new Error(obj.message || obj.error || 'HTTP '+res.status);
    return obj;
  }
  function error(message){$('error').textContent=message||'';$('error').hidden=!message;}
  function format(v,kind='int') {
    if(v==null || !Number.isFinite(Number(v)))return '—';
    const x=Number(v);
    if(kind==='pct')return (100*x).toFixed(1)+'%';
    if(kind==='ratio')return x.toFixed(3).replace(/^0\./,'.');
    if(kind==='one')return x.toFixed(1);
    if(kind==='two')return x.toFixed(2);
    return fmt(Math.round(x));
  }
  function metricTitle(value) {
    if(!value || value.denominator==null)return value?.note || 'No denominator available';
    const n=value.numerator;
    const numerator=(n==null)?'Numerator unavailable':(Number.isInteger(n)?fmt(n):Number(n).toFixed(3));
    return `${numerator} / ${fmt(value.denominator)}${value.note?' · '+value.note:''}`;
  }
  function makeCard(title,value,foot) {
    const el=document.createElement('div');el.className='stat';
    const a=document.createElement('small');a.textContent=title;
    const b=document.createElement('strong');b.textContent=String(value);
    el.append(a,b);
    if(foot)el.title=foot;
    return el;
  }
  function applyPercentile(el,rank,showLabel){
    if(!rank || !Number.isFinite(rank.percentile))return;
    const p=Math.round(rank.percentile);
    const color=p<20?'#c5d9f4':p<40?'#e4edf9':p<60?'#f5f6f7':p<80?'#fbe9e8':p<95?'#f6d1d0':'#efb0ae';
    el.style.backgroundColor=color;
    const suffix=p%100>=11&&p%100<=13?'th':({1:'st',2:'nd',3:'rd'}[p%10]||'th');
    const label=p+suffix+' percentile';
    const context=label+' · '+rank.peer_count+' qualified MLB hitters · '+rank.pa+' PA (min '+rank.minimum_pa+') · '+rank.scope;
    el.title=[el.title,context].filter(Boolean).join(' · ');
    if(showLabel){
      const caption=document.createElement('span');caption.className='metric-percentile';caption.textContent=label;
      el.append(caption);
      el.setAttribute('aria-label',[el.getAttribute('aria-label'),context].filter(Boolean).join('. '));
    }
  }
  function metricCard(label,measure,kind,rank){
    let footer='';
    if(measure?.denominator!=null){
      if(measure.numerator!=null){
        const n=Number(measure.numerator);
        footer=`${Number.isInteger(n)?fmt(n):n.toFixed(2)} / ${fmt(measure.denominator)}`;
      }else footer=`${fmt(measure.denominator)} possible · see tooltip`;
    }else footer=measure?.note||'Not available';
    const el=makeCard(label,format(measure?.value,kind),footer);
    el.title=metricTitle(measure);
    el.tabIndex=0;
    el.setAttribute('aria-label',`${label}: ${format(measure?.value,kind)}. ${el.title}`);
    if(measure?.status && measure.status!=='incomplete_source')el.dataset.quality=measure.status;
    applyPercentile(el,rank,true);
    return el;
  }
  function fillCards(id,values,fields,ranks={}){
    const container=$(id); container.replaceChildren();
    for(const [k,label,kind] of fields){const card=metricCard(label,values?.[k],kind,ranks[k]);card.dataset.findingMetric=k;container.append(card);}
  }
  function drawCoverage(coverage){
    $('data-badge').textContent=fmt(coverage.pitch_count)+' Pitch Events';
    $('last-ingested').textContent=coverage.last_ingested_at?`Last Import: ${new Date(coverage.last_ingested_at).toLocaleDateString()}`:'Source coverage under review';
  }
  async function refreshHitters(){
    const q=$('search').value.trim(),year=$('season').value;
    const search=new URLSearchParams({season:year,limit:'3000'});
    if(q)search.set('q',q);
    const data=await api('hitters?'+search.toString());
    roster=data.hitters || [];
    const sel=$('hitter');sel.replaceChildren(option('','Select a Hitter…'));
    for(const hitter of roster)sel.append(option(hitter.mlbam_id,`${hitter.name} · MLB ${hitter.mlbam_id}`));
    if(selectedId && roster.some(x=>Number(x.mlbam_id)===selectedId))sel.value=String(selectedId);
    else {if(selectedId){++requestId;if(controller)controller.abort();window.HitterVideo?.clear();$('profile').hidden=true;$('empty').hidden=false;$('loading').hidden=true;$('apply-filters').disabled=false;}selectedId=null;sel.value='';}
    $('filter-status').textContent=`${fmt(roster.length)} hitters · ${year}`;
  }
  function filterParams(){
    const params=new URLSearchParams({season:$('season').value,group_by:$('group-by').value});
    for(const [param,id] of [['pitcher_hand','pitcher-hand'],['batter_side','batter-side'],['count','count'],['zones','zones'],
      ['date_from','date-from'],['date_to','date-to'],['bucket','bucket'],
      ['team','team'],['opponent','opponent'],['home_away','home-away']]){
      const value=$(id).value;if(value)params.set(param,value);
    }
    return params;
  }
  function selectedFilters(params=filterParams()){
    const v=key=>params.get(key)||'';
    const labels=[];
    if(v('pitcher_hand'))labels.push(`vs ${v('pitcher_hand')}HP`);
    if(v('batter_side'))labels.push(`bats ${v('batter_side')}`);
    if(v('count'))labels.push(countGroups[v('count')] || `${v('count')} before pitch`);
    if(v('zones'))labels.push(`zones ${v('zones')}`);
    if(v('team'))labels.push(`team ${v('team')}`);
    if(v('opponent'))labels.push(`opponent ${v('opponent')}`);
    if(v('home_away'))labels.push(v('home_away'));
    if(v('date_from'))labels.push(`from ${v('date_from')}`);
    if(v('date_to'))labels.push(`to ${v('date_to')}`);
    if(v('bucket'))labels.push('focus: '+v('bucket'));
    return labels.length?labels.join(' · '):'';
  }
  function appendModelScores(scores){
    const container=$('discipline-stats');
    const descriptions={
      decision_plus:'Decision+ · Standardized Decision Runs per 100 supported pitches relative to league swing behavior; annual mean 100 and SD 10, equal weight per qualified hitter. Retrospective; includes the April–May fit window and final pitch location. Original frozen model replay not certified; published export aggregation verified. Not a forecast.',
      respected_plus:'Respected+ · Shrunk contextual zone avoidance, annual mean 100 and SD 10 among qualified hitters. Game-held-out retrospective estimates; no established predictive advantage over raw Zone%. Not a measure of pitcher intent.'
    };
    for(const [key,label] of [['decision_plus','Decision+'],['respected_plus','Respected+']]){
      const row=scores?.[key], available=row?.status==='retrospective_export' && Number.isFinite(row.score);
      const value=available?format(key==='decision_plus'?row.display_index:row.score,'int'):'—';
      const card=makeCard(label,value,'Full Season');
      let note=descriptions[key]+' Full-season score; filters do not change this value.';
      if(available){
        if(key==='decision_plus')note+=` Original Decision Runs / 100 supported pitches: ${row.score>=0?'+':''}${row.score.toFixed(3)}. ${fmt(row.supported_pitches)} / ${fmt(row.eligible_pitches)} supported pitches (${row.coverage_pct.toFixed(1)}%); ${fmt(row.games)} games.`;
        else note+=` ${fmt(row.pitches)} located pitches; ${fmt(row.pa)} PA; reliability ${row.reliability.toFixed(2)}.`;
        if(row.interval)note+=` Conditional 95% interval${key==='decision_plus'?' (original runs / 100 scale)':''}: ${row.interval[0].toFixed(key==='decision_plus'?3:2)} to ${row.interval[1].toFixed(key==='decision_plus'?3:2)}.`;
        if(key==='decision_plus' && !Number.isFinite(row.display_index))note+=' Standardized index unavailable: insufficient reference variation.';
      }else note+=' '+({season_unavailable:'No original score for this season.',not_qualified:'Minimum original sample requirements not met.',hitter_unavailable:'No source score for this hitter.',snapshot_unavailable:'Score export not locally certified/installed.'}[row?.status]||'Score unavailable.');
      card.title=note;card.tabIndex=0;card.setAttribute('aria-label',label+': '+value+'. '+note);
      container.append(card);
    }
  }
  function fillOverview(data){
    const s=data.stats,c=s.counts,ranks=data.percentiles||{};
    const overview=$('overall-counts');overview.replaceChildren();
    const rates=$('overall-rates');rates.replaceChildren();
    for(const [name,n] of [['PA',c.pa],['AB',c.ab],['H',c.h],['HR',c.hr],
       ['2B',c.double],['3B',c.triple],['BB',c.bb],['SO',c.so]]){
      overview.append(makeCard(name,fmt(n),s.official_batting_credit?.note || (data.is_full_season?'Official batting outcomes':'Actual terminal-batter outcomes in selected pitches')));
    }
    for(const [key,label,kind] of spec.overall){const card=metricCard(label,s.traditional?.[key],kind,['iso','woba_fg_weights','bb_pct','k_pct'].includes(key)?ranks[key]:null);card.dataset.findingMetric=key;rates.append(card);}
    fillCards('discipline-stats',s.discipline,spec.discipline,ranks);
    appendModelScores(data.phase7_scores);
    fillCards('contact-stats',s.contact_quality,spec.contact_quality,ranks);
    fillCards('expected-stats',s.expected,spec.expected,ranks);
    fillCards('batted-stats',s.batted_ball,spec.batted_ball,ranks);
    const published=s.published_bat_tracking;
    fillCards('bat-stats',published?.status==='published_full_season'?published.metrics:s.bat_tracking,spec.bat_tracking,ranks);

  }
  function tableMetric(cell,metric,kind){
    cell.textContent=format(metric?.value,kind);
    if(metric)cell.title=metricTitle(metric);
  }
  function syncModes(){
    for(const tab of document.querySelectorAll('.mode-tab')){
      const active=tab.dataset.mode===$('group-by').value;
      tab.classList.toggle('active',active);
      tab.setAttribute('aria-pressed',String(active));
    }
  }
  function fillGroups(data){
    syncModes();
    const names={families:'Pitch Family Performance',types:'Pitch Type Performance',velocity:'Velocity Band Performance'};
    $('pitch-performance-section').querySelector('h2').textContent=names[data.group_by];
    const select=$('bucket'),prior=data.selected_bucket||'';
    select.replaceChildren(option('','All Pitch Groups'));
    for(const group of data.groups)select.append(option(group.key,group.label));
    if(prior && !Array.from(select.options).some(o=>o.value===prior))select.append(option(prior,prior+' (no matching pitches)'));
    select.value=prior;
    const body=$('pitch-performance-rows'),bars=$('pitch-mix');body.replaceChildren();bars.replaceChildren();
    for(const group of data.groups){
      const tr=document.createElement('tr');tr.tabIndex=0;tr.dataset.bucket=group.key;
      tr.setAttribute('aria-label',`Focus on ${group.label}`);
      if(data.selected_bucket===group.key)tr.classList.add('selected');
      const addText=(text,title)=>{const td=document.createElement('td');td.textContent=text;if(title)td.title=title;tr.append(td);};
      const addMetric=(val,kind,key)=>{const td=document.createElement('td');tableMetric(td,val,kind);if(data.group_by==='families')applyPercentile(td,group.percentiles?.[key],false);tr.append(td);};
      addText(group.label,'Select this row to focus the report');
      addText(fmt(group.pitches),`${fmt(group.tracked_pitches)} tracked pitches`);
      /* private timing v2.7 */
      if(!$('pst-toggle'))addText(format(group.avg_velocity,'one'),`${fmt(group.measured_velocity_pitches)} of ${fmt(group.pitches)} pitches with valid velocity`);
      addText(group.share_pct==null?'—':group.share_pct.toFixed(1)+'%');
      addText(fmt(group.pa_ended),'Terminal plate appearances assigned to the actual batter in this pitch group; official season batting credit can differ on two-strike substitutions');
/* private timing v2.6 */
      if(!$('pst-toggle')){addMetric(group.traditional?.avg,'ratio');addMetric(group.traditional?.slg,'ratio');}
      addMetric(group.expected?.xwoba,'ratio','xwoba');addMetric(group.discipline?.swing_pct,'pct');
      addMetric(group.discipline?.chase_pct,'pct','chase_pct');addMetric(group.discipline?.whiff_pct,'pct','whiff_pct');
      addMetric(group.contact_quality?.hard_hit_pct,'pct','hard_hit_pct');addMetric(group.contact_quality?.barrel_pct,'pct','barrel_pct');
      addMetric(group.contact_quality?.avg_ev,'one','avg_ev');
      if($('pst-toggle'))for(const k of ['depth','delta','fair_delta','foul_delta']){const td=document.createElement('td');td.dataset.pstField=k;td.textContent='—';tr.append(td);}
      const focus=()=>{select.value=(select.value===group.key?'':group.key);loadProfile();};
      tr.addEventListener('click',focus);
      tr.addEventListener('keydown',e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();focus();}});
      body.append(tr);
      const bar=document.createElement('div');bar.className='pitch-mix-row';
      const label=document.createElement('span');label.className='mix-name';label.textContent=group.label;label.title=group.label;
      const track=document.createElement('div');track.className='mix-track';
      const fill=document.createElement('div');fill.className='mix-fill';fill.style.width=Math.max(0,Math.min(100,group.share_pct||0))+'%';track.append(fill);
      const share=document.createElement('span');share.className='mix-share';share.textContent=(group.share_pct||0).toFixed(1)+'%';
      bar.append(label,track,share);bars.append(bar);
    }
    if(!data.groups.length){body.replaceChildren();bars.textContent='No pitches matched these filters.';}
    $('group-caption').textContent=data.selected_bucket
      ?'Focus group active. Click its table row again, or choose “All Pitch Groups”, to return to the full comparison.'
      :'Click any table row to focus the hitter report on that pitch group.';
  }
  function fillPlatoon(data){
    const body=$('platoon-rows');body.replaceChildren();
    for(const hand of ['R','L']){
      const p=data.platoon_splits?.[hand];if(!p)continue;
      const row=document.createElement('tr');
      const select=$('pitcher-hand');
      row.tabIndex=0;row.dataset.pitcherHand=hand;
      const active=select.value===hand;
      row.classList.toggle('selected',active);
      row.setAttribute('aria-label',active?`Clear ${hand}HP filter`:`Filter report vs ${hand}HP`);
      row.title=active?'Click again to clear pitcher handedness':'Click to filter the report';
      const focus=()=>{
        select.value=select.value===hand?'':hand;
        // Use the existing handedness handler, which also clears stale pitch buckets.
        select.dispatchEvent(new Event('change',{bubbles:true}));
      };
      row.addEventListener('click',focus);
      row.addEventListener('keydown',e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();focus();}});
      for(const value of [hand+'HP',fmt(p.counts.pa)]){const td=document.createElement('td');td.textContent=value;row.append(td);}
      const measures=[[p.traditional?.avg,'ratio'],[p.traditional?.slg,'ratio'],[p.expected?.xwoba,'ratio'],
        [p.discipline?.swing_pct,'pct'],[p.discipline?.chase_pct,'pct'],[p.discipline?.whiff_pct,'pct'],
        [p.contact_quality?.hard_hit_pct,'pct'],[p.contact_quality?.barrel_pct,'pct'],[p.contact_quality?.avg_ev,'one']];
      for(const [measure,kind] of measures){const td=document.createElement('td');tableMetric(td,measure,kind);row.append(td);}
      body.append(row);
    }
  }
  function fillTeamOptions(data){
    for(const [id,values,allLabel] of [['team',data.available_teams||[],'All Teams'],
       ['opponent',data.available_opponents||[],'All Opponents']]){
      const el=$(id),prior=el.value;el.replaceChildren(option('',allLabel));
      for(const item of values)el.append(option(item,item));
      if(values.includes(prior))el.value=prior;
    }
  }
  function fillHero(data,appliedParams){
    const hitter=data.player||{};
    $('player-name').textContent=hitter.name || 'Unknown Hitter';
    $('player-id').textContent=`MLB ID ${hitter.mlbam_id}`;
    $('player-season').textContent=data.season;
    $('player-details').textContent=`Bats ${hitter.bats||'—'} · Throws ${hitter.throws||'—'}`;
    $('sample-flag').textContent=data.is_full_season?'Full Season':'Filtered Sample';
    $('sample-summary').textContent=selectedFilters(appliedParams);
    $('sample-summary').hidden=!$('sample-summary').textContent;
  }
  async function loadProfile(){
    if(!selectedId){error('Choose a hitter before loading a report.');return;}
    window.ReportFindings?.clear();
    const thisRequest=++requestId;
    const appliedId=selectedId, appliedParams=filterParams();
    if($('pst-toggle'))window.dispatchEvent(new CustomEvent('hitter:timing-loading'));
    window.HitterVideo?.clear();
    if(controller)controller.abort();controller=new AbortController();
    error('');$('loading').hidden=false;$('apply-filters').disabled=true;
    try{
      const data=await api(`hitters/${appliedId}/analysis?`+appliedParams.toString(),controller.signal);
      if(thisRequest!==requestId || appliedId!==selectedId)return;
      lastAnalysis=data;fillTeamOptions(data);fillHero(data,appliedParams);fillOverview(data);fillGroups(data);fillPlatoon(data);
      window.ReportFindings?.render(data);
      const contactLink=$('contact-space-link');
      if(contactLink)contactLink.href='/contact-explorer/?'+new URLSearchParams({mlbam_id:String(selectedId),year:$('season').value}).toString();
      if(window.HitterPhase4)window.HitterPhase4.loading();

      $('empty').hidden=true;$('profile').hidden=false;
      window.HitterVideo?.setScope(appliedId,appliedParams);
      window.dispatchEvent(new CustomEvent('hitter:profile-ready',{detail:{mlbamId:selectedId,season:Number(data.season),reportData:data,timingParams:appliedParams.toString(),timingBase:data.base_pitches,timingSelected:data.selected_pitches,timingGroups:data.groups.map(g=>[g.key,g.pitches])}}));
      try {
        const visuals=await api(`hitters/${appliedId}/visuals?`+appliedParams.toString(),controller.signal);
        if(thisRequest===requestId && window.HitterPhase4)window.HitterPhase4.render(visuals);
      } catch(chartError) {
        if(chartError.name!=='AbortError'&&thisRequest===requestId&&window.HitterPhase4)window.HitterPhase4.error(chartError.message);
      }

    }catch(err){if(err.name!=='AbortError' && thisRequest===requestId){error(err.message);}}
    finally{if(thisRequest===requestId){$('loading').hidden=true;$('apply-filters').disabled=false;}}
  }
  // Chart selections use existing dropdown and one hidden zone field as source of truth.
  function setCounts(values){
    const select=$('count');select.querySelectorAll('[data-multi-count]').forEach(o=>o.remove());
    const key=values.join(',');
    if(values.length>1 && !countGroups[key]){const o=option(key,values.join(', '));o.dataset.multiCount='true';select.append(o);}
    select.value=key;
  }
  function chartSelection(kind,key){
    const id=kind==='zones'?'zones':'count';const field=$(id);
    const values=new Set(field.value.split(',').filter(Boolean));
    if(key===null)values.clear();else if(values.has(String(key)))values.delete(String(key));else values.add(String(key));
    const next=Array.from(values).sort((a,b)=>kind==='zones'?Number(a)-Number(b):a.localeCompare(b));
    if(kind==='zones')field.value=next.join(',');else setCounts(next);
    if(window.HitterPhase4)window.HitterPhase4.refreshSelection();
    if(selectedId)loadProfile();
  }
  window.HitterChartFilters={toggle:chartSelection};
  async function init(){
    try{
      const [years,coverage]=await Promise.all([api('seasons'),api('coverage')]);
      const year=$('season');year.replaceChildren();
      for(const s of (years.seasons||[]))year.append(option(s,s));
      if(years.seasons?.includes(2026))year.value='2026';
      // MLB Hub deep links use exact MLBAM identity and an available season.
      const deepLink=new URLSearchParams(window.location.search);
      const requestedSeason=deepLink.get('season');
      const requestedId=deepLink.get('hitter_id');
      const seasonAvailable=!requestedSeason || (years.seasons||[]).map(String).includes(requestedSeason);
      if(requestedSeason && seasonAvailable)year.value=requestedSeason;
      if(seasonAvailable && requestedId && /^[1-9][0-9]{0,9}$/.test(requestedId))selectedId=Number(requestedId);
      const countOptions=document.createElement('optgroup');countOptions.label='Count Groups';
      for(const [key,label] of Object.entries(countGroups))countOptions.append(option(key,label));
      $('count').append(countOptions);
      for(let balls=0;balls<=3;balls++)for(let strikes=0;strikes<=2;strikes++)$('count').append(option(`${balls}-${strikes}`,`${balls}-${strikes}`));
      drawCoverage(coverage);await refreshHitters();
      const changeDates=()=>{
        const season=$('season').value;
        for(const id of ['date-from','date-to']){ $(id).min=`${season}-01-01`; $(id).max=`${season}-12-31`; }
      };changeDates();
      $('season').addEventListener('change',async()=>{
        ++requestId;if(controller)controller.abort();window.HitterVideo?.clear();$('profile').hidden=true;$('empty').hidden=false;
        $('date-from').value='';$('date-to').value='';$('bucket').value='';$('zones').value='';setCounts([]);
        $('team').replaceChildren(option('','All Teams'));$('opponent').replaceChildren(option('','All Opponents'));changeDates();
        try{await refreshHitters();}catch(err){error(err.message);}
      });
      $('search').addEventListener('input',()=>{
        clearTimeout(searchTimer);searchTimer=setTimeout(()=>refreshHitters().catch(err=>error(err.message)),250);
      });
      $('hitter').addEventListener('change',()=>{
        ++requestId;if(controller)controller.abort();window.HitterVideo?.clear();
        $('loading').hidden=true;$('apply-filters').disabled=false;
        selectedId=Number($('hitter').value)||null;
        $('team').replaceChildren(option('','All Teams'));$('opponent').replaceChildren(option('','All Opponents'));
        $('bucket').value='';$('zones').value='';setCounts([]);$('profile').hidden=true;
      });
      $('filters').addEventListener('submit',e=>{e.preventDefault();loadProfile();});
      $('group-by').addEventListener('change',()=>{
        $('bucket').replaceChildren(option('','All Pitch Groups'));syncModes();
        if(selectedId)loadProfile();
      });
      for(const button of document.querySelectorAll('.mode-tab'))button.addEventListener('click',()=>{
        if($('group-by').value!==button.dataset.mode){$('group-by').value=button.dataset.mode;$('group-by').dispatchEvent(new Event('change'));}
      });
      $('bucket').addEventListener('change',()=>{if(selectedId)loadProfile();});
      for(const id of ['pitcher-hand','batter-side','count','date-from','date-to','team','opponent','home-away'])$(id).addEventListener('change',()=>{
        $('bucket').value='';if(id==='count')setCounts($('count').value.split(',').filter(Boolean));if(selectedId)loadProfile();
      });
      $('reset-filters').addEventListener('click',()=>{
        for(const id of ['pitcher-hand','batter-side','count','date-from','date-to','bucket','team','opponent','home-away','zones'])$(id).value='';
        setCounts([]);
        $('group-by').value='families';syncModes();
        if(selectedId)loadProfile();
      });
      syncModes();
      if(selectedId)await loadProfile();
      else if(!seasonAvailable)error('Requested season is unavailable. Choose an available season.');
      else if(requestedId)error('Requested hitter is unavailable for the selected season. Choose a hitter from the directory.');
    }catch(e){error('Dashboard initialization failed: '+e.message);$('filter-status').textContent='API Unavailable';}
  }
  init();
})();
