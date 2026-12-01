"use strict";
/* Embedded frozen 2027 forecast does not inherit current-season filters. */
(() => {
  const link=document.getElementById('projection-lab-link'), note=document.getElementById('projection-lab-status'), frame=document.getElementById('projection-lab-frame');
  if(!link||!note||!frame)return;
  let cohort=null,cohortFailure=null,latestKey=null,loadedKey=null;
  const cohortPromise=fetch('/projection-lab/cohort.json',{headers:{Accept:'application/json'}}).then(async res=>{
    if(!res.ok)throw Error('Projection Installation Unavailable');const data=await res.json();
    if(data.projection_year!==2027||data.cohort_size!==463||data.editable_fields!==26||!Array.isArray(data.mlbam_ids))throw Error('Projection Source/Version Mismatch');
    cohort=new Set(data.mlbam_ids.map(String));
  }).catch(e=>{cohortFailure=e.message;});
  window.addEventListener('hitter:profile-ready',async event=>{
    const id=String(event.detail?.mlbamId||'');if(!/^\d{5,8}$/.test(id))return;
    link.href='/projection-lab/?'+new URLSearchParams({mlbam_id:id});
    if(id===latestKey)return;latestKey=id;frame.hidden=true;note.textContent='Checking 2027 Projection Coverage…';
    await cohortPromise;if(latestKey!==id)return;
    if(cohortFailure){note.textContent='Projection unavailable: '+cohortFailure;return;}
    if(!cohort.has(id)){frame.removeAttribute('src');loadedKey=null;note.textContent='No Frozen 2027 Projection Available for This Hitter.';return;}
    note.textContent='2027 Forecast · Independent of Current-Season Filters';
    frame.hidden=false;
    if(loadedKey!==id){loadedKey=id;frame.style.height='650px';frame.src='/projection-lab/?'+new URLSearchParams({compact:'1',mlbam_id:id});}
  });
  window.addEventListener('message',event=>{
    if(event.origin!==window.location.origin||event.source!==frame.contentWindow)return;
    const msg=event.data;if(!msg||msg.type!=='projection-lab:height'||msg.key!==loadedKey||msg.key!==latestKey)return;
    const h=Number(msg.height);if(Number.isFinite(h)&&h>=100&&h<=6000)frame.style.height=Math.ceil(h+5)+'px';
  });
})();
