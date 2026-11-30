"use strict";
/* Measured advanced bat tracking and season/side Swing+ scores. Original research APIs remain intact.
 * The first three cards are rendered by the analysis response (phase3). */
(() => {
  const $ = id => document.getElementById(id);
  const parent = $('bat-stats'), notice = $('bat-tracking-notice');
  if (!parent || !notice) return;
  let token = 0, controller = null;
  const fields = [['attack_angle','Attack Angle','°'],['tilt','Swing Path Tilt','°'],
    ['attack_direction','Attack Direction','°'],['contact_x','Contact Position X','in'],
    ['contact_y','Contact Position Y','in']];
  const count = x => Number(x || 0).toLocaleString('en-US');
  function render(data, reason) {
    parent.querySelectorAll('[data-advanced-metric], [data-swing-plus]').forEach(el => el.remove());
    const local = data?.bat_tracking?.overall?.metrics;
    const published = data?.published_advanced_swing;
    for (const [key, label, unit] of fields) {
      const usePublished = published?.status === 'published_full_season' && published.metrics?.[key]?.value != null;
      const m = usePublished ? published.metrics[key] : local?.[key];
      const value = m?.value == null || !Number.isFinite(Number(m.value)) ? '—' : Number(m.value).toFixed(1) + (unit === '°' ? '°' : ' ' + unit);
      const description = reason || (usePublished ? `Baseball Savant regular season · ${count(published.competitive_swings)} competitive swings overall; metric-specific sample may differ` : `Local calculation · ${count(m?.included ?? m?.measured)} measured competitive swings · ${count(m?.swings)} observed swings${key === 'contact_x' ? ' · no equivalent published reference' : ''}`);
      const card = document.createElement('div'); card.className = 'stat'; card.dataset.advancedMetric = key;
      const title = document.createElement('small'); title.textContent = label;
      const strong = document.createElement('strong'); strong.textContent = value;
      card.append(title, strong); card.title = description; card.tabIndex = 0;
      card.setAttribute('aria-label', `${label}: ${value}. ${description}`);
      parent.append(card);
    }
    // Never average separate batting-side scores or attribute full-season models to a pitch subset.
    const model = data?.published_swing_plus;
    const profiles = model?.status === 'season_side_descriptive' ? (model.profiles || []) : [];
    for (const [target,label,definition] of [
      ['contact_rate','cSwing+','Model-supported contact ability'],
      ['xwobacon','dSwing+','Model-supported damage on contact']]) {
      const card = document.createElement('div'); card.className = 'stat swing-plus-card'; card.dataset.swingPlus = target;
      const title = document.createElement('small'); title.textContent = label; card.append(title);
      const description = reason || (profiles.length ? `${definition} · Player-held-out same-season descriptive index; 100 = season reference mean, 10 = one standard deviation. Not a forecast.` : model?.note || 'No eligible season/side model profile.');
      const values = profiles.length ? profiles : [null];
      for (const profile of values) {
        const raw = profile?.scores?.[target]?.oof_plus;
        const value = raw == null || !Number.isFinite(Number(raw)) ? '—' : Number(raw).toFixed(0);
        const line = document.createElement('div'); line.className = 'swing-plus-value'; line.dataset.side = profile?.side || '';
        if (profiles.length > 1) { const side = document.createElement('span'); side.className = 'swing-plus-side'; side.textContent = profile.side === 'L' ? 'LHH' : 'RHH'; line.append(side); }
        const strong = document.createElement('strong'); strong.textContent = value; line.append(strong); card.append(line);
      }
      card.title = profiles.length === 1 ? `${description} · Bats ${profiles[0].side}` : description;
      card.tabIndex = 0; card.setAttribute('aria-label', `${label}: ${values.map(p => { const v=p?.scores?.[target]?.oof_plus; return `${p?.side ? p.side+'HH ' : ''}${v == null || !Number.isFinite(Number(v)) ? '—' : Number(v).toFixed(0)}`; }).join(', ')}. ${card.title}`);
      parent.append(card);
    }
  }
  function filters(detail) {
    const params = new URLSearchParams({season:String(detail.season), group_by:$('group-by').value});
    for (const [param,id] of [['pitcher_hand','pitcher-hand'],['batter_side','batter-side'],['count','count'],['zones','zones'],
      ['date_from','date-from'],['date_to','date-to'],['bucket','bucket'],['team','team'],
      ['opponent','opponent'],['home_away','home-away']]) {
      if ($(id)?.value) params.set(param,$(id).value);
    }
    return params;
  }
  async function reload(detail) {
    const id=Number(detail.mlbamId), year=Number(detail.season); if (!id || !year) return;
    const now=++token; if(controller)controller.abort(); controller=new AbortController();
    const query=filters(detail).toString();
    parent.dataset.trackingStatus='loading'; parent.dataset.trackingQuery=query; parent.dataset.trackingPlayer=String(id);
    parent.setAttribute('aria-busy','true'); notice.hidden=true; notice.textContent='';
    render(null,'Loading advanced bat tracking');
    try {
      const resp=await fetch(`/api/v1/hitters/${id}/swing-mechanics?${query}`,{signal:controller.signal});
      const data=await resp.json(); if(!resp.ok)throw new Error(data.message||`HTTP ${resp.status}`);
      if(now!==token)return;
      render(data); parent.dataset.trackingStatus='ready';
    } catch(e) {
      if(e.name==='AbortError'||now!==token)return;
      render(null,'Advanced bat tracking unavailable'); parent.dataset.trackingStatus='error';
      notice.textContent='Advanced bat tracking unavailable. Try applying the filters again.'; notice.hidden=false;
    } finally {if(now===token)parent.setAttribute('aria-busy','false');}
  }
  window.addEventListener('hitter:profile-ready',e=>reload(e.detail||{}));
})();
