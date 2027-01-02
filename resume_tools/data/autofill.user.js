// ==UserScript==
// @name         Resume Agent autofill
// @namespace    resume-agent
// @version      3.0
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
  let filled = false, filledHere = false, busy = false, panel = null, reported = false, raN = 0;  // raN: field ids stay unique across Workday steps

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
  function say(lines, color, update, need) {
    if (!panel) {
      panel = document.createElement('div');
      panel.id = 'ra-panel';
      panel.style.cssText = 'position:fixed;right:16px;bottom:16px;z-index:2147483647;max-width:360px;font:13px/1.4 system-ui,sans-serif;' +
        'max-height:70vh;overflow:auto;background:#111;color:#fff;padding:10px 12px;border-radius:8px;box-shadow:0 4px 16px rgba(0,0,0,.35)';
      document.body.appendChild(panel);
    }
    panel.style.borderLeft = '4px solid ' + (color || '#4caf50');
    const hs = location.host === 'app.joinhandshake.com';
    panel.innerHTML = '<b>Resume agent</b><br>' + lines.map(l => String(l).replace(/</g, '&lt;')).join('<br>') +
      (hs ? '' : '<br><button id="ra-fill" style="margin-top:6px">Fill again</button>') + ' <button id="ra-hide">Hide</button>';
    // One line per field that needs him; a click goes to it.
    const first = panel.querySelector('#ra-fill, #ra-hide');
    (need || []).forEach(n => {
      const go = document.createElement('button');
      go.type = 'button';
      go.className = 'ra-need';
      go.textContent = n.label.length > 60 ? n.label.slice(0, 57) + '...' : n.label;
      go.style.cssText = 'display:block;width:100%;text-align:left;margin-top:4px';
      go.onclick = () => visibleBox(n.el).scrollIntoView({ block: 'center' });
      panel.insertBefore(go, first);
    });
    if (update) {
      const row = document.createElement('div');
      row.innerHTML = 'A newer version is ready: <button id="ra-update">install</button>';
      panel.appendChild(row);
      // Tampermonkey shows its install page for a link that ends in .user.js
      row.querySelector('#ra-update').onclick = () => window.open(BASE + '/resume-agent.user.js', '_blank');
    }
    if (!hs) panel.querySelector('#ra-fill').onclick = () => { filled = false; run(true); };
    panel.querySelector('#ra-hide').onclick = () => { panel.remove(); panel = null; };
    panel.querySelectorAll('button').forEach(dress);
  }

  // A site's style sheet can turn every button dark or see-through with !important; only an inline important beats it.
  function dress(button) {
    Object.assign(button.style, { padding: '2px 6px', cursor: 'pointer', borderRadius: '4px', font: 'inherit' });
    [['color', button.className === 'ra-need' ? '#ffcc00' : '#fff'], ['background', '#222'], ['border', '1px solid #555']]
      .forEach(([name, value]) => button.style.setProperty(name, value, 'important'));
  }

  // ---------------------------------------------------------------- reading the form
  const visible = el => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length) || el.type === 'file';
  const clean = s => (s || '').replace(/\s+/g, ' ').replace(/[*✱]/g, '').trim();

  const labelOf = el => clean(rawLabelOf(el));

  // The elements that name a field on screen; none when its name is only an attribute.
  function labelNodes(el) {
    if (el.labels && el.labels.length) {
      // Lever wraps the question and its field in one label: the whole text would take a dropdown's options with it.
      return [el.labels[0].querySelector('.application-label') || el.labels[0]];
    }
    const by = el.getAttribute('aria-labelledby');
    if (by) {
      const named = by.split(/\s+/).map(id => document.getElementById(id)).filter(Boolean);
      if (clean(named.map(n => n.innerText).join(' '))) return named;
    }
    if (el.getAttribute('aria-label')) return [];
    let node = el.parentElement;
    for (let i = 0; node && i < 6; i++, node = node.parentElement) {
      const l = node.querySelector('label, legend, [class*="label"], [class*="Label"], .application-label, h3, h4');
      if (l && clean(l.innerText) && !l.contains(el)) return [l];
    }
    return [];
  }

  // The label as the page shows it, star included.
  function rawLabelOf(el) {
    const nodes = labelNodes(el);
    if (nodes.length) return nodes.map(n => n.innerText).join(' ');
    return el.getAttribute('aria-label') || el.placeholder || el.name || '';
  }

  // Whether a label says its field is required in a way its text doesn't show: a class, a mark drawn by the style
  // sheet (Ashby), or words only a screen reader is given.
  function showsRequired(label) {
    return [label, ...label.querySelectorAll('*')].some(n => {
      if (n !== label && (!n.getClientRects().length || n.matches('input, select, textarea, option'))) return false;
      return requiredClass(n.getAttribute('class')) ||
        ['::before', '::after'].some(p => drawnMark(getComputedStyle(n, p).content)) ||
        saysRequired(n.getAttribute('aria-label')) || saysRequired(n.getAttribute('title')) ||
        (!n.firstElementChild && saysRequired(n.textContent));
    });
  }

  function requiredOf(el, rawLabel, nodes) {
    return !!(el.required || el.getAttribute('aria-required') === 'true' || starred(rawLabel) ||
      el.closest('[class*="required"], [role="group"][aria-required="true"], [role="radiogroup"][aria-required="true"], fieldset[aria-required="true"]') ||
      (nodes || labelNodes(el)).some(showsRequired));
  }

  const isReactSelect = el => /select__input|react-select/.test(el.className + ' ' + (el.id || ''));
  const isLeverPlace = el => el.matches('input.location-input, input[data-qa="location-input"]');  // no role on it
  const isCombo = el => el.getAttribute('role') === 'combobox' || isReactSelect(el) || isLeverPlace(el);

  // Lever's university question: a library (select2) hides the real list from screen readers behind a search box of
  // its own. It is still what the form sends, so it is a field, unlike whatever else is marked hidden.
  const isSchoolList = el => el.matches('.application-university select') &&
    [...el.parentElement.querySelectorAll('.select2-container')].some(visible);

  // The headings of the blocks around a field ("Work Experience 1"): its own label doesn't say whose details it asks.
  // A heading that is the field's label is the question itself, not a block.
  function sectionsOf(el, label) {
    const found = [];
    for (let n = el.parentElement; n; n = n.parentElement) {
      let head = '';
      if (n.matches('[role="group"], [role="region"]')) {
        const by = (n.getAttribute('aria-labelledby') || '').split(/\s+/).map(id => document.getElementById(id)).filter(Boolean);
        head = clean(by.map(h => h.innerText).join(' ')) || clean(n.getAttribute('aria-label'));
      }
      if (!head && n.tagName === 'FIELDSET') head = clean(n.querySelector(':scope > legend')?.innerText);
      // Ashby's education block has no group role: its heading is the text beside the "Delete" button.
      if (!head && n.matches('.ashby-application-form-input-education-entry'))
        head = clean(n.querySelector('.ashby-application-form-input-education-entry-header span')?.innerText);
      if (head && head !== label) found.push(head);
    }
    return found;
  }

  function collect() {
    const fields = [], seenGroups = new Set(), seenButtons = new Set();
    const tag = el => { if (!el.dataset.raId) el.dataset.raId = 'f' + (raN++); return el.dataset.raId; };
    const add = (el, field) => fields.push({ ...field, sections: sectionsOf(el, field.label) });
    const controls = document.querySelectorAll('input, textarea, select');
    for (const el of controls) {
      const type = (el.type || el.tagName).toLowerCase();
      if (['hidden', 'submit', 'button', 'image', 'reset', 'search'].includes(type)) continue;
      const school = isSchoolList(el);  // hidden itself, but not if a block around it is
      if (el.closest('#ra-panel') || (school ? el.parentElement : el).closest('[aria-hidden="true"]') && type !== 'file') continue;
      // Ashby's "Autofill from resume" box would fill in fields itself, over the script's: it is not the Resume field.
      if (type === 'file' && el.closest('.ashby-application-form-autofill-input-root')) continue;
      // Ashby keeps a checkbox of its own beside a pair of Yes/No buttons: the buttons are the field.
      if (type === 'checkbox' && el.tabIndex === -1 && yesNo(el.parentElement).length === 2) continue;
      if (!visible(el) && type !== 'file') continue;
      if (type === 'radio' || type === 'checkbox') {
        // Ashby names each checkbox after its own option: there the fieldset is the group, not the name.
        const set = type === 'checkbox' ? el.closest('fieldset.ashby-application-form-input-checkbox-group') : null;
        const title = set && set.querySelector('.ashby-application-form-question-title');
        const group = set ? set.querySelectorAll('input[type="checkbox"]')
          : el.name ? document.querySelectorAll(`input[name="${CSS.escape(el.name)}"]`) : [el];
        if (type === 'checkbox' && group.length <= 1) {
          // The question around a lone box: a box that only says "Acknowledge" is ticked by what that asks.
          const asked = title || el.closest('.application-question')?.querySelector('.application-label');
          const q = asked && !labelNodes(el).includes(asked) ? clean(asked.innerText) : '';
          add(el, { id: tag(el), label: labelOf(el), type: 'checkbox', q,
            required: requiredOf(el, rawLabelOf(el)) || !!title && requiredOf(el, title.innerText, [title]) });
          continue;
        }
        if (seenGroups.has(set || el.name)) continue;
        seenGroups.add(set || el.name);
        // The question: Ashby's title, else the nearest ancestor holding the whole group, then its legend/label that
        // isn't an option's.
        let box = title ? set : el.parentElement;
        while (box && ![...group].every(g => box.contains(g))) box = box.parentElement;
        let asked = title ? [title] : [];
        if (title) { box.dataset.raQ = clean(title.innerText); box.dataset.raQRaw = title.innerText; }
        for (let i = 0; !title && box && i < 3; i++) {
          const cand = [...box.querySelectorAll('legend, label, [class*="label"], [class*="question"], h3, h4, p')]
            .find(l => ![...group].some(g => l.contains(g) || (g.labels && [...g.labels].includes(l))) && clean(l.innerText));
          if (cand) {
            box.dataset.raQ = clean(cand.innerText); box.dataset.raQRaw = cand.innerText;
            asked = [cand];
            break;
          }
          box = box.parentElement;
        }
        const q = (box && box.dataset.raQ) || labelOf(el) || el.name;
        // The star is looked for on the question only: a labelled input's own label is an option.
        const rawQ = box && box.dataset.raQ ? box.dataset.raQRaw : el.labels && el.labels.length ? '' : rawLabelOf(el);
        const opts = [...group].map(g => clean(g.labels && g.labels[0] ? g.labels[0].innerText : g.value));
        const gid = tag(el);
        [...group].forEach(g => g.dataset.raGroup = gid);
        add(el, { id: gid, label: q, type: type === 'radio' ? 'radio' : 'checkboxes', options: opts, required: requiredOf(el, rawQ, asked) });
        continue;
      }
      const label = labelOf(el), raw = rawLabelOf(el), name = el.id || el.name || '';
      // As a combobox the server sends the saved school and not a guess from the list, which only an exact name takes.
      if (school || isCombo(el)) {
        add(el, { id: tag(el), label, type: 'combobox', name, required: requiredOf(el, raw) });
        continue;
      }
      if (el.tagName === 'SELECT') {
        add(el, { id: tag(el), label, type: 'select', name, options: [...el.options].map(o => clean(o.text)), required: requiredOf(el, raw) });
        continue;
      }
      if (type === 'file') {
        const group = el.closest('[role="group"][aria-labelledby]');
        // Lever's custom uploads have no group: the question's own label names them.
        const lever = group ? null : el.closest('.application-question')?.querySelector('.application-label');
        const heading = group ? group.getAttribute('aria-labelledby').split(/\s+/).map(id => document.getElementById(id))
          .filter(Boolean).map(n => n.innerText).join(' ') : lever ? lever.innerText : '';
        add(el, { id: tag(el), label: clean(uploadLabel(raw, heading, name)), type: 'file', name,
          required: requiredOf(el, raw) || starred(heading) || !!(lever && showsRequired(lever)) ||
            !!(group && group.getAttribute('aria-required') === 'true') });
        continue;
      }
      add(el, { id: tag(el), label, type: type === 'textarea' ? 'textarea' : 'text', name, required: requiredOf(el, raw) });
    }
    // Workday "Select One" dropdowns (buttons that open a listbox); skip the ones already answered
    document.querySelectorAll('button[aria-haspopup="listbox"]').forEach(b => {
      if (b.closest('#ra-panel') || !visible(b)) return;
      if (clean(b.innerText) && !/^select one$/i.test(clean(b.innerText))) return;
      const label = clean(labelOf(b).replace(/select one/ig, ''));
      const raw = rawLabelOf(b).replace(/select one/ig, '');
      const said = /\brequired$/i.test(b.getAttribute('aria-label') || '');  // Workday says it on the button
      add(b, { id: tag(b), label, type: 'listbox', required: said || requiredOf(b, raw) });
    });
    // Ashby-style Yes/No button groups. The outermost box that holds one pair is the field.
    document.querySelectorAll('fieldset, [class*="_yesno"], [class*="field"]').forEach(box => {
      const btns = yesNo(box);
      if (btns.length !== 2 || seenButtons.has(btns[0])) return;
      seenButtons.add(btns[0]);
      const lab = box.querySelector('label, legend, [class*="label"]');
      add(box, { id: tag(box), label: lab ? clean(lab.innerText) : '', type: 'buttons', options: btns.map(b => clean(b.innerText)),
        required: requiredOf(box, lab ? lab.innerText : '', lab ? [lab] : []) });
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
    // Ashby's calendar ignores the blur and stays over the next questions. Only there: Escape can close a dialog.
    if (el.closest('.react-datepicker__input-container')) {
      el.dispatchEvent(new KeyboardEvent('keydown', { bubbles: true, key: 'Escape' }));
    }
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
  // A phone's country list adds the dialing code to each name: "United States +1".
  const optionWords = s => words((s || '').replace(/\s*\+\d[\d\s()-]*$/, ''));
  // "I don't wish to answer", "Prefer not to say"...: the server writes its own list of wordings in here.
  const DECLINE_RE = new RegExp('__DECLINE__');
  const declines = s => DECLINE_RE.test(words(s));
  // The exact option, or the only one that declines when the answer does, or that starts with these whole words.
  // Anything looser can pick the wrong answer.
  function bestOption(opts, text) {
    const want = words(text);
    if (!want) return undefined;
    const exact = opts.find(o => optionWords(o.innerText) === want);
    if (exact) return exact;
    if (declines(want)) {
      const no = opts.filter(o => declines(o.innerText));
      return no.length === 1 ? no[0] : undefined;
    }
    const starts = opts.filter(o => words(o.innerText).startsWith(want + ' '));
    return starts.length === 1 ? starts[0] : undefined;
  }
  // What to type into a search box, one after another, until a clear match turns up. A school list may write the
  // campus with " - " where the saved name has a comma, or find it only by its last part.
  function searchTerms(kind, text) {
    if (kind === 'location') return [...new Set([text.split(',')[0].trim(), text])];
    // Typing a way of declining filters out the form's own wording: the empty box lists them all.
    if (kind !== 'school') return declines(text) ? [text, ''] : [text];
    const parts = text.split(/,|\s[-–—]\s/).map(p => p.trim()).filter(Boolean);
    return [...new Set([text, text.replace(/\s*,\s*/g, ' - '), parts[parts.length - 1]])];
  }
  // A town's suggestion counts only with the saved state, by name or code, and in this country when it names one.
  function samePlace(option, text, code) {
    if (words(option) === words(text)) return true;
    const [town, state] = text.split(',').map(words), got = (option || '').split(',').map(words);
    if (!code || got[0] !== town || (got[1] !== state && got[1] !== words(code))) return false;
    return got.length === 2 || (got.length === 3 && /^(united states( of america)?|usa?)$/.test(got[2]));
  }
  // The option to take, or none. A school must be the saved name itself: "Berkeley College" is another school.
  function pickOption(opts, text, kind, code) {
    if (kind === 'school') return opts.find(o => words(o.innerText) === words(text));
    if (kind !== 'location') return bestOption(opts, text);
    const hits = opts.filter(o => samePlace(o.innerText, text, code));
    return hits.length === 1 ? hits[0] : undefined;
  }
  // Required: a star at either end of the label, or "(required)" at its end.
  const starred = rawLabel => /^[*✱]|[*✱]$|\(required\)$/i.test((rawLabel || '').replace(/\s+/g, ' ').trim());
  // A class that marks a required field ("required", Ashby's "_required_ab12"), a mark the style sheet draws beside a
  // label, and a word only a screen reader gets.
  const requiredClass = cls => String(cls || '').split(/\s+/)
    .some(c => /(^|[-_])(is-?)?required($|[-_])/i.test(c) && !/(not|non)[-_]?required/i.test(c));
  const drawnMark = content => /^["']\s*(\*|✱|\(?required\)?)\s*["']$/i.test(content || '');
  const saysRequired = text => /^\s*[(*]?\s*required\s*\)?\s*$/i.test(text || '');
  // Whether a choice is still unanswered. Anything already chosen (by Ryan, the page, or an earlier fill) stays.
  function choiceOpen(type, s) {
    // Ashby's education dates open on "Month..." and "Year...": with the dots, those are not answers.
    if (type === 'select') return !s.value || /^\s*(month|year)\s*(\.\.\.|…)\s*$/i.test(s.text || '') ||
      /^(|(please )?(select|choose)( one| an option)?)$/.test(words(s.text));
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

  // The options of this button's own list: the list it names, else those its click brought up, nearest the button first.
  // A list that was already open belongs to something else.
  function listboxOptions(el, before) {
    const id = el.getAttribute('aria-controls') || el.getAttribute('aria-owns');
    const named = id && document.getElementById(id);
    if (named) return [...named.querySelectorAll('[role="option"]')].filter(visible);
    const fresh = [...document.querySelectorAll('[role="option"]')].filter(o => visible(o) && !before.has(o));
    for (let node = el.parentElement, i = 0; node && i < 4; i++, node = node.parentElement) {
      const near = fresh.filter(o => node.contains(o));
      if (near.length) return near;
    }
    return fresh;
  }

  // Which choice holds the graduation month ("May - August 2027"): the server decides, and says why when none does.
  async function graduation(opts, notes, q) {
    const names = opts.map(o => o.innerText);
    let r;
    try { r = await post('/choose', { options: names }, 10000); } catch (e) { return null; }
    if (r.note) notes.push(`${(q || '').slice(0, 70)}: ${r.note}`);
    return opts.find(o => o.isConnected && o.innerText === r.pick) || null;
  }

  async function pickListbox(el, f, notes) {
    const before = new Set([...document.querySelectorAll('[role="option"]')].filter(visible));
    el.click();
    for (let i = 0; i < 12; i++) {
      await sleep(250);
      const opts = listboxOptions(el, before);
      if (opts.length) {
        const pick = (f.kind === 'grad' && await graduation(opts, notes, f.q)) || bestOption(opts, f.type_text);
        if (pick) { pick.click(); return true; }
        el.dispatchEvent(new KeyboardEvent('keydown', { bubbles: true, key: 'Escape' }));
        return false;
      }
    }
    return false;
  }

  // Custom dropdowns. A choice counts only when the page itself shows it was taken; text merely typed into the box
  // looks chosen and is not, so it is cleared again and the field is left for him.
  const OPTIONS = '[role="option"], .select__option, .dropdown-location';
  const controlOf = el => el.closest('[class*="__control"], [class*="-control"]');

  // The list that belongs to this field: the one it names, else the nearest one before another field's box.
  function menuOf(el) {
    const id = el.getAttribute('aria-controls') || el.getAttribute('aria-owns');
    const named = id && document.getElementById(id);
    if (named) return named;
    for (let node = el.parentElement, i = 0; node && i < 4; i++, node = node.parentElement) {
      if (node.querySelectorAll('[role="combobox"]').length > 1) break;
      const list = node.querySelector('[role="listbox"], .select__menu, .dropdown-results');
      if (list) return list;
    }
    return null;
  }

  // `before` holds the options that were on the page already, for a list that sits somewhere else on it.
  function optionsOf(el, before) {
    const menu = menuOf(el);
    const found = menu ? [...menu.querySelectorAll(OPTIONS)]
      : [...document.querySelectorAll(OPTIONS)].filter(o => !before.has(o) && !o.closest('.iti'));  // .iti: phone codes
    return found.filter(visible);
  }

  const around = el => { const m = menuOf(el); return m && (m.closest('.select__menu, .dropdown-container') || m); };
  function loading(el) {
    const box = around(el);
    return !!box && [...box.querySelectorAll('[class*="loading"], [data-loading]')].some(visible);
  }
  const saysNone = el => { const box = around(el); return !!box && /no (options|results|matches|location)/i.test(box.innerText); };

  // Waits for this field's suggestions and returns the one `choose` takes. A list that has held still for `patience`
  // looks without a match is the answer; an empty one that does not say so may not have arrived yet.
  async function suggestion(el, choose, before, patience) {
    let last = null, same = 0;
    for (let i = 0; i < 40; i++) {  // six seconds: a town's list comes from a server
      await sleep(150);
      if (loading(el)) { same = 0; continue; }
      const opts = optionsOf(el, before), now = opts.map(o => o.innerText).join('\n');
      same = now === last ? same + 1 : 0;
      last = now;
      if (!same) continue;
      const pick = choose(opts);
      if (pick) return pick;
      if (same >= patience && (opts.length || saysNone(el))) return null;
    }
    return null;
  }

  // Greenhouse's menu opens when the mouse button comes up on the box, and a second time closes it again. Other
  // sites' boxes open as the button goes down, or once something is typed.
  function openMenu(el) {
    el.focus();
    if (!isReactSelect(el)) el.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }));
    else if (el.getAttribute('aria-expanded') !== 'true')
      (controlOf(el) || el).dispatchEvent(new MouseEvent('mouseup', { bubbles: true, button: 0 }));
  }

  // Like typing: no made-up blur or change, which some boxes take as leaving them.
  function typeInto(el, text) {
    el.focus();
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(el, text);
    el.dispatchEvent(new Event('input', { bubbles: true }));
    // Lever searches on a key press, not on the input event.
    if (text && !isReactSelect(el)) el.dispatchEvent(new KeyboardEvent('keydown', { bubbles: true, key: text.slice(-1) }));
  }

  // Greenhouse's phone country shows only "+1" once chosen, which two countries share: its flag says which one.
  const flagOf = node => { const f = node.querySelector('.iti__flag'); return f ? f.className : ''; };

  // Whether the page holds the choice, read from where this kind of dropdown keeps it.
  function holds(el, text, flag, before) {
    if (isReactSelect(el)) {
      const box = controlOf(el) || el.parentElement;
      return [...box.querySelectorAll('[class*="single-value"], [class*="singleValue"], [class*="multiValue"], [class*="multi-value__label"]')]
        .some(v => flag ? flagOf(v) === flag : words(v.textContent) === words(text) || optionWords(v.textContent) === optionWords(text));
    }
    if (isLeverPlace(el)) {
      const chosen = (el.closest('.application-field') || el.parentElement).querySelector('input[type="hidden"]');
      if (chosen) return !!chosen.value && words(el.value) === words(text);
    }
    return words(el.value) === words(text) && el.getAttribute('aria-expanded') !== 'true' && !optionsOf(el, before).length;
  }

  async function chooseIn(el, f, notes) {
    const text = f.type_text, before = new Set(document.querySelectorAll(OPTIONS));
    const take = async option => {
      const name = option.innerText, flag = flagOf(option);
      option.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true }));
      if (option.isConnected) option.click();
      for (let i = 0; i < 10; i++, await sleep(100)) if (holds(el, name, flag, before)) return true;
      return false;
    };
    let pick = null;
    openMenu(el);
    // Most lists are complete as soon as they open: an entry that is exactly the answer needs no typing.
    let listed = false;
    if (f.kind === 'grad') {  // a graduation list is read whole: typing "May 2027" would hide "Spring 2027"
      const any = opts => opts.length ? opts : null;
      let all = await suggestion(el, any, before, 1);
      if (!all) {  // a list that shows nothing until typed in: the year alone keeps every way of writing the date
        openMenu(el);
        typeInto(el, (text.match(/\d{4}/) || [text])[0]);
        all = await suggestion(el, any, before, 6);
      }
      listed = !!all;
      if (all) pick = await graduation(all, notes, f.q);
    } else if (isReactSelect(el) && f.kind !== 'location') {
      pick = await suggestion(el, opts => declines(text) ? bestOption(opts, text) : opts.find(o => optionWords(o.innerText) === words(text)), before, 1);
    }
    for (const term of pick || listed ? [] : searchTerms(f.kind, text)) {
      openMenu(el);
      typeInto(el, term);
      pick = await suggestion(el, opts => pickOption(opts, text, f.kind, f.state), before, 6);
      if (pick) break;
    }
    if (pick && await take(pick)) { el.blur(); return true; }
    typeInto(el, '');
    el.blur();  // closes the menu
    return false;
  }

  // The saved school's own entry in the hidden list, and only that: "Berkeley College" is another school. The search
  // box redraws from the list's change event; one that doesn't show the name has not taken it.
  function pickSchool(el, text) {
    const o = [...el.options].find(o => words(o.text) === words(text));
    if (!o) return false;
    setValue(el, o.value);
    const shown = el.parentElement.querySelector('.select2-selection__rendered');
    if (shown && words(shown.textContent) === words(o.text)) return true;
    setValue(el, '');
    return false;
  }

  // react-select's input sits in a box a few pixels wide: an outline goes around the whole control.
  const boxOf = el => el.dataset.raGroup !== undefined ? groupBox(el)
    : el.closest('.select__control') || el.closest('.field, .application-question, fieldset, div') || el;
  // The box around every option of a radio or checkbox group, not only the first: with the question, when the
  // question's own box holds no other field.
  function groupBox(el) {
    const group = [...document.querySelectorAll(`[data-ra-group="${el.dataset.raGroup}"]`)];
    let all = el.parentElement;
    while (all.parentElement && !group.every(g => all.contains(g))) all = all.parentElement;
    const asked = all.closest('.field, .application-question, fieldset');
    const alone = asked && [...asked.querySelectorAll('input, select, textarea')].every(i => i.type === 'hidden' || group.includes(i));
    return alone ? asked : all;
  }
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
    if (el.getAttribute('role') === 'combobox' || isReactSelect(el)) {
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

  // An upload's own input, and often the box around it, take no room: go out to one that can be seen.
  function visibleBox(el) {
    let box = boxOf(el);
    for (let r = box.getBoundingClientRect(); box.parentElement && (r.width < 40 || r.height < 10); r = box.getBoundingClientRect())
      box = box.parentElement;
    return box;
  }

  function mark(el) {
    const box = visibleBox(el);
    // "important": Greenhouse's style sheet says `outline: 0px !important` for its dropdowns' box.
    box.style.setProperty('outline', '3px solid #ffcc00', 'important');
    box.style.setProperty('outline-offset', '2px', 'important');
    box.dataset.raMarked = '1';
  }

  const byId = id => document.querySelector(`[data-ra-id="${id}"]`);
  // Whether the page still has what was put there. Some uploads empty their input once they have taken the file.
  const holding = el => (el.type === 'file' && !!el.dataset.raFile) || answered(el);

  // What the page holds now, after every fill: the fields the script filled that still have their answer, and those
  // that need him (required and empty, or wanted by the agent and not filled). Outlines exactly the second.
  function tally(missed) {
    const fields = collect(), labels = new Map(), need = new Set(missed.filter(el => el.isConnected));
    fields.forEach(f => {
      const el = byId(f.id);
      if (!el) return;
      labels.set(el, f.label);
      if (f.required) need.add(el);
    });
    document.querySelectorAll('[data-ra-marked]').forEach(box => {
      box.style.removeProperty('outline');
      box.style.removeProperty('outline-offset');
      delete box.dataset.raMarked;
    });
    const open = [...need].filter(el => !holding(el))
      .sort((a, b) => a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1);
    open.forEach(mark);
    const filled = [...document.querySelectorAll('[data-ra-filled]')].filter(holding).length;
    return { filled, need: open.map(el => ({ el, label: labels.get(el) || labelOf(el) || 'A field without a name' })) };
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

  // What Ryan typed or chose himself, so the board can offer to keep it for later forms. Sent to this PC only, when he
  // clicks Submit or the next step. Private numbers, birth dates and signatures never leave the page.
  const PRIVATE_RE = new RegExp('__PRIVATE__');
  const put = new Map(), asked = new Map();  // field id -> what it held without him; field id -> the field as collect() read it
  const pressed = new Map();  // a pair of Yes/No buttons -> the one clicked last: not every page shows it
  function valueOf(el) {
    if (!answered(el) && !pressed.has(el)) return '';
    const type = (el.type || '').toLowerCase();
    if (el.dataset.raGroup !== undefined)
      return [...document.querySelectorAll(`[data-ra-group="${el.dataset.raGroup}"]`)].filter(g => g.checked)
        .map(g => clean(g.labels && g.labels[0] ? g.labels[0].innerText : g.value)).join('; ');
    if (type === 'checkbox' || type === 'radio' || type === 'file' || type === 'password') return '';
    if (el.tagName === 'SELECT') return clean(el.options[el.selectedIndex].text);
    if (el.tagName === 'BUTTON') return clean(el.innerText);
    if (isCombo(el)) {
      const box = el.closest('[class*="__control"], [class*="-control"]') || el.parentElement;
      const shown = box ? [...box.querySelectorAll('[class*="single-value"], [class*="singleValue"], [class*="multi-value__label"], [class*="multiValueLabel"]')] : [];
      return shown.length ? shown.map(v => clean(v.textContent)).join('; ') : clean(el.value);
    }
    if (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA') return clean(el.value);
    const on = yesNo(el).find(b => b.getAttribute('aria-pressed') === 'true' || b.getAttribute('aria-checked') === 'true' ||
      /(?<!un)selected|(?<!in)active/i.test(String(b.className)));
    return on ? clean(on.innerText) : pressed.get(el) || '';
  }
  // Fields seen for the first time: what they hold already is the page's or from before the script.
  function meet(fields) {
    fields.forEach(f => {
      if (asked.has(f.id)) return;
      asked.set(f.id, f);
      const el = byId(f.id), v = el && valueOf(el);
      if (v) put.set(f.id, v);
    });
  }
  function sendTyped() {
    if (!filledHere) return;
    collect().forEach(f => { if (!asked.has(f.id)) asked.set(f.id, f); });
    const items = [];
    asked.forEach((f, id) => {
      const el = byId(id);
      if (!el || f.type === 'file' || f.type === 'checkbox' || PRIVATE_RE.test((f.label || '').toLowerCase()) || drafts.some(d => d.el === el)) return;
      // Lever's signature box is labelled only "Name": its own name says what it is (an id hides it from f.name).
      if (/signature/i.test(`${f.name || ''} ${el.name || ''}`)) return;
      const value = valueOf(el);
      if (value && value !== put.get(id)) items.push({ label: f.label, name: f.name || '', type: f.type, options: f.options || [], sections: f.sections || [], value });
    });
    if (items.length) post('/typed', { items }, 10000).catch(() => {});
  }
  document.addEventListener('click', e => {
    const b = e.target && e.target.closest && e.target.closest('button, input[type="submit"]');
    if (!b || b.closest('#ra-panel')) return;
    if (/^(yes|no)$/i.test(clean(b.innerText))) {
      const box = b.closest('[data-ra-id]');
      if (box && e.isTrusted) pressed.set(box, clean(b.innerText));
    } else if (/submit|apply|continue|next|send/i.test(b.innerText || b.value || '')) sendTyped();
  }, true);
  document.addEventListener('submit', sendTyped, true);

  async function apply(plan) {
    let chosen = 0, missed = [], notes = [];
    for (const f of plan.fills) {
      const el = byId(f.id);
      if (!el) continue;
      const done = () => { el.dataset.raFilled = '1'; put.set(f.id, valueOf(el)); };
      try {
        // A file Ryan chose, or a box he unticked after the script ticked it, is his answer too.
        const his = f.file ? el.files && el.files.length && stamp(el.files[0]) !== el.dataset.raFile
          : answered(el) || (f.check && el.dataset.raTicked);
        if (his) {
          if (f.draft) trackDraft(el, f.q, f.value);
          continue;
        }
        if (f.file) {
          const data = f.file === 'resume' ? plan.resume : plan.cover;
          if (data) { attach(el, data); done(); } else missed.push(el);
        } else if (f.check) {
          el.click();
          if (el.checked) el.dataset.raTicked = '1';
          done();
        } else if (f.option !== undefined) {
          if (el.tagName === 'SELECT') {
            const o = [...el.options].find(o => clean(o.text) === f.option);
            if (o) { setValue(el, o.value); done(); } else missed.push(el);
          } else if (el.dataset.raGroup !== undefined || el.type === 'radio' || el.type === 'checkbox') {
            const group = document.querySelectorAll(`[data-ra-group="${f.id}"]`);
            const g = [...group].find(x => clean(x.labels && x.labels[0] ? x.labels[0].innerText : x.value) === f.option);
            if (g) { g.click(); done(); } else missed.push(el);
          } else {
            const b = [...el.querySelectorAll('button')].find(x => clean(x.innerText) === f.option);
            if (b) { b.click(); el.dataset.raClicked = '1'; done(); } else missed.push(el);
          }
        } else if (f.type_text !== undefined) {
          const took = el.tagName === 'BUTTON' ? await pickListbox(el, f, notes)
            : el.tagName === 'SELECT' ? pickSchool(el, f.type_text) : await chooseIn(el, f, notes);
          // Should a box keep our text anyway, it is not an answer: the next fill tries again and outlines it.
          if (!took && el.tagName !== 'BUTTON') el.dataset.raTyped = el.value;
          if (took) { chosen++; done(); } else missed.push(el);
        } else if (f.value !== undefined) {
          setValue(el, f.value);
          if (f.draft) trackDraft(el, f.q, f.value);
          done();
        }
      } catch (e) { missed.push(el); }
      await sleep(40);
    }
    (plan.missing || []).forEach(id => { const el = byId(id); if (el) missed.push(el); });
    return { chosen, notes, missed };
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
    if (busy || (filled && !force)) return;  // two fills at once would fight over the dropdowns
    if (!hasForm()) return;
    filled = busy = true;
    try { await fill(); } finally { busy = false; }
  }

  // Some questions appear only once a dropdown is answered ("Race" after "Hispanic or Latino?"): ask about those too.
  async function fillRevealed(fields, r, notes) {
    const known = new Set(fields.map(f => f.id));
    for (let round = 0; round < 2 && r.chosen; round++) {
      await sleep(300);
      const more = collect().filter(f => !known.has(f.id) && f.type !== 'file');
      if (!more.length) return;
      meet(more);
      more.forEach(f => known.add(f.id));
      let plan;
      try { plan = await post('/plan', { fields: more, more: true }); } catch (e) { return; }
      if (!plan.ok) return;
      const next = await apply(plan);
      r.missed.push(...next.missed);
      r.chosen = next.chosen;
      notes.push(...(plan.notes || []), ...next.notes);
    }
  }

  async function fill() {
    const fields = collect();
    meet(fields);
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
    const r = await apply(plan), notes = [...(plan.notes || []), ...r.notes];
    await fillRevealed(fields, r, notes);
    const { filled: held, need } = tally(r.missed), count = need.length;
    const lines = [`${plan.job}`, `Filled ${held} field${held === 1 ? '' : 's'}.` +
      (count ? ` ${count} need${count === 1 ? 's' : ''} you (outlined in yellow).` : '')];
    notes.forEach(n => lines.push(n));
    lines.push('Review everything, then click Submit.');
    say(lines, count ? '#ffcc00' : '#4caf50', plan.update, need);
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
      // Not while a fill is running: the step would count as seen and never be filled.
      if (!busy && now !== step && hasForm()) { step = now; filled = false; setTimeout(() => run(false), 1200); }
    }, 1500);
    return;
  }
  let tries = 0;
  const timer = setInterval(() => { tries++; if (hasForm()) { clearInterval(timer); setTimeout(() => run(false), 800); } if (tries > 40) clearInterval(timer); }, 500);
})();
