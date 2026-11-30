"use strict";
(() => {
  const iframe = document.getElementById("contact-space-frame");
  const placeholder = document.getElementById("contact-embed-placeholder");
  const selected = document.getElementById("contact-embed-selected");
  const link = document.getElementById("contact-space-link");
  if (!iframe || !placeholder || !selected || !link) return;

  let selectedKey = null;
  window.addEventListener("hitter:profile-ready", event => {
    const {mlbamId, season} = event.detail || {};
    const id = String(mlbamId || "");
    const year = String(season || "");
    if (!/^\d{5,8}$/.test(id) || !["2025", "2026"].includes(year)) return;
    const qs = new URLSearchParams({mlbam_id: id, year});
    link.href = "/contact-explorer/?" + qs.toString();
    selected.textContent = `${year} full season batted balls · MLB ${id}`;
    const nextKey = `${id}:${year}`;
    if (nextKey === selectedKey) return; // filter changes never reset the camera/model
    selectedKey = nextKey;
    const embedQS = new URLSearchParams({compact: "1", mlbam_id: id, year});
    iframe.hidden = false;
    placeholder.hidden = true;
    iframe.style.height = "670px"; // replaced by exact same-origin measured height
    iframe.src = "/contact-explorer/?" + embedQS.toString();
  });

  window.addEventListener("message", event => {
    if (event.origin !== window.location.origin || event.source !== iframe.contentWindow) return;
    const msg = event.data;
    if (!msg || msg.type !== "contact-space:height" || msg.key !== selectedKey) return;
    const pixels = Number(msg.height);
    if (!Number.isFinite(pixels) || pixels < 180 || pixels > 5000) return;
    // Extra breathing room prevents a scrollbar from rounding or font-load reflow.
    iframe.style.height = `${Math.ceil(pixels) + 5}px`;
  });
})();
