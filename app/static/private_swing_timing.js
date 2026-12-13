'use strict';
(()=>{
const $=id=>document.getElementById(id);if(!$('pst-toggle'))return;
const el=(tag,text,cls)=>{const n=document.createElement(tag);if(text!=null)n.textContent=text;if(cls)n.className=cls;return n;};
const fmt=(v,d=1,u='')=>v==null||!Number.isFinite(Number(v))?'—':Number(v).toFixed(d).replace(/^-/,'−')+u;
const signed=(v,d=1,u='')=>v==null?'—':(v>0?'+':'')+fmt(v,d,u);
const row=(root,values)=>{const tr=el('tr');values.forEach(v=>tr.append(el('td',v)));root.append(tr);return tr;};
const peerName=d=>({R:'RHH',L:'LHH',S:'SH',U:'unavailable'})[d.benchmark?.side]||'unavailable';
function peerValue(d,k,dp,u,sg=false){const ref=d.benchmark?.metrics?.[k];return sg?signed(ref?.value,dp,u):fmt(ref?.value,dp,u);}
function peerText(d,k,dp,u,sg=false){return `MLB ${peerName(d)} Season: ${peerValue(d,k,dp,u,sg)}`;}
function peerTitle(d,k){return `Typical peer = median of ${d.benchmark?.metrics?.[k]?.n??0} qualifying full season hitters in the same observed batting side category, excluding this hitter. Reference remains fixed when report filters narrow the sample. At least 10 peers required.`;}
function card(root,label,value,sub,peer,definition,detail){const c=el('div',null,'stat');const name=el('small',label);if(definition){name.title=definition;name.tabIndex=0;}c.append(name,el('strong',value));if(sub)c.append(el('em',sub));if(peer){const p=el('em',peer,'pst-peer');if(detail){p.title=detail;p.tabIndex=0;}c.append(p);}root.append(c);}
let controller=null,serial=0;
const svg=(tag,attrs={},text)=>{const n=document.createElementNS('http://www.w3.org/2000/svg',tag);for(const [k,v] of Object.entries(attrs))n.setAttribute(k,String(v));if(text!=null)n.textContent=text;return n;};
function drawDistribution(d){
 const hist=$('pst-distribution'),series=d.distribution.series,labels=d.distribution.labels;
 const w=800,h=225,l=48,r=12,t=12,b=44,step=(w-l-r)/labels.length;
 const max=Math.max(5,Math.ceil(Math.max(0,...series.flatMap(s=>s.pct.filter(v=>v!=null)))/5)*5);
 const chart=svg('svg',{viewBox:`0 0 ${w} ${h}`,role:'img','aria-label':'Percent of fair or foul contacts by depth band'});
 const y=v=>h-b-(v/max)*(h-b-t);
 for(let i=0;i<=4;i++){const v=max*i/4;chart.append(svg('line',{x1:l,y1:y(v),x2:w-r,y2:y(v),stroke:'#dce4e8'}),svg('text',{x:l-7,y:y(v)+4,'text-anchor':'end',fill:'#526572','font-size':13},`${Number(v.toFixed(1))}%`));}
 labels.forEach((label,i)=>{series.forEach((s,j)=>{const v=s.pct[i];if(v==null)return;const x=l+i*step+step*.13+j*step*.37,rect=svg('rect',{x,y:y(v),width:step*.34,height:h-b-y(v),fill:s.outcome==='fair'?'#3572a5':'#e09b40',rx:1});rect.append(svg('title',{},`${s.outcome} · ${label} in: ${fmt(v,1,'%')}`));chart.append(rect);});chart.append(svg('text',{x:l+(i+.5)*step,y:h-b+16,'text-anchor':'middle','font-size':13,fill:'#526572'},label));});
 // The histogram uses equal-width categorical bins with unequal numeric ranges.
 // Interpolate within each finite bin; put open-tail medians at the tail center.
 const edges=[-Infinity,0,10,15,20,25,30,35,40,45,50,60,Infinity];
 for(const seriesItem of series){
   const v=seriesItem.median;
   if(v==null||!Number.isFinite(v)||labels.length!==edges.length-1)continue;
   const i=edges.findIndex((edge,j)=>j<edges.length-1&&v>=edge&&v<edges[j+1]);
   if(i<0)continue;
   const f=Number.isFinite(edges[i])&&Number.isFinite(edges[i+1])?(v-edges[i])/(edges[i+1]-edges[i]):.5;
   const x=l+(i+f)*step,color=seriesItem.outcome==='fair'?'#3572a5':'#e09b40';
   const line=svg('line',{x1:x,x2:x,y1:t,y2:h-b,stroke:color,'stroke-width':2.5,'stroke-dasharray':'6 4','data-median':seriesItem.outcome});
   line.append(svg('title',{},`${seriesItem.outcome} median: ${fmt(v,1,'″')}`));
   // White underlay keeps dashed reference visible against same-color bars.
   chart.append(svg('line',{x1:x,x2:x,y1:t,y2:h-b,stroke:'#fff','stroke-width':4.5,'stroke-dasharray':'6 4','pointer-events':'none'}),line);
 }
 chart.append(svg('text',{x:(l+w-r)/2,y:h-7,'text-anchor':'middle','font-size':14,fill:'#526572'},'Contact Depth (inches)'));
 if(!series.some(s=>s.pct.some(v=>v!=null)))chart.append(svg('text',{x:w/2,y:h/2,'text-anchor':'middle','font-size':14,fill:'#66727e'},'Insufficient measured contact'));
 hist.replaceChildren(chart);const legend=$('pst-dist-note');legend.replaceChildren();for(const s of series){const item=el('span',null,'pst-legend-item'),swatch=el('span',null,'pst-legend-swatch');swatch.style.backgroundColor=s.outcome==='fair'?'#3572a5':'#e09b40';item.append(swatch,el('span',`${s.outcome==='fair'?'Fair':'Foul'} · Median ${fmt(s.median,1,'″')}`));legend.append(item);}const key=el('span',null,'pst-legend-item'),dash=el('span',null,'pst-legend-median');dash.style.borderColor='#526572';key.append(dash,el('span','Dashed Lines: Medians'));legend.append(key);
}
function render(d){const o=d.overall,t=d.two_strike,root=$('pst-overview');root.replaceChildren();$('pst-peer-change').textContent=`MLB ${peerName(d)} Season Change`;
const overview=[['Median Contact Depth','depth',1,'″',false,null,'Median measured contact distance in front of the hitter. Depth is a timing proxy, not swing start time.'],['Contact Depth IQR','iqr',1,'″',false,null,null],['Two Strike Foul Depth','two_strike_foul_depth',1,'″',false,null,'Median measured depth on ordinary fouls with two strikes.'],['2 Strike Bat Speed Retention','speed_retention_pct',1,'%',false,null,'Average competitive bat speed with two strikes divided by average bat speed with 0–1 strikes.'],['2 Strike Swing Length Change','length_change',2,' ft',true,null,'Average competitive swing length with two strikes minus average with 0–1 strikes.']];
for(const [label,k,dp,u,sg,sub,def] of overview)card(root,label,(sg?signed:fmt)(o[k],dp,u),sub,peerText(d,k,dp,u,sg),def,k==='iqr'?null:peerTitle(d,k));
drawDistribution(d);
const out=$('pst-two');out.replaceChildren();for(const [label,k,n,dp,u] of [['Bat Speed','speed','speed_n',1,' mph'],['Swing Length','length','length_n',2,' ft'],['Zone Contact','zone_contact_pct','zone_swings',1,'%'],['Chase','chase_pct','out_pitches',1,'%'],['Foul%','foul_pct','swings',1,'%'],['Whiff','whiff_pct','swings',1,'%'],['xwOBAcon','xwobacon','xwobacon_n',3,'']]){const a=t.early[k],b=t.two[k],unit=u==='%'?' pp':u;const tr=row(out,[label,fmt(a,dp,u),fmt(b,dp,u),signed(a==null||b==null?null:b-a,dp,unit),peerValue(d,'change_'+k,dp,unit,true)]);tr.lastElementChild.title=peerTitle(d,'change_'+k);if(k==='foul_pct')tr.firstElementChild.title='Ordinary foul balls that do not end the plate appearance, divided by all eligible swings.';if(k==='speed'||k==='length')tr.firstElementChild.title='Measured competitive swings; full season qualification before count splits.';}
const s=t.survival,sv=$('pst-survival');sv.replaceChildren();for(const [label,k,den,def] of [['K% After Reaching Two Strikes','strikeout_pct','two_strike_pa','Strikeouts divided by completed single batter plate appearances reaching two strikes; filters apply to the terminal pitch.'],['K% With Two Strike Foul','strikeout_after_foul_pct','pa_with_foul','Strikeout rate in completed single-batter PAs containing at least one non-terminal ordinary foul with two strikes. Filters apply to the terminal pitch; foul history uses the complete PA. Descriptive, not causal.'],['K% Without Two Strike Foul','strikeout_without_foul_pct','pa_without_foul','Strikeout rate in completed single-batter PAs reaching two strikes without a non-terminal ordinary foul. Filters apply to the terminal pitch; foul history uses the complete PA. Descriptive, not causal.']])card(sv,label,fmt(s[k],1,'%'),null,peerText(d,k,1,'%'),def,peerTitle(d,k));}
function fillPitchTable(d){
 for(const tr of document.querySelectorAll('#pitch-performance-rows tr[data-bucket]')){
  const r=d?.groups?.[tr.dataset.bucket];
  for(const cell of tr.querySelectorAll('[data-pst-field]')){
   const k=cell.dataset.pstField,v=r?.[k],n=r?.[k==='fair_delta'?'fair_adjusted_n':k==='foul_delta'?'foul_adjusted_n':k==='delta'?'adjusted_n':'tracked'];
   cell.textContent=k==='depth'?fmt(v,1,'″'):v==null?'—':k==='delta'?`${signed(v,1,'″')} (${n})`:signed(v,1,'″');
   cell.title=n==null?'Timing unavailable':`${n} measured observations; minimum 20. ${k==='depth'?'Median contact depth.':'Negative means deeper, positive means farther forward relative to the contextual reference.'}`;
  }
 }
}
function clear(){++serial;controller?.abort();fillPitchTable(null);window.HitterPhase4?.setTiming(null);$('pst-content').hidden=true;$('pst-status').hidden=false;$('pst-status').textContent='Loading timing metrics…';}
async function load(id,params,expected){const token=++serial;controller?.abort();controller=new AbortController();try{
 const r=await fetch(`/api/v1/hitters/${id}/swing-timing?${params}`,{signal:controller.signal});const d=await r.json();if(!r.ok)throw Error(d.error||'Profile unavailable');if(token!==serial)return;
 if(expected?.timingBase!=null&&(d.base_pitches!==expected.timingBase||d.selected_pitches!==expected.timingSelected||expected.timingGroups.some(([k,n])=>d.groups?.[k]?.pitches!==n)||Object.keys(d.groups||{}).length!==expected.timingGroups.length))throw Error('Timing and native report sample mismatch');
 render(d);fillPitchTable(d);window.HitterPhase4?.setTiming(d.location_cells);$('pst-status').hidden=true;$('pst-status').textContent='';$('pst-content').hidden=false;
 }catch(e){if(e.name!=='AbortError'&&token===serial){$('pst-status').hidden=false;$('pst-status').textContent=`Swing timing unavailable: ${e.message}`;}}}
$('pst-toggle').addEventListener('click',()=>{const body=$('pst-body');body.hidden=!body.hidden;$('pst-toggle').textContent=body.hidden?'Show Analysis':'Hide Analysis';$('pst-toggle').setAttribute('aria-expanded',String(!body.hidden));});
window.addEventListener('hitter:timing-loading',clear);
window.addEventListener('hitter:profile-ready',e=>{const id=String(e.detail?.mlbamId||''),year=String(e.detail?.season||'');if(!/^\d+$/.test(id)||!['2025','2026'].includes(year))return;const params=e.detail?.timingParams||`season=${year}`;load(id,params,e.detail);});
})();
