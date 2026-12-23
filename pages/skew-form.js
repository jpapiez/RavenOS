// SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 ECOM Extensions Pty Ltd
//
// The skew measurement window (Q658, docs/design-q651-skew-correction.md). Loaded by open-page.js, which nginx adds to
// Mainsail's and Fluidd's start page; their own files stay as they are. Mainsail's own pop-up can't hold input fields,
// so this is our own: it shows while Klipper's flag _RAVEN_SKEW_CAL.form is on (macros/skew.cfg, _RAVEN_SKEW_FORM),
// in every open tab, also when the page is opened later. Save → RAVEN_SKEW_SAVE (klippy/extras/raven_skew.py).
(() => {
  if (window.__ravenSkewForm) return;
  window.__ravenSkewForm = true;

  const OBJ = 'gcode_macro _RAVEN_SKEW_CAL';
  const POLL_MS = 2000;
  const ROWS = [
    ['AC', 'corner flat to corner flat, front left to back right'],
    ['BD', 'corner flat to corner flat, front right to back left'],
    ['AD', 'from the tip at A to the tip at D'],
  ];
  let box = null;
  let busy = false;
  let shownError = null;                              // the printer's last refusal reason already on screen

  const css = `
    #raven-skew{position:fixed;inset:0;z-index:100000;background:rgba(0,0,0,.6);display:flex;align-items:center;
      justify-content:center;font-family:Roboto,Arial,sans-serif}
    #raven-skew .w{background:#1e1e1e;color:#fff;width:440px;max-width:94vw;border-radius:6px;
      box-shadow:0 10px 40px rgba(0,0,0,.6);overflow:hidden}
    #raven-skew .t{background:#2a2a2a;padding:14px 18px;font-size:18px;font-weight:500}
    #raven-skew .b{padding:16px 18px;font-size:14px;line-height:1.45}
    #raven-skew .b p{margin:0 0 12px}
    #raven-skew .e{color:#ff6b6b;font-weight:500}
    #raven-skew .r{display:flex;align-items:center;gap:10px;margin:10px 0}
    #raven-skew .r label{width:42px;font-size:18px;font-weight:500}
    #raven-skew .r input{width:130px;font-size:20px;padding:8px 10px;background:#121212;color:#fff;
      border:1px solid #555;border-radius:4px;text-align:right}
    #raven-skew .r input:focus{outline:none;border-color:#72b41a}
    #raven-skew .r small{color:#aaa;font-size:12px;flex:1}
    #raven-skew .f{display:flex;justify-content:flex-end;gap:10px;padding:12px 18px;background:#2a2a2a}
    #raven-skew button{font-size:14px;font-weight:500;text-transform:uppercase;letter-spacing:.05em;border:0;
      border-radius:4px;padding:9px 18px;cursor:pointer;color:#fff;background:#444}
    #raven-skew button.s{background:#72b41a}
    #raven-skew button:disabled{opacity:.5;cursor:default}`;

  async function query() {
    const r = await fetch('/printer/objects/query?' + encodeURIComponent(OBJ) + '=form,error', { cache: 'no-store' });
    if (!r.ok) return null;
    return ((await r.json()).result.status || {})[OBJ] || null;
  }

  async function send(script) {
    const r = await fetch('/printer/gcode/script?script=' + encodeURIComponent(script), { method: 'POST' });
    if (r.ok) return null;
    try { return (await r.json()).error.message; } catch (e) { return 'the printer did not answer (' + r.status + ')'; }
  }

  function el(tag, attrs, text) {
    const e = document.createElement(tag);
    Object.entries(attrs || {}).forEach(([k, v]) => e.setAttribute(k, v));
    if (text) e.textContent = text;
    return e;
  }

  function show(error) {
    if (!box) {
      if (!document.getElementById('raven-skew-css')) {
        document.head.appendChild(el('style', { id: 'raven-skew-css' }, css));
      }
      box = el('div', { id: 'raven-skew' });
      const w = el('div', { class: 'w', role: 'dialog' });
      w.appendChild(el('div', { class: 't' }, 'Skew correction: measurements'));
      const b = el('div', { class: 'b' });
      b.appendChild(el('p', { class: 'e' }));
      b.appendChild(el('p', {}, 'Let the bed cool and take the square off. Put it in front of you the way it was ' +
        'printed, with A at the front left. Measure in mm:'));
      ROWS.forEach(([name, hint]) => {
        const r = el('div', { class: 'r' });
        r.appendChild(el('label', { for: 'raven-skew-' + name }, name));
        r.appendChild(el('input', { id: 'raven-skew-' + name, inputmode: 'decimal', autocomplete: 'off',
          placeholder: '000.00' }));
        r.appendChild(el('span', {}, 'mm'));
        r.appendChild(el('small', {}, hint));
        b.appendChild(r);
      });
      b.appendChild(el('p', {}, 'Save switches the correction on and restarts Klipper.'));
      w.appendChild(b);
      const f = el('div', { class: 'f' });
      const cancel = el('button', { type: 'button' }, 'Cancel');
      const save = el('button', { type: 'button', class: 's' }, 'Save');
      cancel.onclick = onCancel;
      save.onclick = onSave;
      f.append(cancel, save);
      w.appendChild(f);
      box.appendChild(w);
      box.addEventListener('keydown', (e) => { if (e.key === 'Enter') onSave(); e.stopPropagation(); });
      document.body.appendChild(box);
      setTimeout(() => box && box.querySelector('input').focus(), 50);
    }
    if (!busy && error !== shownError) { shownError = error; setError(error); }
  }

  function setError(text) {
    if (box) box.querySelector('.e').textContent = text || '';
    if (box) box.querySelector('.e').style.display = text ? '' : 'none';
  }

  function hide() {
    if (box) box.remove();
    box = null;
    busy = false;
    shownError = null;
  }

  function setBusy(on) {
    busy = on;
    if (box) box.querySelectorAll('button, input').forEach((e) => { e.disabled = on; });
  }

  async function onCancel() {
    setBusy(true);
    const err = await send('_RAVEN_SKEW_FORM_CLOSE');
    if (err) { setBusy(false); setError(err); return; }
    hide();
  }

  async function onSave() {
    if (busy || !box) return;
    const vals = ROWS.map(([name]) => box.querySelector('#raven-skew-' + name).value.trim().replace(',', '.'));
    const missing = ROWS.filter((_, i) => !/^\d+(\.\d+)?$/.test(vals[i])).map(([name]) => name);
    if (missing.length) { setError('Enter a number for ' + missing.join(', ') + '.'); return; }
    setBusy(true);
    setError('');
    let err;
    try {
      err = await send('RAVEN_SKEW_SAVE AC=' + vals[0] + ' BD=' + vals[1] + ' AD=' + vals[2]);
    } catch (e) {
      err = null;                                     // Klipper restarting (SAVE_CONFIG) drops the request
    }
    if (err && !/disconnect|shutdown|restart/i.test(err)) { setBusy(false); setError(err.replace(/^!!\s*/, '')); return; }
    const st = await query().catch(() => null);
    if (st && st.form) { setBusy(false); shownError = st.error; setError(st.error || 'Not saved: check the console.'); return; }
    // saved: the flag is off and Klipper restarts
    box.querySelector('.b').replaceChildren(el('p', {}, 'Saved. Klipper restarts to switch the skew correction on.'));
    box.querySelector('.f').replaceChildren();
    setTimeout(hide, 3000);
  }

  async function poll() {
    if (!document.hidden && !busy) {
      try {
        const st = await query();
        if (st && st.form) show(st.error);
        else if (box) hide();
      } catch (e) { /* printer not reachable: try again later */ }
    }
    setTimeout(poll, POLL_MS);
  }
  poll();
})();
