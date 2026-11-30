"use strict";
// Only used in compact, same-origin iframe view; no access to model internals.
(() => {
  const params = new URLSearchParams(window.location.search);
  const key = `${params.get('mlbam_id')}:${params.get('year')}`;
  let queued = false;
  const publishHeight = () => {
    queued = false;
    const body = document.body;
    if (!body) return;
    // Use intrinsic content height, not documentElement.scrollHeight: that
    // would grow with the parent frame viewport and create a resize loop.
    const height = Math.ceil(body.getBoundingClientRect().height);
    if (height > 0) window.parent.postMessage({type:"contact-space:height",key,height},window.location.origin);
  };
  const schedule = () => {
    if (queued) return;
    queued = true;
    requestAnimationFrame(publishHeight);
  };
  window.addEventListener("load", schedule);
  window.addEventListener("resize", schedule);
  if ("ResizeObserver" in window) new ResizeObserver(schedule).observe(document.body);
  new MutationObserver(schedule).observe(document.body, {childList:true,subtree:true,characterData:true,attributes:true});
  if (document.fonts?.ready) document.fonts.ready.then(schedule);
  schedule();
})();

// Reuse the upstream module's own keyboard zoom; no edits to frozen code,
// data, model, or the standalone Explorer. Import resolves the same module
// URL already present in the HTML, so initialization is not duplicated.
(() => {
  if (!document.documentElement.classList.contains('contact-embed')) return;
  const upstream = document.querySelector('script[type="module"][src*="assets/explorer.js"]');
  if (!upstream) return;
  import(new URL(upstream.getAttribute('src'), document.baseURI).href).then(() => {
    const map = document.getElementById('space');
    if (!map) return;
    const zoomIn = () => map.dispatchEvent(new KeyboardEvent('keydown', {key:'+', bubbles:true, cancelable:true}));
    zoomIn(); // upstream step is +0.1, or 10% closer
    document.getElementById('resetView')?.addEventListener('click', zoomIn);
    document.querySelectorAll('[data-view]').forEach(button => button.addEventListener('click', zoomIn));
    map.dataset.compactDefaultZoom='1.1';
  }).catch(error => console.warn('Compact Contact Space zoom unavailable:', error));
})();

// Compact-only display vocabulary. The frozen module recreates several labels
// and tooltip nodes after interactions, so translate text nodes on insertion
// and updates rather than changing upstream model files or control IDs.
(() => {
  if (!document.documentElement.classList.contains('contact-embed')) return;
  const translate = text => text
    .replace(/\bContact Space\b/g,'Batted Ball Explorer')
    .replace(/\bContacts\b/g,'Batted Balls').replace(/\bcontacts\b/g,'batted balls')
    .replace(/\bPlayer Contact\b/g,'Player Batted Balls')
    .replace(/\bModeled Contact\b/g,'Modeled Batted Ball')
    .replace(/\bActual Contact\b/g,'Actual Batted Balls')
    .replace(/\bHard Contact\b/g,'Hard Hit Batted Balls')
    .replace(/\bAir Contact\b/g,'Airborne Batted Balls')
    .replace(/\bSame Contact\b/g,'Same Batted Ball')
    .replace(/\bContact Map\b/g,'Batted Ball Map')
    .replace(/\bcontact map\b/g,'batted ball map')
    .replace(/\bcontact data\b/g,'batted ball data')
    .replace(/\bcontact distribution\b/g,'batted ball distribution')
    .replace(/\bcontact combinations\b/g,'batted ball combinations')
    .replace(/\bcontact value\b/g,'batted ball value')
    .replace(/\bcontact quality\b/g,'batted ball quality')
    .replace(/\bcontact within\b/g,'batted balls within')
    .replace(/\bfiltered contact\b/g,'filtered batted balls')
    .replace(/\bhard contact\b/g,'hard hit batted balls')
    .replace(/\bactual contact\b/g,'actual batted balls')
    .replace(/\bLeft[- ]handed contact\b/gi,'Left handed batted balls')
    .replace(/\bcompare contact at\b/gi,'Compare batted balls at')
    .replace(/([’']s) contact(?=[.…]|$)/g,'$1 batted balls');
  const attrs=['title','aria-label','placeholder'];
  const update = node => {
    if (node.nodeType===Node.TEXT_NODE) {
      if (node.parentElement?.closest('script,style')) return;
      const next=translate(node.data);if(next!==node.data)node.data=next;
      return;
    }
    if(node.nodeType!==Node.ELEMENT_NODE||node.matches('script,style'))return;
    for(const attr of attrs){const value=node.getAttribute(attr);if(value!==null){const next=translate(value);if(next!==value)node.setAttribute(attr,next);}}
    for(const child of node.childNodes)update(child);
  };
  update(document.body);
  new MutationObserver(records=>{
    for(const record of records){
      if(record.type==='childList')for(const node of record.addedNodes)update(node);
      else update(record.target);
    }
  }).observe(document.body,{subtree:true,childList:true,characterData:true,attributes:true,attributeFilter:attrs});
})();
