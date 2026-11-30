'use strict';
(() => {
  const $ = id => document.getElementById(id);
  const fmt = n => Number(n).toLocaleString('en-US');
  const escapeText = x => String(x ?? '');
  let selectedId = null;
  let names = [];
  const store = {season: null};

  async function api(path) {
    const res = await fetch('/api/v1/' + path, {headers:{Accept:'application/json'}});
    const data = await res.json();
    if (!res.ok) throw new Error(data.message || data.error || `HTTP ${res.status}`);
    return data;
  }
  function makeOption(value, label) {
    const opt = document.createElement('option'); opt.value = String(value); opt.textContent = label; return opt;
  }
  function showError(error) { $('error').textContent = error || ''; $('error').hidden = !error; }
  function stat(label,value,foot='') {
    const card = document.createElement('div'); card.className='stat';
    const small=document.createElement('small'); small.textContent=label;
    const strong=document.createElement('strong'); strong.textContent=escapeText(value);
    const em=document.createElement('em'); em.textContent=foot;
    card.append(small,strong,em); return card;
  }
  function renderCoverage(data) {
    const wrap=$('league-coverage'); wrap.replaceChildren();
    const years=Object.entries(data.seasons || {}).sort((a,b)=>b[0]-a[0]);
    if (!years.length) {
      const p=document.createElement('p'); p.className='explanation';
      p.textContent='No full-column Statcast pitches have been imported. The hitter directory may still be searchable from verified registry seed data.';
      wrap.append(p);
    } else {
      const list=document.createElement('div'); list.className='coverage-list';
      for(const [year,d] of years) {
        const el=document.createElement('div'); el.className='coverage-row';
        const head=document.createElement('div'); head.className='coverage-head';
        const name=document.createElement('strong'); name.textContent=year+' MLB Regular Season';
        const state=document.createElement('span'); state.textContent=d.certified_complete?'Certified':'Completeness not certified';
        head.append(name,state);
        const details=document.createElement('div');details.className='coverage-details';
        for(const s of [`${fmt(d.pitches)} pitches`,`${fmt(d.games)} games / ${d.expected_games ?? '—'} expected`,`${fmt(d.hitters_with_pitches)} hitters with pitches`, `EV available ${fmt(d.field_non_null.launch_speed)} pitches`, `Hit-chart X available ${fmt(d.field_non_null.hc_x)} pitches`]) {
          const x=document.createElement('span'); x.textContent=s; details.append(x);
        }
        el.append(head,details);list.append(el);
      }
      wrap.append(list);
    }
    const total=data.pitch_count || 0;
    $('data-badge').textContent=total ? `${fmt(total)} PITCHES · REVIEW FLAGS`:'NO STATCAST LOADED';
    $('data-badge').classList.toggle('incomplete',true);
    $('last-ingested').textContent=data.last_ingested_at?`Last import: ${new Date(data.last_ingested_at).toLocaleDateString()}`:'Directory may be seeded; no Statcast import';
  }
  async function refreshDirectory() {
    const q=$('search').value.trim();
    const season=$('season').value;
    const params=new URLSearchParams({limit:'3000'});
    if(season)params.set('season',season);
    if(q)params.set('q',q);
    const data=await api('hitters?'+params);
    names=data.hitters;
    const select=$('hitter');const prior=selectedId;
    select.replaceChildren(makeOption('',names.length?'Select hitter…':'No matches found'));
    for(const h of names)select.append(makeOption(h.mlbam_id,`${h.name} · MLB ${h.mlbam_id}`));
    if(prior && names.some(h=>h.mlbam_id===prior)) select.value=String(prior);
    else {select.value='';selectedId=null;}
    $('filter-status').textContent=`${fmt(names.length)} hitters in directory${season?' · '+season:''}${q?' · '+q:''}`;
  }
  const spec = {
    traditional: [
      ['avg','AVG','ratio'],['obp','OBP','ratio'],['slg','SLG','ratio'],
      ['ops','OPS','ratio'],['iso','ISO','ratio'],['babip','BABIP','ratio'],
      ['woba_fg_weights','wOBA · FG WEIGHTS','ratio'],['bb_pct','BB%','pct'],['k_pct','K%','pct']],
    discipline: [
      ['swing_pct','SWING%','pct'],['chase_pct','CHASE%','pct'],
      ['z_swing_pct','Z-SWING%','pct'],['whiff_pct','WHIFF%','pct'],
      ['swstr_pct','SWSTR%','pct'],['contact_pct','CONTACT%','pct'],
      ['z_contact_pct','Z-CONTACT%','pct'],['o_contact_pct','O-CONTACT%','pct'],
      ['zone_pct','ZONE%','pct']],
    contact_quality: [
      ['avg_ev','AVG EV','one'],['ev90','90TH EV','one'],['avg_la','AVG LA','one'],
      ['hard_hit_pct','HARD-HIT%','pct'],['barrel_pct','BARREL%','pct'],
      ['sweet_spot_pct','SWEET-SPOT%','pct']],
    power: [['hr_per_pa','HR / PA','pct'],['xbh_per_hit','XBH / HIT','pct'],['hr_per_fb','HR / CLASSIFIED FB','pct']],
    expected: [['xba','xBA','ratio'],['xslg','xSLG','ratio'],['xwoba','xwOBA','ratio']],
    batted_ball: [['ground_ball_pct','GB%','pct'],['line_drive_pct','LD%','pct'],
                  ['fly_ball_pct','FB%','pct'],['popup_pct','PU%','pct']],
    bat_tracking: [['avg_bat_speed','AVG BAT SPEED','one'],
                   ['fast_swing_pct','FAST SWING%','pct'],['avg_swing_length','SWING LENGTH','two']],
  };
  function formatValue(v,kind) {
    if(v==null || !Number.isFinite(Number(v)))return '—';
    if(kind==='pct')return (Number(v)*100).toFixed(1)+'%';
    if(kind==='ratio')return Number(v).toFixed(3).replace(/^0\./,'.');
    if(kind==='one')return Number(v).toFixed(1);
    if(kind==='two')return Number(v).toFixed(2);
    if(kind==='int')return fmt(Math.round(Number(v)));
    return String(v);
  }
  function metricCard(label,metric,kind) {
    const value=metric?.value;
    let foot='';
    if(metric?.denominator!=null){
      foot=`${fmt(Number(metric.numerator ?? 0))} / ${fmt(Number(metric.denominator))}`;
    }
    if(metric?.note && !foot)foot=metric.note;
    const el=stat(label,formatValue(value,kind),foot);
    if(metric?.status && metric.status!=='incomplete_source')el.dataset.quality=metric.status;
    if(metric?.note)el.title=metric.note;
    return el;
  }
  function buildSection(el,values,defs){
    const target=$(el);target.replaceChildren();
    for(const [key,label,kind] of defs)target.append(metricCard(label,values?.[key],kind));
  }
  function renderStats(data){
    const shown=Number(data.counts?.pitches)>0;
    for(const id of ['offense-section','discipline-section','contact-section','expected-section',
                     'batted-section','platoon-section','fangraphs-section'])$(id).hidden=!shown;
    if(!shown)return;
    const c=data.counts;
    const basic=[['PA',c.pa],['AB',c.ab],['H',c.h],['HR',c.hr],['2B',c.double],['3B',c.triple],['BB',c.bb],['SO',c.so]];
    const traditional=$('traditional-stats'); traditional.replaceChildren();
    for(const [label,n] of basic)traditional.append(stat(label,fmt(n),'Terminal outcomes'));
    for(const [key,label,kind] of spec.traditional)traditional.append(metricCard(label,data.traditional?.[key],kind));
    buildSection('discipline-stats',data.discipline,spec.discipline);
    buildSection('contact-stats',data.contact_quality,spec.contact_quality);
    buildSection('power-stats',data.power,spec.power);
    buildSection('expected-stats',data.expected,spec.expected);
    buildSection('batted-stats',data.batted_ball,spec.batted_ball);
    buildSection('bat-tracking-stats',data.bat_tracking,spec.bat_tracking);
    const platoon=$('platoon-rows');platoon.replaceChildren();
    for(const hand of ['R','L']){
      const d=data.platoon_splits?.[hand];if(!d)continue;
      const entries=[hand+'HP',fmt(d.counts.pa),
        ...['avg','obp','slg','ops','woba_fg_weights'].map(k=>formatValue(d.traditional[k]?.value,'ratio')),
        formatValue(d.traditional.bb_pct?.value,'pct'),formatValue(d.traditional.k_pct?.value,'pct'),
        formatValue(d.discipline.chase_pct?.value,'pct'),formatValue(d.contact_quality.hard_hit_pct?.value,'pct')];
      const tr=document.createElement('tr');
      for(const v of entries){const td=document.createElement('td');td.textContent=v;tr.append(td);}
      platoon.append(tr);
    }
    const fg=data.published_fangraphs || {};
    const fgDiv=$('fg-stats');fgDiv.replaceChildren();
    if(fg.status==='published_full_season'){
      const columns=[['wrc_plus','wRC+','int'],['war','fWAR','one'],['woba','wOBA','ratio'],
        ['pa','PA','int'],['off','Off','one'],['bsr','BsR','one'],['def','Def','one'],
        ['bb_pct','BB%','pct'],['k_pct','K%','pct'],['iso','ISO','ratio']];
      for(const [key,label,kind] of columns){
        if(fg.values?.[key]!=null)fgDiv.append(stat(label,formatValue(fg.values[key],kind),'Published full season'));
      }
      $('fg-note').textContent=`Imported FanGraphs season snapshot as of ${fg.source_as_of}. Source: ${fg.source_url}`;
    }else{
      $('fg-note').textContent=fg.note || (fg.status==='not_applicable_filtered_scope'
       ?'Published full-season values intentionally hidden under pitcher-hand splits.'
       :'No source-linked FanGraphs season snapshot imported.');
    }
  }
  async function showProfile(id) {
    const season=$('season').value;
    const path=`hitters/${id}/profile${season?'?season='+encodeURIComponent(season):''}`;
    const d=await api(path);
    const stats=season?await api(`hitters/${id}/stats?season=${encodeURIComponent(season)}${$('pitcher-hand').value?'&pitcher_hand='+encodeURIComponent($('pitcher-hand').value):''}`):null;
    $('profile').hidden=false;$('empty').hidden=true;
    if(stats)renderStats(stats);else for(const id of ['offense-section','discipline-section','contact-section','expected-section','batted-section','platoon-section','fangraphs-section'])$(id).hidden=true;
    $('player-name').textContent=d.hitter.name;
    $('player-id').textContent=`MLB ID ${d.hitter.mlbam_id}`;
    $('player-season').textContent=season||'All Seasons';
    $('player-details').textContent=`Bats ${d.hitter.bats||'—'} · Throws ${d.hitter.throws||'—'} · ${d.hitter.name_resolved?'Verified name':'Name unresolved'}`;
    $('monogram').textContent=d.hitter.name_resolved?d.hitter.name.split(/\s+/).map(x=>x[0]).slice(0,2).join(''): 'HD';
    $('pitch-count').textContent=fmt(d.pitch_count);
    const sample=$('sample-grid');sample.replaceChildren(
      stat('PITCHES FACED',fmt(d.pitch_count),'Imported only'),
      stat('GAMES',fmt(d.games),'Observed'),
      stat('BATTED-BALL EVENTS',fmt(d.batted_ball_events),'Observed'),
      stat('DATE RANGE',d.date_from?`${d.date_from} → ${d.date_to}`:'—','Statcast records only')
    );
    $('data-notice').textContent=d.has_statcast_pitches?
      'The event ledger passed keyset and official-game reconciliation; measurement availability varies by statistic. All numeric rates identify their underlying denominators.' :
      'Registry record only: no Statcast pitches have been imported for this hitter and season. No offensive performance metrics are inferred.';
    const families=$('families');families.replaceChildren();
    for(const row of d.pitch_families){
      const tr=document.createElement('tr');
      for(const text of [row.family,fmt(row.pitches),row.share_pct==null?'—':row.share_pct.toFixed(1)+'%']){
        const td=document.createElement('td');td.textContent=text;tr.append(td);
      }families.append(tr);
    }
    const fields=$('field-coverage');fields.replaceChildren();
    const labels={launch_speed:'EXIT VELOCITY',launch_angle:'LAUNCH ANGLE',hc_x:'SPRAY X',hc_y:'SPRAY Y',bat_speed:'BAT SPEED',estimated_woba_using_speedangle:'EXPECTED wOBA CONTACT'};
    for(const [key,v] of Object.entries(d.field_coverage))fields.append(stat(labels[key]||key,fmt(v.non_null),v.pct_of_pitches==null?'No pitches':`${v.pct_of_pitches}% of all pitches`));
  }
  async function setup() {
    try{
      const [years,coverage]=await Promise.all([api('seasons'),api('coverage')]);
      const select=$('season');
      for(const y of years.seasons)select.append(makeOption(y,y));
      // Select 2026 when available to match the pitcher's default season.
      if(years.seasons.includes(2026))select.value='2026';
      renderCoverage(coverage);
      await refreshDirectory();
      if(!names.length){$('empty').textContent='No hitter registry records found. Run the seed-registry command to initialize the directory.';$('empty').hidden=false;}
    }catch(e){showError(e.message);$('filter-status').textContent='API not ready';}
  }
  $('hitter').addEventListener('change',e=>{selectedId=Number(e.target.value)||null;});
  $('pitcher-hand').addEventListener('change',()=>{$('profile').hidden=true;});
  $('season').addEventListener('change',async()=>{try{await refreshDirectory();$('profile').hidden=true;}catch(e){showError(e.message);}});
  let debounce;
  $('search').addEventListener('input',()=>{clearTimeout(debounce);debounce=setTimeout(()=>refreshDirectory().catch(e=>showError(e.message)),250);});
  $('filters').addEventListener('submit',async event=>{
    event.preventDefault();showError(null);
    if(!selectedId){showError('Choose a hitter from the list before loading a profile.');return;}
    try{await showProfile(selectedId);}catch(e){showError(e.message);}
  });
  setup();
})();
