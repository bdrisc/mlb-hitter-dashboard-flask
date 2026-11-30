"use strict";
/* Route adapter only: the pinned, unmodified app.js remains the source of
   truth for 26 input edits, Manual/Linked scenarios, safeguards and warnings. */
(() => {
  const status = document.getElementById('phase6-deeplink-status');
  const workbench = document.getElementById('workbench');
  const select = document.getElementById('player');
  const search = document.getElementById('search');
  if (!status || !workbench || !select || !search) return;

  const params = new URLSearchParams(window.location.search);
  const requested = params.get('mlbam_id');
  const compact=params.get('compact')==='1';
  if(compact && requested){
    const notify=()=>{const h=document.querySelector('main.wrap')?.getBoundingClientRect().height; if(Number.isFinite(h))window.parent.postMessage({type:'projection-lab:height',key:requested,height:h},window.location.origin);};
    const wrap=document.querySelector('main.wrap');if(wrap)new ResizeObserver(notify).observe(wrap);
    window.addEventListener('load',notify);window.addEventListener('resize',notify);
  }
  if (requested == null) {
    status.textContent = '2027 projected wOBA · Choose a hitter to explore a manual or linked scenario.';
    return;
  }
  if (!/^\d{5,8}$/.test(requested)) {
    status.classList.add('warning');
    status.textContent = 'Invalid MLBAM ID in the dashboard link. Choose a hitter from the search menu.';
    return;
  }

  let applied = false;
  const connect = () => {
    if (applied || workbench.hidden || !select.options.length) return;
    applied = true;
    if ([...select.options].some(option => option.value === requested)) {
      select.value = requested;
      select.dispatchEvent(new Event('change', {bubbles:true}));
      const hitter = select.selectedOptions[0]?.textContent || ('MLB ' + requested);
      status.textContent = compact?`${hitter} · 2027 Forecast`:`${hitter} · MLB ${requested} · 2027 baseline and scenarios (independent of 2025–2026 dashboard filters).`;
    } else {
      // Crucial safety behavior: do not silently present the default first
      // hitter's projection as if it belonged to an unsupported MLBAM ID.
      if(compact){workbench.hidden=true;status.classList.add('warning');status.textContent='No Frozen 2027 Projection Available for This Hitter.';return;}
      search.value = requested;
      search.dispatchEvent(new Event('input', {bubbles:true}));
      status.classList.add('warning');
      status.textContent = `MLB ${requested} is not among the 462 hitters in this frozen 2027 projection. No projection has been assigned. Clear the roster search to choose an eligible hitter.`;
    }
  };
  const observer = new MutationObserver(() => {connect();if (applied) observer.disconnect();});
  observer.observe(workbench, {attributes:true, attributeFilter:['hidden']});
  connect();
  // Original player selector continues to work. This updates the URL to the
  // newly selected player after a user makes a different selection.
  select.addEventListener('change', () => {
    if (!applied || compact || !/^\d{5,8}$/.test(select.value)) return;
    const url = new URL(window.location.href);
    url.searchParams.set('mlbam_id', select.value);
    window.history.replaceState(null, '', url.toString());
    status.classList.remove('warning');
    status.textContent = `${select.selectedOptions[0]?.textContent || 'Selected hitter'} · 2027 frozen projection · Manual/Linked scenarios.`;
  });
})();
