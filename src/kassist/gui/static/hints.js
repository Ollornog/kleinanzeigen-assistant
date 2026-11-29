// Help texts under form fields stay behind an ⓘ next to the field's label (one click shows or hides them).
// Without JavaScript they stay visible: the CSS hides them only under html.js.
(() => {
  'use strict';
  const label = document.documentElement.dataset.hintLabel || 'Help';
  let n = 0;
  document.querySelectorAll('.ka-content .field > p').forEach((hint) => {
    const field = hint.parentElement;
    if (field.querySelector(':scope > .ka-info')) return;
    hint.id = hint.id || `ka-hint-${++n}`;
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'ka-info';
    btn.textContent = 'ⓘ';
    btn.title = label;
    btn.setAttribute('aria-label', label);
    btn.setAttribute('aria-expanded', 'false');
    btn.setAttribute('aria-controls', hint.id);
    btn.addEventListener('click', (ev) => {
      ev.preventDefault();
      const open = field.classList.toggle('ka-hint-open');
      btn.setAttribute('aria-expanded', String(open));
    });
    const head = field.querySelector(':scope > .ka-labelrow > label, :scope > label');
    if (head) head.append(' ', btn); else field.insertBefore(btn, hint);
  });
})();
