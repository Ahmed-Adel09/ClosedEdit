/* ============================================================
   assets.js — left-panel "Assets" tab: list rendering,
   preview modal, and the file-type icon helper. The
   normalizeAssets normalizer lives in state.js so the same
   mapping is used everywhere; this module just consumes it.
   ============================================================ */

import { $, el, icon as makeIcon, fmtDuration, showModal } from './dom.js';

export function assetIcon(a) {
  const fn = (a.filename || '').toLowerCase();
  if (/\.(mp4|mov|avi|mkv|webm)$/.test(fn)) return 'video';
  if (/\.(mp3|wav|aac|flac|m4a)$/.test(fn)) return 'audio';
  if (/\.(png|jpg|jpeg|gif|webp|bmp)$/.test(fn)) return 'image';
  return 'file';
}

function formatAspectRatio(w, h) {
  if (!w || !h) return '';
  const r = w / h;
  if (Math.abs(r - 16 / 9) < 0.04) return '16:9';
  if (Math.abs(r - 9 / 16) < 0.04) return '9:16';
  if (Math.abs(r - 1) < 0.03) return '1:1';
  if (Math.abs(r - 4 / 5) < 0.04) return '4:5';
  if (Math.abs(r - 4 / 3) < 0.04) return '4:3';
  return `${w}×${h}`;
}

export function renderAssets(assets, { onAddToTimeline } = {}) {
  const list = $('#assets-list');
  if (!list) return;
  list.innerHTML = '';
  if (!assets.length) {
    list.appendChild(el('div', { class: 'empty-state' }, ['No media yet.', el('br'), 'Drop video, audio, or images below.']));
    return;
  }
  for (const a of assets) {
    const icon = assetIcon(a);
    const addBtn = el('button', {
      class: 'btn btn-ghost btn-xs',
      type: 'button',
      title: 'Add to track V1 at end',
    }, ['+ Add']);
    addBtn.addEventListener('click', (ev) => {
      ev.stopPropagation();
      if (typeof onAddToTimeline === 'function') onAddToTimeline(a);
    });
    const dur = a.duration_s ? fmtDuration(a.duration_s) : '';
    const ratio = formatAspectRatio(a.width, a.height);
    const badges = [];
    if (dur) badges.push(el('span', { class: 'asset-badge' }, [dur]));
    if (ratio) {
      const title = (a.width && a.height) ? `${a.width}×${a.height}` : ratio;
      badges.push(el('span', { class: 'asset-badge asset-badge-ratio', title }, [ratio]));
    }
    const card = el('div', { class: 'asset-card' }, [
      el('div', { class: 'asset-icon' }, [makeIcon(icon)]),
      el('div', { class: 'asset-meta' }, [
        el('div', { class: 'asset-filename', title: a.filename }, [a.filename]),
        badges.length ? el('div', { class: 'asset-sub' }, badges) : null,
      ]),
      addBtn,
    ]);
    card.addEventListener('click', () => openAssetPreview(a));
    list.appendChild(card);
  }
}

export function openAssetPreview(asset) {
  const titleEl = $('#asset-preview-title');
  const video = $('#asset-preview-video');
  // v1.4 P0-2: the backend's ``AssetInfo.url`` is a servable route
  // (e.g. ``/api/projects/abc/assets/13957.../file``) that streams the
  // asset bytes with the right ``Content-Type`` and Range support.
  // Set it as the ``<video>`` src so the browser actually plays it.
  if (asset.url) {
    video.src = asset.url;
    titleEl.textContent = asset.filename;
  } else {
    // No URL — clear any previous source and annotate the title so
    // the user knows why the player is blank (instead of staring at
    // an empty modal wondering if it's broken). The bare filename
    // alone would be indistinguishable from a working preview that
    // hasn't loaded yet.
    video.removeAttribute('src');
    titleEl.textContent = `${asset.filename} (no preview available)`;
  }
  video.load();
  showModal('modal-asset-preview');
}
