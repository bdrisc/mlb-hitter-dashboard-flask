"use strict";
/* Phase 7 observed plate discipline; never relabel the empirical reference as Respected+. */
(() => {
  const $=id=>document.getElementById(id);
  if(!$('decision-quality-section'))return;
  let seq=0, controller=null;
  const pct=x=>x==null||!Number.isFinite(Number(x))?'—':Number(x).toFixed(1)+'%';
  const pp=x=>x==null||!Number.isFinite(Number(x))?'—':(Number(x)>=0?'+':'')+Number(x).toFixed(1)+' pp';
  const n=x=>Number(x||0).toLocaleString('en-US');
  function card(label,value,info){
    const el=document.createElement('div');el.className='stat';
    const a=document.createElement('small');a.textContent=label;
    const b=document.createElement('strong');b.textContent=value;
    const c=document.createElement('em');c.textContent=info;
    el.append(a,b,c);return el;
  }
  function drawBars(data){
    const out=$('phase7-zone-bars');out.replaceChildren();
    for(const [label,value,expected] of [
      ['Actual Zone%',data.empirical_expected_zone.observed_zone_pct_matched,false],
      ['Expected Zone%',data.empirical_expected_zone.expected_zone_pct,true]]){
      const line=document.createElement('div');line.className='phase7-zone-line';
      const name=document.createElement('span');name.textContent=label;
      const track=document.createElement('div');track.className='phase7-zone-track';
      const bar=document.createElement('div');bar.className='phase7-zone-fill'+(expected?' expected':'');
      bar.style.width=(value==null?0:Math.max(0,Math.min(100,Number(value))))+'%';track.append(bar);
      const shown=document.createElement('strong');shown.textContent=pct(value);
      line.append(name,track,shown);out.append(line);
    }
    const x=data.empirical_expected_zone;
    const note=$('phase7-reference-note');
    note.textContent=`Expected − actual: ${pp(x.expected_minus_observed_pp)} · matched ${n(x.matched_pitches)} / ${n(x.located_pitches)} located pitches (${pct(x.coverage_pct)} coverage). `+
      (x.approx_95_ci_pp?`Approximate game-bootstrap 95% interval: ${x.approx_95_ci_pp[0].toFixed(1)} to ${x.approx_95_ci_pp[1].toFixed(1)} pp. `:
        'Uncertainty interval withheld: insufficient matched pitches, games, or reference coverage. ')+
      'Same-season, count × pitcher-hand reference excluding this hitter; not Respected+ or a causal estimate.';
  }
  function drawCount(data){
    const parent=$('phase7-count-rows');parent.replaceChildren();
    for(const x of data.by_count){
      const tr=document.createElement('tr');
      for(const v of [x.count,n(x.located),pct(x.zone_pct),pct(x.expected_zone_pct_matched),pp(x.context_gap_pp),pct(x.swing_pct_tracked),pct(x.chase_pct_tracked)]){
        const td=document.createElement('td');td.textContent=v;tr.append(td);
      }parent.append(tr);
    }
    if(!data.by_count.length){
      const tr=document.createElement('tr');const td=document.createElement('td');td.colSpan=7;td.textContent='No located eligible pitches for these filters.';tr.append(td);parent.append(tr);
    }
  }
  function drawTrend(data){
    const canvas=$('phase7-trend-chart');const rect=canvas.getBoundingClientRect();
    const w=Math.max(310,Math.round(rect.width)||420),h=245,dpr=Math.min(2,window.devicePixelRatio||1);
    canvas.width=Math.round(w*dpr);canvas.height=Math.round(h*dpr);
    const ctx=canvas.getContext('2d');ctx.setTransform(dpr,0,0,dpr,0,0);ctx.clearRect(0,0,w,h);
    const pad={l:40,r:14,t:27,b:33},dw=w-pad.l-pad.r,dh=h-pad.t-pad.b;
    ctx.font='11px sans-serif';ctx.lineWidth=1;
    for(let y=0;y<=4;y++){
      const v=100-y*25,yp=pad.t+y*dh/4;
      ctx.strokeStyle='#dbe4ea';ctx.beginPath();ctx.moveTo(pad.l,yp);ctx.lineTo(w-pad.r,yp);ctx.stroke();
      ctx.fillStyle='#617988';ctx.fillText(v+'%',6,yp+4);
    }
    const series=[['zone_pct','#087f8c'],['chase_pct','#c78633']];
    for(const [key,color] of series){
      ctx.strokeStyle=color;ctx.fillStyle=color;ctx.lineWidth=2;
      let last=null;
      data.monthly.forEach((x,i)=>{
        if(x[key]==null){last=null;return;}
        const xp=pad.l+(data.monthly.length<2?.5:i/(data.monthly.length-1))*dw;
        const yp=pad.t+(100-x[key])/100*dh;
        const index=Number(x.month.slice(0,4))*12+Number(x.month.slice(5,7));
        if(last && index-last[2]===1){ctx.beginPath();ctx.moveTo(last[0],last[1]);ctx.lineTo(xp,yp);ctx.stroke();}
        ctx.beginPath();ctx.arc(xp,yp,3,0,Math.PI*2);ctx.fill();last=[xp,yp,index];
      });
    }
    ctx.textAlign='center';ctx.fillStyle='#5c7080';ctx.font='10px sans-serif';
    data.monthly.forEach((x,i)=>ctx.fillText(x.month.slice(5),pad.l+(data.monthly.length<2?.5:i/(data.monthly.length-1))*dw,h-10));
    ctx.textAlign='left';ctx.fillStyle='#087f8c';ctx.fillText('Zone%',pad.l,15);ctx.fillStyle='#c78633';ctx.fillText('Chase%',pad.l+65,15);
    $('phase7-trend-note').textContent=data.monthly.length?
      data.monthly.map(x=>`${x.month}: ${n(x.located)} located, ${n(x.outside_pitches)} outside`).join(' · '):'No tracked pitches in the selected date window.';
  }
  function render(data){
    const c=$('phase7-stat-cards');c.replaceChildren();
    const d=data.observed,s=data.sample;
    for(const [label,value,info] of [
      ['Observed Zone%',pct(d.zone_pct),`${n(s.located_pitches)} tracked pitches`],
      ['Heart-zone Share',pct(d.heart_pct),'Custom inner two-thirds zone'],
      ['Chase%',pct(d.chase_pct),`${n(d.chases)} / ${n(d.outside_pitches)} tracked outside pitches`],
      ['Swing% on Zone Pitches',pct(d.zone_swing_pct),'Tracked, in-zone pitches only'],
      ['All-pitch Swing%',pct(d.swing_pct_tracked),'Tracked ordinary pitch events'],
      ['Location Coverage',pct(s.location_coverage_pct),`${n(s.located_pitches)} / ${n(s.ordinary_pitches)} ordinary pitches`],
    ])c.append(card(label,value,info));
    drawBars(data);drawCount(data);drawTrend(data);
    $('decision-quality-status').textContent=`${data.player.name} · ${data.season} · ${n(s.selected_pitches)} selected pitch rows. Observed discipline follows the current filters; no Decision+ or Respected+ model score is released.`;
  }
  function params(){
    const p=new URLSearchParams({season:$('season').value,group_by:$('group-by').value});
    for(const [key,id] of [['pitcher_hand','pitcher-hand'],['batter_side','batter-side'],['count','count'],
      ['date_from','date-from'],['date_to','date-to'],['bucket','bucket'],['team','team'],
      ['opponent','opponent'],['home_away','home-away']])if($(id)?.value)p.set(key,$(id).value);
    return p.toString();
  }
  window.addEventListener('hitter:profile-ready',async e=>{
    const id=Number(e.detail?.mlbamId),season=Number(e.detail?.season);if(!id||![2025,2026].includes(season))return;
    const token=++seq;if(controller)controller.abort();controller=new AbortController();
    $('decision-quality-status').textContent='Loading measured discipline and contextual reference…';
    try{
      const resp=await fetch(`/api/v1/hitters/${id}/decision-quality?${params()}`,{signal:controller.signal});
      const body=await resp.json();if(!resp.ok)throw Error(body.message||body.error||`HTTP ${resp.status}`);
      if(token!==seq)return;render(body);
    }catch(error){if(error.name!=='AbortError'&&token===seq)$('decision-quality-status').textContent='Plate discipline unavailable: '+error.message;}
  });
})();
