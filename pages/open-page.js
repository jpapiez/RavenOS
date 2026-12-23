// SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 ECOM Extensions Pty Ltd
//
// Runs inside Mainsail or Fluidd (Q623): a button in their message boxes can only send a command to the printer. nginx adds
// this script to their start page (RavenOS scripts/ravenos-system.sh); their own files stay as they are. "Yes" in the box
// "VAOC calibration not done yet" (macros/idex/vaoc.cfg, _RAVEN_VAOC_ASK) also opens the VAOC page, only in the tab that
// was clicked.
(() => {
  const TITLE = 'VAOC calibration not done yet';
  document.addEventListener('click', (e) => {
    const button = e.target instanceof Element ? e.target.closest('button') : null;
    if (!button || button.textContent.trim().toLowerCase() !== 'yes') return;
    const box = button.closest('.v-dialog, [role="dialog"]');
    if (!box || !box.textContent.includes(TITLE)) return;
    // the page's own click handler sends the command first
    setTimeout(() => location.assign('/r3dtech/vaoc/'), 500);
  }, true);

  // the skew measurement window (Q658): our own pop-up with input fields
  const s = document.createElement('script');
  s.src = '/r3dtech/skew-form.js?v=1';
  document.head.appendChild(s);
})();
