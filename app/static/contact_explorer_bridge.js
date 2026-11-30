'use strict';
// URL -> original Explorer controls. Does not access or mutate the frozen model.
(() => {
  const query=new URLSearchParams(location.search);
  const rawId=query.get('mlbam_id');
  const year=query.get('year');
  if(!/^\d{5,8}$/.test(rawId||'') || !['2025','2026'].includes(year))return;
  let attempts=0;
  const choose=()=>{
    const yearCtl=document.getElementById('overlayYear');
    const list=document.getElementById('playerList');
    const input=document.getElementById('player');
    if(!yearCtl||!list||!input||yearCtl.disabled)return false;
    if(yearCtl.value!==year){yearCtl.value=year;yearCtl.dispatchEvent(new Event('change'));}
    const matching=[...list.options].find(option=>option.value.endsWith(`ID ${rawId})`));
    if(!matching){
      const status=document.getElementById('status');
      if(status)status.textContent=`MLB ${rawId} has no published ${year} Contact Space overlay (at least 50 usable contacts required). Select another hitter or season.`;
      input.value='';
      input.dispatchEvent(new Event('input'));
      // Original selectPlayer clears status synchronously; set the notice again.
      if(status)status.textContent=`No ${year} Contact Space overlay for MLB ${rawId}. At least 50 usable contacts are required.`;
      return true;
    }
    input.value=matching.value;
    input.dispatchEvent(new Event('input'));
    return true;
  };
  // Module initializes by loading grid.json/players.json asynchronously.
  const timer=setInterval(()=>{attempts++;if(choose()||attempts>200)clearInterval(timer);},150);
})();
