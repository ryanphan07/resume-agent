// ==UserScript==
// @name         Resume Agent autofill
// @namespace    resume-agent
// @version      1.9
// @updateURL    http://127.0.0.1:__PORT__/resume-agent.user.js
// @downloadURL  http://127.0.0.1:__PORT__/resume-agent.user.js
// @description  Fills Greenhouse, Lever, Ashby, and Workday (beta) application forms from your resume agent, and saves Handshake jobs you look at as a job source. You review and click Submit.
// @match        https://*.greenhouse.io/*
// @match        https://jobs.lever.co/*
// @match        https://jobs.ashbyhq.com/*
// @match        https://*.myworkdayjobs.com/*
// @match        https://*.myworkday.com/*
// @match        https://app.joinhandshake.com/*
// @grant        GM_xmlhttpRequest
// @grant        GM_getValue
// @grant        GM_setValue
// @connect      127.0.0.1
// @run-at       document-idle
// ==/UserScript==

/* Never clicks Submit, never signs in, never touches a CAPTCHA. Talks only to the resume agent on this PC
   (127.0.0.1, while kitpilot runs). Fields it can't fill are outlined in yellow for you. */
(function () {
  'use strict';
  const TOKEN = '__TOKEN__';
  const BASE = 'http://127.0.0.1:__PORT__';
  const VERSION = '__VERSION__';  // sent with each request: the server says when it has a newer script
  // [tested] tests/test_autofill_plan.py runs the marked blocks with node.
  const DONE_RE = /thank you for (applying|your application)|application (has been |was )?(submitted|received)|we('ve| have) received your application|thanks for applying|your application is (in|complete)|successfully (submitted|applied)/i;
  const DONE_PATH = /\/(confirmation|thanks|thank[-_]?you)\/?$/i;
  // Success wording alone proves nothing: it must be a page filled in this load, or a confirmation page.
  const provesSubmit = (text, path, filledHere) => DONE_RE.test(text) && (filledHere || DONE_PATH.test(path));
  // [/tested]
  let filled = false, filledHere = false, panel = null, reported = false, raN = 0;  // raN: field ids stay unique across Workday steps

  function post(path, body, timeout) {
    return new Promise((resolve, reject) => {
      GM_xmlhttpRequest({
        method: 'POST', url: BASE + path, timeout: timeout || 240000,
        headers: { 'Content-Type': 'application/json' },
        data: JSON.stringify(Object.assign({ token: TOKEN, url: location.href, version: VERSION }, body || {})),
        onload: r => { try { resolve(JSON.parse(r.responseText)); } catch (e) { reject(e); } },
        onerror: () => reject(new Error('resume agent not running')),
        ontimeout: () => reject(new Error('timed out')),
      });
    });
  }

  // ---------------------------------------------------------------- panel
  function say(lines, color, update) {
    if (!panel) {
      panel = document.createElement('div');
      panel.style.cssText = 'position:fixed;right:16px;bottom:16px;z-index:2147483647;max-width:360px;font:13px/1.4 system-ui,sans-serif;' +
        'background:#111;color:#fff;padding:10px 12px;border-radius:8px;box-shadow:0 4px 16px rgba(0,0,0,.35)';
      document.body.appendChild(panel);
    }
    panel.style.borderLeft = '4px solid ' + (color || '#4caf50');
    const hs = location.host === 'app.joinhandshake.com';
    panel.innerHTML = '<b>Resume agent</b><br>' + lines.map(l => String(l).replace(/</g, '&lt;')).join('<br>') +
      (hs ? '' : '<br><button id="ra-fill" style="margin-top:6px">Fill again</button>') + ' <button id="ra-hide">Hide</button>';
    if (update) {
      const row = document.createElement('div');
      row.innerHTML = 'A newer version is ready: <button id="ra-update">install</button>';
      panel.appendChild(row);
      // Tampermonkey shows its install page for a link that ends in .user.js
      row.querySelector('#ra-update').onclick = () => window.open(BASE + '/resume-agent.user.js', '_blank');
    }
    if (!hs) panel.querySelector('#ra-fill').onclick = () => { filled = false; run(true); };
    panel.querySelector('#ra-hide').onclick = () => { panel.remove(); panel = null; };
  }

  // ---------------------------------------------------------------- reading the form
  const visible = el => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length) || el.type === 'file';
  const clean = s => (s || '').replace(/\s+/g, ' ').replace(/\*/g, '').trim();

  const labelOf = el => clean(rawLabelOf(el));

  // The label as the page shows it, star included.
  function rawLabelOf(el) {
    if (el.labels && el.labels.length) {
      // Lever wraps the question and its field in one label: the whole text would take a dropdown's options with it.
      return (el.labels[0].querySelector('.application-label') || el.labels[0]).innerText;
    }
    const by = el.getAttribute('aria-labelledby');
    if (by) {
      const t = by.split(/\s+/).map(id => document.getElementById(id)).filter(Boolean).map(n => n.innerText).join(' ');
      if (clean(t)) return t;
    }
    if (el.getAttribute('aria-label')) return el.getAttribute('aria-label');
    let node = el.parentElement;
    for (let i = 0; node && i < 6; i++, node = node.parentElement) {
      const l = node.querySelector('label, legend, [class*="label"], [class*="Label"], .application-label, h3, h4');
      if (l && clean(l.innerText) && !l.contains(el)) return l.innerText;
    }
    return el.placeholder || el.name || '';
  }

  function requiredOf(el, rawLabel) {
    return !!(el.required || el.getAttribute('aria-required') === 'true' || starred(rawLabel) ||
      (el.closest('[class*="required"]') !== null));
  }

  function collect() {
    const fields = [], seenGroups = new Set();
    const tag = el => { if (!el.dataset.raId) el.dataset.raId = 'f' + (raN++); return el.dataset.raId; };
    const controls = document.querySelectorAll('input, textarea, select');
    for (const el of controls) {
      const type = (el.type || el.tagName).toLowerCase();
      if (['hidden', 'submit', 'button', 'image', 'reset', 'search'].includes(type)) continue;
      if (el.closest('#ra-panel') || el.closest('[aria-hidden="true"]') && type !== 'file') continue;
      if (!visible(el) && type !== 'file') continue;
      if (type === 'radio' || type === 'checkbox') {
        const group = el.name ? document.querySelectorAll(`input[name="${CSS.escape(el.name)}"]`) : [el];
        if (type === 'checkbox' && group.length <= 1) {
          fields.push({ id: tag(el), label: labelOf(el), type: 'checkbox', required: requiredOf(el, rawLabelOf(el)) });
          continue;
        }
        if (seenGroups.has(el.name)) continue;
        seenGroups.add(el.name);
        // The question: the nearest ancestor holding the whole group, then its legend/label that isn't an option's.
        let box = el.parentElement;
        while (box && ![...group].every(g => box.contains(g))) box = box.parentElement;
        for (let i = 0; box && i < 3; i++) {
          const cand = [...box.querySelectorAll('legend, label, [class*="label"], [class*="question"], h3, h4, p')]
            .find(l => ![...group].some(g => l.contains(g) || (g.labels && [...g.labels].includes(l))) && clean(l.innerText));
          if (cand) { box.dataset.raQ = clean(cand.innerText); box.dataset.raQRaw = cand.innerText; break; }
          box = box.parentElement;
        }
        const q = (box && box.dataset.raQ) || labelOf(el) || el.name;
        // The star is looked for on the question only: a labelled input's own label is an option.
        const rawQ = box && box.dataset.raQ ? box.dataset.raQRaw : el.labels && el.labels.length ? '' : rawLabelOf(el);
        const opts = [...group].map(g => clean(g.labels && g.labels[0] ? g.labels[0].innerText : g.value));
        const gid = tag(el);
        [...group].forEach(g => g.dataset.raGroup = gid);
        fields.push({ id: gid, label: q, type: type === 'radio' ? 'radio' : 'checkboxes', options: opts, required: requiredOf(el, rawQ) });
        continue;
      }
      const label = labelOf(el), raw = rawLabelOf(el), name = el.id || el.name || '';
      if (el.getAttribute('role') === 'combobox' || /select__input|react-select/.test(el.className + ' ' + (el.id || ''))) {
        fields.push({ id: tag(el), label, type: 'combobox', name, required: requiredOf(el, raw) });
        continue;
      }
      if (el.tagName === 'SELECT') {
        fields.push({ id: tag(el), label, type: 'select', name, options: [...el.options].map(o => clean(o.text)), required: requiredOf(el, raw) });
        continue;
      }
      if (type === 'file') {
        const group = el.closest('[role="group"][aria-labelledby]');
        const heading = group ? group.getAttribute('aria-labelledby').split(/\s+/).map(id => document.getElementById(id))
          .filter(Boolean).map(n => n.innerText).join(' ') : '';
        fields.push({ id: tag(el), label: clean(uploadLabel(raw, heading, name)), type: 'file', name,
          required: requiredOf(el, raw) || starred(heading) || !!(group && group.getAttribute('aria-required') === 'true') });
        continue;
      }
      fields.push({ id: tag(el), label, type: type === 'textarea' ? 'textarea' : 'text', name, required: requiredOf(el, raw) });
    }
    // Workday "Select One" dropdowns (buttons that open a listbox); skip the ones already answered
    document.querySelectorAll('button[aria-haspopup="listbox"]').forEach(b => {
      if (b.closest('#ra-panel') || !visible(b) || b.dataset.raId) return;
      if (clean(b.innerText) && !/^select one$/i.test(clean(b.innerText))) return;
      const label = clean(labelOf(b).replace(/select one/ig, ''));
      const raw = rawLabelOf(b).replace(/select one/ig, '');
      fields.push({ id: tag(b), label, type: 'listbox', required: requiredOf(b, raw) });
    });
    // Ashby-style Yes/No button groups
    document.querySelectorAll('fieldset, [class*="_yesno"], [class*="field"]').forEach(box => {
      const btns = [...box.querySelectorAll(':scope button[type="button"]')].filter(b => /^(yes|no)$/i.test(clean(b.innerText)));
      if (btns.length >= 2 && !box.dataset.raId) {
        const lab = box.querySelector('label, legend, [class*="label"]');
        fields.push({ id: tag(box), label: lab ? clean(lab.innerText) : '', type: 'buttons', options: btns.map(b => clean(b.innerText)), required: starred(lab ? lab.innerText : '') });
      }
    });
    return fields;
  }

  // ---------------------------------------------------------------- filling
  function setValue(el, value) {
    const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : el.tagName === 'SELECT' ? HTMLSelectElement.prototype : HTMLInputElement.prototype;
    const setter = Object.getOwnPropertyDescriptor(proto, 'value').set;
    el.focus();
    setter.call(el, value);
    el.dispatchEvent(new Event('input', { bubbles: true }));
    el.dispatchEvent(new Event('change', { bubbles: true }));
    el.dispatchEvent(new Event('blur', { bubbles: true }));
  }

  // Tells a file the script attached from one Ryan chose.
  const stamp = file => [file.name, file.size, file.lastModified].join('|');

  function attach(el, f) {
    const bytes = Uint8Array.from(atob(f.b64), c => c.charCodeAt(0));
    const file = new File([bytes], f.name, { type: 'application/pdf' });
    const dt = new DataTransfer();
    dt.items.add(file);
    el.files = dt.files;
    el.dataset.raFile = stamp(file);
    el.dispatchEvent(new Event('input', { bubbles: true }));
    el.dispatchEvent(new Event('change', { bubbles: true }));
  }

  const sleep = ms => new Promise(r => setTimeout(r, ms));

  // [tested]
  const words = s => (s || '').toLowerCase().replace(/['’]/g, '').replace(/[^\p{L}\p{N}]+/gu, ' ').trim();
  // The exact option, or the only one that starts with these whole words. Anything looser can pick the wrong answer.
  function bestOption(opts, text) {
    const want = words(text);
    if (!want) return undefined;
    const exact = opts.find(o => words(o.innerText) === want);
    if (exact) return exact;
    const starts = opts.filter(o => words(o.innerText).startsWith(want + ' '));
    return starts.length === 1 ? starts[0] : undefined;
  }
  // Required: a star at either end of the label, or "(required)" at its end.
  const starred = rawLabel => /^\*|\*$|\(required\)$/i.test((rawLabel || '').replace(/\s+/g, ' ').trim());
  // Whether a choice is still unanswered. Anything already chosen (by Ryan, the page, or an earlier fill) stays.
  function choiceOpen(type, s) {
    if (type === 'select') return !s.value || /^(|(please )?(select|choose)( one| an option)?)$/.test(words(s.text));
    if (type === 'group') return !s.checked;
    if (type === 'combobox') return !(s.input || '').trim() && !(s.shown || '').trim();
    if (type === 'listbox') return /^(|select one)$/.test(words(s.text));
    return !s.clicked && !s.buttons.some(b => b.pressed === 'true' || b.checked === 'true' ||
      /(?<!un)selected|(?<!in)active/i.test(b.cls || ''));  // type 'buttons'
  }
  // What an upload is for. Its own label is often just the button's text ("Attach"), so the group's heading comes first.
  function uploadLabel(own, group, idOrName) {
    const label = (group || '').trim() ? group : own || '';
    const generic = /^(|attach|upload|upload file|choose file|browse|select file|drag and drop)$/.test(words(label));
    return generic ? (idOrName || '').replace(/[-_]+/g, ' ').trim() : label;
  }
  // [/tested]

  async function pickListbox(el, text) {
    el.click();
    for (let i = 0; i < 12; i++) {
      await sleep(250);
      const opts = [...document.querySelectorAll('[role="option"]')].filter(visible);
      if (opts.length) {
        const pick = bestOption(opts, text);
        if (pick) { pick.click(); return true; }
        document.activeElement && document.activeElement.dispatchEvent(new KeyboardEvent('keydown', { bubbles: true, key: 'Escape' }));
        return false;
      }
    }
    return false;
  }

  async function typeCombo(el, text) {
    el.focus();
    el.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }));
    setValue(el, text);
    el.dispatchEvent(new KeyboardEvent('keydown', { bubbles: true, key: 'ArrowDown' }));
    for (let i = 0; i < 12; i++) {
      await sleep(250);
      const opts = [...document.querySelectorAll('[role="option"], .select__option, [class*="option"]')].filter(visible);
      if (opts.length) {
        const pick = bestOption(opts, text);
        if (pick) {
          pick.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }));
          pick.click();
          return true;
        }
        return false;
      }
    }
    return false;
  }

  // react-select's input sits in a box a few pixels wide: an outline goes around the whole control.
  const boxOf = el => el.closest('.select__control') || el.closest('.field, .application-question, fieldset, div') || el;
  const yesNo = box => [...box.querySelectorAll('button')].filter(b => /^(yes|no)$/i.test(clean(b.innerText)));

  // Reads what a field holds now, for choiceOpen.
  function answered(el) {
    const type = (el.type || '').toLowerCase();
    if (el.dataset.raGroup !== undefined || type === 'radio' || type === 'checkbox') {
      const group = el.dataset.raGroup !== undefined ? [...document.querySelectorAll(`[data-ra-group="${el.dataset.raGroup}"]`)] : [el];
      return !choiceOpen('group', { checked: group.some(g => g.checked) });
    }
    if (el.tagName === 'SELECT') {
      const o = el.options[el.selectedIndex];
      return !choiceOpen('select', { text: o ? o.text : '', value: o ? o.value : '' });
    }
    if (el.getAttribute('role') === 'combobox' || /select__input|react-select/.test(el.className + ' ' + (el.id || ''))) {
      // react-select keeps the chosen value beside the input, not in it
      const box = el.closest('[class*="__control"], [class*="-control"]') || el.parentElement;
      const v = box && box.querySelector('[class*="single-value"], [class*="singleValue"], [class*="multi-value"], [class*="multiValue"]');
      return !choiceOpen('combobox', { input: el.value === el.dataset.raTyped ? '' : el.value, shown: v ? v.textContent : '' });
    }
    if (el.tagName === 'BUTTON') return !choiceOpen('listbox', { text: el.innerText });
    if (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA') return !!el.value;
    const buttons = yesNo(el).map(b => ({ pressed: b.getAttribute('aria-pressed'), checked: b.getAttribute('aria-checked'), cls: String(b.className) }));
    return !choiceOpen('buttons', { buttons, clicked: !!el.dataset.raClicked });
  }

  function mark(el) {
    const box = boxOf(el);
    box.style.outline = '3px solid #ffcc00';
    box.style.outlineOffset = '2px';
  }

  // Drafted answers: when Ryan edits one, send what's in the box (debounced) so the agent learns his writing style.
  const drafts = [];
  let editTimer = null;
  function sendEdits() {
    const items = drafts.filter(d => d.el.isConnected).map(d => ({ q: d.q, draft: d.draft, final: d.el.value }));
    if (items.length) post('/edits', { items }, 10000).catch(() => {});
  }
  function trackDraft(el, q, draft) {
    if (drafts.some(d => d.el === el)) return;  // "Fill again" must not send one edit twice
    drafts.push({ el, q, draft });
    el.addEventListener('input', () => { clearTimeout(editTimer); editTimer = setTimeout(sendEdits, 1500); });
  }
  document.addEventListener('click', e => {
    const b = e.target && e.target.closest && e.target.closest('button, input[type="submit"]');
    if (b && /submit|apply/i.test((b.innerText || b.value || '').trim())) sendEdits();
  }, true);

  async function apply(plan) {
    const byId = id => document.querySelector(`[data-ra-id="${id}"]`);
    let ok = 0, missed = [];
    for (const f of plan.fills) {
      const el = byId(f.id);
      if (!el) continue;
      try {
        // A file Ryan chose, or a box he unticked after the script ticked it, is his answer too.
        const his = f.file ? el.files && el.files.length && stamp(el.files[0]) !== el.dataset.raFile
          : answered(el) || (f.check && el.dataset.raTicked);
        if (his) {
          boxOf(el).style.outline = '';  // an earlier fill may have outlined it
          if (f.draft) trackDraft(el, f.q, f.value);
          continue;
        }
        if (f.file) {
          const data = f.file === 'resume' ? plan.resume : plan.cover;
          if (data) { attach(el, data); ok++; } else missed.push(el);
        } else if (f.check) {
          el.click();
          if (el.checked) el.dataset.raTicked = '1';
          ok++;
        } else if (f.option !== undefined) {
          if (el.tagName === 'SELECT') {
            const o = [...el.options].find(o => clean(o.text) === f.option);
            if (o) { setValue(el, o.value); ok++; } else missed.push(el);
          } else if (el.dataset.raGroup !== undefined || el.type === 'radio' || el.type === 'checkbox') {
            const group = document.querySelectorAll(`[data-ra-group="${f.id}"]`);
            const g = [...group].find(x => clean(x.labels && x.labels[0] ? x.labels[0].innerText : x.value) === f.option);
            if (g) { g.click(); ok++; } else missed.push(el);
          } else {
            const b = [...el.querySelectorAll('button')].find(x => clean(x.innerText) === f.option);
            if (b) { b.click(); el.dataset.raClicked = '1'; ok++; } else missed.push(el);
          }
        } else if (f.type_text !== undefined) {
          const done = el.tagName === 'BUTTON' ? await pickListbox(el, f.type_text) : await typeCombo(el, f.type_text);
          // Text we typed that matched no option is not an answer: the next fill tries again and outlines it.
          if (!done && el.tagName !== 'BUTTON') el.dataset.raTyped = el.value;
          done ? ok++ : missed.push(el);
        } else if (f.value !== undefined) {
          setValue(el, f.value);
          if (f.draft) trackDraft(el, f.q, f.value);
          ok++;
        }
      } catch (e) { missed.push(el); }
      await sleep(40);
    }
    (plan.missing || []).forEach(id => {
      const el = byId(id);
      if (!el) return;
      if (answered(el)) boxOf(el).style.outline = '';
      else missed.push(el);
    });
    missed.forEach(mark);
    return { ok, missed: missed.length };
  }

  // ---------------------------------------------------------------- main
  const WORKDAY = /myworkday(jobs)?\.com/.test(location.host);

  // Never on a sign-in or create-account page: those are Ryan's to fill.
  function signInPage() {
    return [...document.querySelectorAll('input[type="password"]')].some(visible);
  }

  function hasForm() {
    if (signInPage()) return false;
    if (WORKDAY) return /\/apply/i.test(location.pathname) &&
      [...document.querySelectorAll('input:not([type="hidden"]):not([type="search"]), textarea, button[aria-haspopup="listbox"]')]
        .some(el => !el.closest('#ra-panel') && (visible(el) || el.type === 'file'));
    return document.querySelectorAll('input[type="file"], input[type="email"], textarea, input[name*="name" i]').length >= 2;
  }

  async function run(force) {
    if (filled && !force) return;
    if (!hasForm()) return;
    filled = true;
    const fields = collect();
    say([`Found ${fields.length} fields. Asking the resume agent...`, 'Written answers can take up to a minute.'], '#2196f3');
    let plan;
    try {
      plan = await post('/plan', { fields });
    } catch (e) {
      say(['Not connected: is kitpilot running?', String(e.message || e)], '#f44336');
      filled = false;
      return;
    }
    if (!plan.ok) { say([plan.error || 'The agent had a problem.'], '#f44336'); return; }
    filledHere = true;
    const r = await apply(plan);
    const lines = [`${plan.job}`, `Filled ${r.ok} field(s).`];
    if (r.missed) lines.push(`${r.missed} need you (outlined in yellow).`);
    (plan.notes || []).forEach(n => lines.push(n));
    lines.push('Review everything, then click Submit.');
    say(lines, r.missed ? '#ffcc00' : '#4caf50', plan.update);
  }

  function watchDone() {
    const check = () => {
      if (reported) return;
      const t = document.body ? (document.body.innerText || document.body.textContent || '').slice(0, 20000) : '';
      if (provesSubmit(t, location.pathname, filledHere) && !hasForm()) {
        reported = true;
        post('/submitted', {}, 15000).then(() => say(['Submitted. Told the resume agent; its window says whether it was recorded.'], '#4caf50')).catch(() => {});
      }
    };
    check();
    new MutationObserver(check).observe(document.documentElement, { childList: true, subtree: true });
  }


  // ---------------------------------------------------------------- Handshake (job source, read-only)
  // Reads only pages Ryan has open: job cards in search results, and the job he clicks (its own "More" button is
  // pressed to show the full description). Kept in Tampermonkey storage until the agent's server is running.
  // Never saves, applies, messages, or follows anything on Handshake.
  const HSKEY = 'ra_handshake_queue';
  const clean1 = s => (s || '').replace(/\s+/g, ' ').trim();
  function hsQueue(items) {
    if (!items.length) return;
    const byId = {};
    (GM_getValue(HSKEY, []) || []).concat(items).forEach(it => { byId[it.id] = Object.assign(byId[it.id] || {}, it); });
    GM_setValue(HSKEY, Object.values(byId).slice(-400));
  }
  let hsLastFlush = 0;
  async function hsFlush(force) {
    const q = GM_getValue(HSKEY, []) || [];
    if (!q.length) return null;
    const wait = 4000 - (Date.now() - hsLastFlush);
    if (!force && wait > 0) { setTimeout(() => hsFlush(false), wait + 50); return null; }
    hsLastFlush = Date.now();
    try {
      const r = await post('/handshake', { items: q }, 20000);
      if (r && r.ok) {
        const left = (GM_getValue(HSKEY, []) || []).filter(x => !q.some(y => y.id === x.id && y.description === x.description));
        GM_setValue(HSKEY, left);
        return r;
      }
    } catch (e) { /* agent not running: keep them for later */ }
    return null;
  }
  function hsCards() {
    return [...document.querySelectorAll('[data-hook^="job-result-card |"]')].map(c => {
      const id = ((c.getAttribute('data-hook') || '').match(/(\d+)/) || [])[1];
      const L = c.innerText.split('\n').map(clean1).filter(x => x && x !== '∙' && x !== '·');
      const it = { id, company: L[0], title: L[1], pay: '', type: '', location: '', age: '' };
      const pt = L[2] || '';
      it.pay = (pt.match(/\$[^·∙]+/) || [''])[0].trim();
      const parts = pt.split(/[·∙]/).map(clean1);
      it.type = parts.find(x => /full-time|part-time|internship|fellowship|on campus|co-op|volunteer/i.test(x)) || parts.pop() || '';
      for (const x of L.slice(3)) {
        if (/collection$/i.test(x)) continue;
        const m = x.match(/^(.*?)\s*[·∙]\s*(\d+\s*\w+ ago|New)$/i);
        if (m) { it.location = it.location || m[1]; it.age = m[2]; continue; }
        if (/\bago$|^New$/i.test(x)) { it.age = x; continue; }
        if (!it.location) it.location = x;
      }
      return it;
    }).filter(x => x.id && x.company && x.title);
  }
  function hsJobId() {
    const m = location.pathname.match(/\/(?:jobs|job-search)\/(\d+)/);
    return m ? m[1] : '';
  }
  const hsDone = new Set();
  async function hsDetail() {
    const id = hsJobId();
    if (!id || hsDone.has(id)) return null;
    const root = document.querySelector('[data-hook="right-content"]') || document.querySelector('main');
    if (!root) return null;
    const titleA = root.querySelector('a[href*="/jobs/' + id + '"]');
    const lines0 = root.innerText.split('\n').map(clean1).filter(Boolean);
    if (!titleA && lines0.length < 5) return null;
    const head = [...root.querySelectorAll('h1,h2,h3,h4,div,span,p')].find(e => e.childElementCount === 0 && clean1(e.textContent) === 'Job description');
    if (!head) return null;
    let box = head.parentElement;
    for (let i = 0; i < 4 && box && box.textContent.length < 300; i++) box = box.parentElement;
    const more = box && [...box.querySelectorAll('button')].find(b => clean1(b.innerText) === 'More');
    if (more) { more.click(); await sleep(900); }
    hsDone.add(id);
    const L = root.innerText.split('\n').map(clean1).filter(Boolean);
    const it = { id, company: L[0], industry: L[1], title: titleA ? clean1(titleA.innerText) : L[2] };
    const posted = L.find(x => /^Posted /i.test(x)) || '';
    it.posted = posted.split(/[∙·]/)[0];
    it.deadline = (posted.match(/Apply by (.*)$/i) || [])[1] || '';
    const g0 = L.indexOf('At a glance'), d0 = L.indexOf('Job description');
    const glance = g0 >= 0 && d0 > g0 ? L.slice(g0 + 1, d0) : [];
    it.location = glance.find(x => /based in|^remote/i.test(x)) || '';
    it.pay = glance.find(x => /\$|^paid$|^unpaid$/i.test(x)) || '';
    it.type = glance.find(x => /full-time|part-time|internship|fellowship|on campus/i.test(x)) || '';
    it.workauth = glance.find(x => /authorization|sponsor|citizen/i.test(x)) || '';
    if (box) {
      let t = box.innerText.replace(/^\s*Job description\s*/i, '').replace(/\s*(Less|More)\s*$/i, '').trim();
      it.description = t;
    }
    const a0 = L.indexOf('Alumni at this employer');
    if (a0 >= 0) {
      const tail = L.slice(a0 + 1, a0 + 40), people = [];
      let cur = [];
      for (const x of tail) {
        if (x === 'Follow') { if (cur.length) people.push({ name: cur[0], title: cur[1] || '' }); cur = []; continue; }
        if (/^(Similar Jobs|About the employer|See all|View all)/i.test(x)) break;
        cur.push(x);
      }
      if (people.length) it.alumni = people.slice(0, 12);
    }
    return it.title && it.company ? it : null;
  }
  async function hsTick() {
    const items = hsCards();
    const d = await hsDetail();
    if (d) items.push(d);
    hsQueue(items);
    const r = await hsFlush(false);
    if (r && (r.new || r.described)) {
      say([`Saved to your resume agent: ${r.new} new job(s)` + (r.described ? `, ${r.described} description(s)` : ''), `${r.total} Handshake jobs saved`], '#4caf50');
      setTimeout(() => { if (panel) { panel.remove(); panel = null; } }, 4000);
    }
  }
  if (location.host === 'app.joinhandshake.com') {
    let key = '';
    setInterval(() => {
      const k = location.pathname + '|' + document.querySelectorAll('[data-hook^="job-result-card |"]').length;
      if (k !== key) { key = k; setTimeout(hsTick, 1200); }
    }, 1500);
    setInterval(() => hsFlush(false), 30000);
    return;
  }
  hsFlush(true);  // on application pages too: hand over Handshake jobs seen while the agent wasn't running

  // Lever/Ashby job pages: go to the application form.
  if (/jobs\.lever\.co\/[^/]+\/[0-9a-f-]{36}\/?$/.test(location.href)) { location.href = location.href.replace(/\/?$/, '/apply'); return; }
  if (/jobs\.ashbyhq\.com\/[^/]+\/[0-9a-f-]{36}\/?$/.test(location.href)) { location.href = location.href.replace(/\/?$/, '/application'); return; }

  watchDone();
  // Workday: one page per step ("My Information", "My Experience", questions...). Fill each new step when it appears;
  // Ryan clicks "Save and Continue" (and signs in) himself.
  if (WORKDAY) {
    let step = '';
    setInterval(() => {
      const a = document.querySelector('[data-automation-id="progressBarActiveStep"]');
      const now = (a ? clean(a.innerText) : '') + '|' + location.pathname;
      if (now !== step && hasForm()) { step = now; filled = false; setTimeout(() => run(false), 1200); }
    }, 1500);
    return;
  }
  let tries = 0;
  const timer = setInterval(() => { tries++; if (hasForm()) { clearInterval(timer); setTimeout(() => run(false), 800); } if (tries > 40) clearInterval(timer); }, 500);
})();
