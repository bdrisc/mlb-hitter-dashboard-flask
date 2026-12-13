'use strict';
// Phase 4 light-weight canvas views. No models/metrics are refit in the browser.
(() => {
  const $=id=>document.getElementById(id);
  const palette={ink:'#2f4351',grid:'#dce4e8',teal:'#14888c',blue:'#3572a5',orange:'#e09b40',red:'#b14b55',gray:'#9aa9b4',green:'#318667'};
  let last=null;
  /* private timing v2.6 */
  let timingCells=null;
  const fmt=n=>Number(n||0).toLocaleString('en-US');
  const pct=n=>n==null?'—':(n*100).toFixed(1)+'%';
  const n1=n=>n==null?'—':Number(n).toFixed(1);
  const n3=n=>n==null?'—':Number(n).toFixed(3);
  function canvas(id,heightForWidth){
    const el=$(id);if(!el)return null;
    const w=Math.max(1,Math.round(el.clientWidth||500));
    const ratio=el.id==='chart-spray' ? .98 : el.id==='chart-evla' ? .86 : el.id==='chart-location' ? .80 : .62;
    const h=heightForWidth?heightForWidth(w):Math.max(190,Math.round(w*ratio));
    const dpr=Math.min(2,window.devicePixelRatio||1);
    el.width=Math.round(w*dpr);el.height=Math.round(h*dpr);
    const g=el.getContext('2d');g.setTransform(dpr,0,0,dpr,0,0);
    g.clearRect(0,0,w,h);g.font='12px Inter,system-ui,sans-serif';
    return {g,w,h};
  }
  function line(g,coords,color=palette.grid,width=1){g.strokeStyle=color;g.lineWidth=width;g.beginPath();coords.forEach(([x,y],i)=>i?g.lineTo(x,y):g.moveTo(x,y));g.stroke();}
  function label(g,t,x,y,color=palette.ink,align='left') {g.fillStyle=color;g.textAlign=align;g.fillText(String(t),x,y);}
  function noData(g,w,h,text='No valid measurements in this sample') {label(g,text,w/2,h/2,palette.gray,'center');}
  function dot(g,x,y,r,col,alpha=.78){g.globalAlpha=alpha;g.fillStyle=col;g.beginPath();g.arc(x,y,r,0,2*Math.PI);g.fill();g.globalAlpha=1;}
  function resultColor(event,barrel=false){
    if(barrel)return palette.red;
    if(event==='home_run')return palette.orange;
    if(['single','double','triple'].includes(event))return palette.teal;
    return palette.blue;
  }
  // Both batted ball charts share the same logical canvas height. Use the
  // full available field width and grow the pair only when a low spray point
  // needs extra room. A single x/y scale preserves the field's proportions.
  function battedBallLayout(d,w){
    const size=Math.max(1,w-20),top=24;
    const bottom=Math.max(202,...(d.spray?.points||[]).map(p=>p.y));
    return {size,top,height:Math.max(190,Math.round(w*.86),Math.ceil(top+bottom/250*size+8))};
  }
  function spray(d){
    const points=d.spray?.points||[];
    const c=canvas('chart-spray',w=>battedBallLayout(d,w).height);if(!c)return;const {g,w,h}=c;
    const {size,top}=battedBallLayout(d,w),left=(w-size)/2;
    const px=x=>left+x/250*size,py=y=>top+y/250*size;
    // Approximate schematic field lines, not physical outfield wall coordinates.
    line(g,[[px(125),py(202)],[px(12),py(88)]],palette.gray,1.5);
    line(g,[[px(125),py(202)],[px(238),py(88)]],palette.gray,1.5);
    g.strokeStyle=palette.grid;g.setLineDash([4,5]);g.beginPath();g.ellipse(px(125),py(202),size*.45,size*.36,0,Math.PI*1.08,Math.PI*1.92);g.stroke();g.setLineDash([]);
    line(g,[[px(125),py(202)],[px(106),py(184)],[px(125),py(167)],[px(144),py(184)],[px(125),py(202)]],palette.gray);
    if(!points.length){noData(g,w,h);return;}
    for(const p of points)dot(g,px(p.x),py(p.y),points.length>600?2.4:3.6,resultColor(p.event),.58);
    label(g,'3B Line',px(27),py(135),palette.gray);label(g,'1B Line',px(195)+7,py(135)+5,palette.gray,'left');
    const legendX=Math.max(8,(w-160)/2);label(g,'Hits',legendX,14,palette.teal);label(g,'HR',legendX+49,14,palette.orange);label(g,'Other BBE',legendX+91,14,palette.blue);
  }
  function axes(g,w,h,xLo,xHi,yLo,yHi,xTicks,yTicks){
    const p={l:45,r:16,t:20,b:36};
    const xx=v=>p.l+(v-xLo)/(xHi-xLo)*(w-p.l-p.r);
    const yy=v=>h-p.b-(v-yLo)/(yHi-yLo)*(h-p.t-p.b);
    for(const t of xTicks){line(g,[[xx(t),p.t],[xx(t),h-p.b]],palette.grid);label(g,t,xx(t),h-17,palette.ink,'center');}
    for(const t of yTicks){line(g,[[p.l,yy(t)],[w-p.r,yy(t)]],palette.grid);label(g,yLo===0&&yHi===1?Math.round(t*100)+'%':t,p.l-8,yy(t)+4,palette.ink,'right');}
    return {xx,yy,p};
  }
  function evla(d){
    const c=canvas('chart-evla',w=>battedBallLayout(d,w).height);if(!c)return;const {g,w,h}=c;
    const points=d.ev_la?.points||[];
    // Keep all valid measured points, including EV above 110 mph.
    const maxEV=Math.max(110,Math.ceil(Math.max(0,...points.map(p=>p.ev))/10)*10);
    const R=Math.max(1,Math.min(w-70,(h-64)/2)), origin={x:(w-R)/2,y:(h-28)/2+12};
    const xy=(a,v)=>[origin.x+Math.cos(a*Math.PI/180)*v/maxEV*R,origin.y-Math.sin(a*Math.PI/180)*v/maxEV*R];
    g.fillStyle='#f2f5f7';g.beginPath();g.moveTo(origin.x,origin.y);g.arc(origin.x,origin.y,R,-Math.PI/2,Math.PI/2);g.closePath();g.fill();
    g.strokeStyle='#a6b7c0';g.lineWidth=1;g.stroke();
    g.setLineDash([3,4]);
    for(const speed of [80,100]){g.beginPath();g.arc(origin.x,origin.y,R*speed/maxEV,-Math.PI/2,Math.PI/2);g.stroke();const [x,y]=xy(-54,speed);label(g,speed+' mph',x+3,y-3,palette.ink);}
    for(const a of [-90,0,35,90]){const p=xy(a,maxEV);line(g,[[origin.x,origin.y],p],'#b7c5cd');const t=xy(a,maxEV+7);label(g,a+'°',t[0]+(a===0?2:0),t[1]+4,palette.ink,a===0?'left':'center');}g.setLineDash([]);
    // Small vector baseball at the launch origin; no external image dependency.
    dot(g,origin.x,origin.y,7,'#fff',1);g.strokeStyle='#8a9ca8';g.beginPath();g.arc(origin.x,origin.y,7,0,Math.PI*2);g.stroke();
    g.strokeStyle='#b14b55';for(const dx of [-3,3]){g.beginPath();g.arc(origin.x+dx*2,origin.y,5,dx<0?-1:2.14,dx<0?1:4.14);g.stroke();}
    const colors={single:'#3572a5',double:'#318667',triple:'#8054a1',home_run:'#b14b55',out:'#8999a6',error:'#d6a036'};
    const outcome=p=>['single','double','triple','home_run'].includes(p.event)?p.event:p.event==='field_error'?'error':'out';
    for(const pt of points){const [x,y]=xy(pt.la,pt.ev);dot(g,x,y,points.length>400?2.5:3.4,colors[outcome(pt)],.82);}
    if(!points.length)noData(g,w,h);
    const keys=[['single','1B'],['double','2B'],['triple','3B'],['home_run','HR'],['out','Out'],['error','Error']];
    const legendW=keys.length*40;let x=Math.max(4,(w-legendW)/2);
    g.font='11px Inter,system-ui,sans-serif';for(const [key,name] of keys){dot(g,x+5,h-9,3.5,colors[key],1);label(g,name,x+12,h-5);x+=40;}
  }
  const active=(kind,key)=>($({zones:'zones',count:'count'}[kind])?.value||'').split(',').includes(String(key));
  const toggle=(kind,key)=>window.HitterChartFilters?.toggle(kind,key);
  function hitRegion(e,el,w,h,regions){
    const rect=el.getBoundingClientRect(),x=(e.clientX-rect.left)*w/rect.width,y=(e.clientY-rect.top)*h/rect.height;
    return regions.slice().reverse().find(r=>x>=r.x&&x<=r.x+r.cw&&y>=r.y&&y<=r.y+r.ch);
  }
  function location(d){
    const c=canvas('chart-location');if(!c)return;const {g,w,h}=c;
    const zone=d.location?.zone_grid,selected=$('location-metric')?.value||'density';
    const timing=selected.startsWith('timing_'),timingKey=selected.slice(7);
    const legend=$('location-comparison-legend');
    if(legend){legend.hidden=selected==='density';legend.textContent=selected==='whiff'?'Blue: higher whiff rate · Red: lower whiff rate · White: league average':selected==='swing'?'Blue: lower swing rate · Red: higher swing rate · White: league average':'';}
    const canvasEl=$('chart-location');canvasEl.onmousemove=null;
    canvasEl.title='';
    if(!zone?.cells?.length){noData(g,w,h,'No Classified Pitch Locations');return;}
    const cells=new Map(zone.cells.map(v=>[v.zone,v]));
    // Inner strike zone is a true proportional rectangle at the median recorded height.
    // Surrounding four visual quadrants are schematic, not spatial bins of equal area.
    const aspect=zone.display_height_ft/zone.plate_width_ft;
    const innerW=Math.min(w*.47,(h-45)*.64/aspect),innerH=innerW*aspect;
    const outerW=Math.min(w-36,innerW*1.82),outerH=Math.min(h-37,innerH*1.68);
    const cx=w/2,cy=(h-15)/2,ox=cx-outerW/2,oy=cy-outerH/2,ix=cx-innerW/2,iy=cy-innerH/2;
    const metric=c=>timing?(timingCells?.[c.zone]?.[timingKey]??null):selected==='density'?c.pitches:selected==='whiff'?(c.swings?c.whiffs/c.swings:null):(c.pitches?c.swings/c.pitches:null);
    /* private timing v2.7 */ if(legend&&$('pst-toggle')){legend.hidden=true;legend.textContent='';}
    const vals=zone.cells.map(metric).filter(v=>v!=null);const max=Math.max(1,...vals);
    const mix=(a,b,t)=>'rgb('+a.map((v,i)=>Math.round(v+(b[i]-v)*t)).join(',')+')';
    const hoverRegions=[];
    const paint=(c,x,y,cw,ch,tx,ty)=>{
      const v=metric(c),cmp=c.league_comparison?.[selected+'_pct'];
      // Fixed 15 percentage point range in either direction; rate labels
      // are the hitter's actual rates, not deltas or league values.
      const delta=cmp?.delta;
      const score=delta==null?null:Math.max(-1,Math.min(1,(selected==='whiff'?-delta:delta)/.15));
      const timingScore=v==null?null:Math.max(-1,Math.min(1,timingKey==='depth'?(v-30)/20:v/6));
      const f=timing?(timingScore==null?null:(timingScore+1)/2):selected==='density'?(v==null?null:v/max):score==null?null:(score+1)/2;
      const color=f==null?'#eef1f4':selected==='density'&&v===0?'#ffffff':f<.5?mix([96,137,190],[248,250,252],f*2):mix([248,250,252],[201,83,89],(f-.5)*2);
      g.fillStyle=color;g.fillRect(x,y,cw,ch);g.strokeStyle='#aab8c0';g.lineWidth=.85;g.strokeRect(x,y,cw,ch);
      const tc=timingCells?.[c.zone],tn=tc?.[timingKey==='depth'?'tracked':timingKey==='fair_delta'?'fair_adjusted_n':timingKey==='foul_delta'?'foul_adjusted_n':'adjusted_n']??0;
      const text=v==null?'—':timing?((timingKey!=='depth'&&v>0?'+':'')+Number(v).toFixed(1).replace(/^-/,'−')+'″'):selected==='density'?fmt(v):pct(v);
      g.font=`600 ${w<360?11:13}px Inter,system-ui,sans-serif`;label(g,text,tx,ty+4,palette.ink,'center');
      if(timing){g.font='10px Inter,system-ui,sans-serif';label(g,`n=${tn}`,tx,ty+17,palette.ink,'center');}
      const detail=timing?`${text} · n=${tn} · ${v==null?'Insufficient sample or unavailable (minimum 20)':timingKey==='depth'?'Blue: deeper · Red: farther forward · neutral at 30 inches':'Blue: deeper · Red: farther forward · neutral at zero reference difference'}`:selected==='density'?`${fmt(c.pitches)} pitches`:`Hitter ${pct(v)} · League ${pct(cmp?.league_rate)}${delta==null?' · Comparison unavailable':` · ${delta>=0?'+':''}${(delta*100).toFixed(1)} pp`}`;
      hoverRegions.push({x,y,cw,ch,key:c.zone,detail:`Zone ${c.zone}: ${detail}`});
      if(active('zones',c.zone)){
        g.strokeStyle='#087983';g.lineWidth=3;g.strokeRect(x+2,y+2,cw-4,ch-4);
        g.font='bold 12px Inter,system-ui,sans-serif';label(g,'✓',tx,ty-12,'#087983','center');
      }
    };
    for(let j=0;j<2;j++)for(let i=0;i<2;i++)paint(cells.get(11+j*2+i),ox+i*outerW/2,oy+j*outerH/2,outerW/2,outerH/2,ox+(i?.80:.20)*outerW,oy+(j?.86:.14)*outerH);
    for(let j=0;j<3;j++)for(let i=0;i<3;i++){const x=ix+i*innerW/3,y=iy+j*innerH/3;paint(cells.get(1+j*3+i),x,y,innerW/3,innerH/3,x+innerW/6,y+innerH/6);}
    g.strokeStyle='#314a5d';g.lineWidth=1.8;g.strokeRect(ix,iy,innerW,innerH);
    canvasEl.onmousemove=e=>{
      const region=hitRegion(e,canvasEl,w,h,hoverRegions);
      canvasEl.style.cursor=region?'pointer':'default';
      canvasEl.title=region?region.detail+' · Click to toggle':'13 Statcast zones';
    };
    canvasEl.onclick=e=>{const region=hitRegion(e,canvasEl,w,h,hoverRegions);if(region)toggle('zones',region.key);};
    // Native buttons provide accessible alternatives and allow zero-sample selections.
    const zoneButtons=$('zone-selectors');if(zoneButtons){
      zoneButtons.replaceChildren();for(const c of zone.cells){const b=document.createElement('button');b.type='button';b.textContent=String(c.zone);b.dataset.zone=String(c.zone);b.title=`Zone ${c.zone} · ${fmt(c.pitches)} tracked pitches`;b.setAttribute('aria-label',`Zone ${c.zone}`);b.setAttribute('aria-pressed',String(active('zones',c.zone)));b.onclick=()=>toggle('zones',c.zone);zoneButtons.append(b);}
    }
    if($('zone-selection-status'))$('zone-selection-status').textContent=$('zones')?.value?`Selected Zones: ${$('zones').value}`:'All Zones';
    g.font='11px Inter,system-ui,sans-serif';label(g,'Catcher’s View',w/2,h-5,palette.gray,'center');
    $('chart-location').title=`${fmt(zone.located_with_zone)} pitches · ${zone.plane}-of-plate · 17-inch plate width · stored Statcast zone codes · ${zone.display_height_fallback?'representative display height':'median recorded height'}`;
  }
  function count(d){
    const c=canvas('chart-count');if(!c)return;const {g,w,h}=c;
    const {xx,yy,p}=axes(g,w,h,0,12,0,1,[],[0,.25,.5,.75,1]);
    const bins=d.by_count||[];const bw=(xx(1)-xx(0))*.36;const regions=[];
    for(let i=0;i<bins.length;i++){
      const b=bins[i],x=xx(i+.5);const left=xx(i),width=xx(i+1)-left;
      regions.push({x:left,y:p.t,cw:width,ch:h-p.t,key:b.count});
      if(active('count',b.count)){g.fillStyle='#cde8e9';g.fillRect(left,p.t,width,h-p.t);}

      if(b.swing_pct!=null){g.fillStyle=palette.teal;g.fillRect(x-bw-1,yy(b.swing_pct),bw,yy(0)-yy(b.swing_pct));}
      if(b.whiff_pct!=null){g.fillStyle=palette.orange;g.fillRect(x+1,yy(b.whiff_pct),bw,yy(0)-yy(b.whiff_pct));}
      // Stagger count labels on narrow canvases to retain all twelve counts.
      label(g,b.count,x,w<=350?(i%2===0?h-22:h-8):h-16,palette.ink,'center');
    }
    label(g,'Swing%',p.l+4,12,palette.teal);
    label(g,'Whiff%',w-15,12,palette.orange,'right');
    const el=$('chart-count');el.onclick=e=>{const r=hitRegion(e,el,w,h,regions);if(r)toggle('count',r.key);};el.onmousemove=e=>{const r=hitRegion(e,el,w,h,regions);el.style.cursor=r?'pointer':'default';el.title=r?`${r.key} · Click to toggle`:'';};
    const sizes=$('count-samples');if(sizes){sizes.replaceChildren();for(const b of bins){const tile=document.createElement('button');tile.type='button';tile.dataset.count=b.count;tile.setAttribute('aria-pressed',String(active('count',b.count)));const span=document.createElement('span');span.textContent=`${b.count}: ${fmt(b.tracked)}`;tile.append(span);tile.title=`${fmt(b.tracked)} tracked pitches · ${fmt(b.swings)} swings · Click to toggle`;tile.onclick=()=>toggle('count',b.count);sizes.append(tile);}}
    if($('count-selection-status'))$('count-selection-status').textContent=$('count')?.value?`Selected Counts: ${$('count').value}`:'All Counts';
  }
  function render(d){
    last=d;
    spray(d);evla(d);location(d);count(d);
    if($('visual-state')){ $('visual-state').textContent=`${fmt(d.sample.pitch_rows)} selected pitch rows · charts follow the current filters`; $('visual-state').hidden=true; }
  }
  function loading(){if($('visual-state')){ $('visual-state').textContent='Loading chart data…'; $('visual-state').hidden=false; }}
  function error(message){if($('visual-state')){ $('visual-state').textContent='Visualization unavailable: '+message; $('visual-state').hidden=false; }}
  $('location-metric')?.addEventListener('change',()=>{if(last)location(last);});
  let resizeTimer;window.addEventListener('resize',()=>{clearTimeout(resizeTimer);resizeTimer=setTimeout(()=>{if(last)render(last);},130);});
  $('clear-zones')?.addEventListener('click',()=>toggle('zones',null));
  $('clear-counts')?.addEventListener('click',()=>toggle('count',null));
  window.HitterPhase4={render,loading,error,setTiming(cells){timingCells=cells;if(last)location(last);if(cells===null)last=null;},refreshSelection(){if(last){location(last);count(last);}}};
})();
