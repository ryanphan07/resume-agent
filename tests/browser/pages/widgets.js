// The behaviour of the invented application pages: what a page "knows" (window.state) changes only the way it does in a
// React form. Writing `el.value = x` and firing an event changes what is on screen but not the state.
window.state = {};
window.fileText = {};
window.submits = [];   // anything that would send the application; must stay empty
window.continued = 0;  // Workday's "Save and Continue", which is Ryan's to click

document.addEventListener('submit', e => { e.preventDefault(); window.submits.push('submit event'); }, true);
document.addEventListener('click', e => {
  const b = e.target.closest && e.target.closest('button[type="submit"], input[type="submit"]');
  if (b) window.submits.push('submit click');
}, true);
HTMLFormElement.prototype.submit = () => window.submits.push('form.submit()');
HTMLFormElement.prototype.requestSubmit = () => window.submits.push('form.requestSubmit()');

const DELAY = 300;  // the lists arrive late, as they do when a site searches for them

// React remembers what it last saw: the instance setter updates that memory, so a later event shows no change.
function tracker(el, prop) {
  const desc = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), prop);
  let last = desc.get.call(el);
  Object.defineProperty(el, prop, {
    configurable: true,
    get() { return desc.get.call(this); },
    set(v) { desc.set.call(this, v); last = desc.get.call(this); },
  });
  return {
    changed() { const now = desc.get.call(el); if (now === last) return false; last = now; return true; },
    sync() { last = desc.get.call(el); },
    write(v) { desc.set.call(el, v); last = desc.get.call(el); },  // the widget's own writes
  };
}

function el(tag, attrs, text) {
  const node = document.createElement(tag);
  Object.entries(attrs || {}).forEach(([k, v]) => node.setAttribute(k, v));
  if (text !== undefined) node.textContent = text;
  return node;
}

const matching = (options, typed) => options.filter(o => o.toLowerCase().includes(typed.toLowerCase()));

// Greenhouse's dropdown (react-select), behaving as the one on job-boards.greenhouse.io did in December 2026:
// - The menu opens when the mouse button comes up on the box (the next time closes it), or when a key comes up in the
//   input. A mousedown, an ArrowDown, or a value written with an input event do not open it.
// - An open menu follows the input. data-rs="search" lists come from a server: "Loading..." first, then the entries
//   that contain what was typed, or "No options". data-rs="town" (City) has no arrow and lists nothing until typing.
// - Typed text stays in the box, looking chosen, until the box is really left; an Escape sent by a script does nothing.
// - Only a click on an option chooses. The phone's country then shows its flag and dialing code, not its name.
function reactSelect(root) {
  const kind = root.dataset.rs;
  const control = root.querySelector('.select__control'), input = root.querySelector('input');
  const value = control.querySelector('.select__value-container');
  // "United States +1=us" is a phone country with its flag
  const options = root.dataset.options.split('|').map(o => o.split('=')).map(([label, flag]) => ({ label, flag }));
  const listId = `react-select-${input.id}-listbox`;
  const memory = tracker(input, 'value');
  let menu = null, pending = null;
  window.state[input.id] = '';
  input.setAttribute('aria-expanded', 'false');
  if (kind !== 'town') {
    const arrow = el('div', { class: 'select__indicators' });
    arrow.append(el('button', { type: 'button', 'aria-label': 'Toggle flyout', tabindex: '-1' }, 'v'));
    control.append(arrow);
  }
  const flag = o => el('div', { class: `iti__flag iti__${o.flag}` });
  const close = () => {
    clearTimeout(pending);
    if (menu) menu.remove();
    menu = null;
    input.setAttribute('aria-expanded', 'false');
    input.removeAttribute('aria-controls');
  };
  const commit = o => {
    window.state[input.id] = o.label;
    control.querySelectorAll('.select__placeholder, .select__single-value').forEach(n => n.remove());
    const chosen = el('div', { class: 'select__single-value' }, o.flag ? undefined : o.label);
    if (o.flag) chosen.append(flag(o), el('span', {}, o.label.slice(o.label.indexOf('+'))));
    value.prepend(chosen);
    memory.write('');
    close();
    const more = root.dataset.reveals && document.getElementById(root.dataset.reveals);
    if (more && o.label === 'No') setTimeout(() => {  // the next question appears only now
      if (!more.isConnected) return;
      const node = more.content.cloneNode(true), added = node.querySelector('[data-rs]');
      more.before(node);
      more.remove();
      reactSelect(added);
    }, DELAY / 2);
  };
  const item = o => {
    const node = el('div', { class: 'select__option', role: 'option' }, o.label);
    if (o.flag) node.prepend(flag(o));
    node.addEventListener('click', () => commit(o));
    return node;
  };
  const notice = (cls, text) => el('div', { class: 'select__menu-notice' + cls }, text);
  const show = () => {
    clearTimeout(pending);
    const list = menu.firstChild, typed = input.value.toLowerCase();
    const results = () => {
      const found = options.filter(o => o.label.toLowerCase().includes(typed));
      list.replaceChildren(...found.map(item));
      if (!found.length) list.append(notice(' select__menu-notice--no-options', 'No options'));
    };
    if (kind === 'town' && !typed) return list.replaceChildren(notice('', ''));
    if (!kind) return results();
    list.replaceChildren(notice(' select__menu-notice--loading', 'Loading...'));
    pending = setTimeout(results, kind === 'town' ? DELAY * 2 : DELAY);
  };
  const open = () => {
    if (menu) return;
    menu = el('div', { class: 'select__menu' });
    menu.addEventListener('mousedown', e => e.preventDefault());
    menu.append(el('div', { class: 'select__menu-list', role: 'listbox', id: listId }));
    root.append(menu);
    input.setAttribute('aria-expanded', 'true');
    input.setAttribute('aria-controls', listId);
    show();
  };
  control.addEventListener('mousedown', e => { e.preventDefault(); input.focus(); });
  control.addEventListener('mouseup', e => { if (!e.button) menu ? close() : open(); });
  input.addEventListener('keyup', e => { if (e.key !== 'Tab' && e.key !== 'Escape') open(); });
  input.addEventListener('input', () => { if (memory.changed() && menu) show(); });
  input.addEventListener('keydown', e => {
    if (e.key === 'Enter') e.preventDefault();
    if (e.key === 'Escape' && e.isTrusted) { close(); memory.write(''); }
  });
  input.addEventListener('focusout', () => { close(); memory.write(''); });
}

// Ashby's search-as-you-type box: the list it names in aria-controls sits at the end of the page, shows a loading mark
// first, takes a click, and the box empties if it is left without one.
function autocomplete(input) {
  const options = input.dataset.ac.split('|');
  const memory = tracker(input, 'value');
  let list = null, pending = null;
  window.state[input.id] = '';
  input.setAttribute('aria-autocomplete', 'list');
  input.setAttribute('aria-expanded', 'false');
  const close = () => {
    clearTimeout(pending);
    if (list) list.remove();
    list = null;
    input.setAttribute('aria-expanded', 'false');
    input.removeAttribute('aria-controls');
  };
  const commit = text => { window.state[input.id] = text; memory.write(text); close(); };
  input.addEventListener('input', () => {
    if (!memory.changed()) return;
    close();
    window.state[input.id] = '';
    list = el('div', { role: 'listbox', id: `${input.id}-list` });
    list.addEventListener('mousedown', e => e.preventDefault());
    list.append(el('div', { 'data-loading': 'true' }, 'Loading'));
    document.body.append(list);
    input.setAttribute('aria-expanded', 'true');
    input.setAttribute('aria-controls', list.id);
    pending = setTimeout(() => {
      const found = matching(options, input.value);
      list.replaceChildren(...found.map(o => {
        const item = el('div', { role: 'option' }, o);
        item.addEventListener('click', () => commit(o));
        return item;
      }));
      if (!found.length) list.append(el('div', {}, 'No results'));
    }, DELAY);
  });
  input.addEventListener('keydown', e => { if (e.key === 'Enter') e.preventDefault(); if (e.key === 'Escape') close(); });
  input.addEventListener('focusout', () => { close(); if (!window.state[input.id]) memory.write(''); });
}

// Lever's location box, as on jobs.lever.co: it has no role, searches on a key press (an input event alone does not),
// takes a suggestion on mousedown (not click), keeps the pick in a hidden input and empties itself if left without one.
function leverPlace(input) {
  const box = input.parentElement.querySelector('.dropdown-container');
  const hidden = input.parentElement.querySelector('input[type="hidden"]');
  const part = name => box.querySelector(`.dropdown-${name}`);
  const show = (node, on) => { node.style.display = on ? '' : 'none'; };
  const options = input.dataset.places.split('|');
  const memory = tracker(input, 'value');
  let pending = null;
  window.state[input.id] = '';
  [box, part('no-results'), part('loading-results')].forEach(n => show(n, false));
  box.addEventListener('mousedown', e => e.preventDefault());
  input.addEventListener('input', () => {
    if (!memory.changed()) return;
    window.state[input.id] = hidden.value = '';
    show(box, true);
  });
  input.addEventListener('keydown', e => {
    if (e.key === 'Enter') e.preventDefault();
    clearTimeout(pending);
    part('results').replaceChildren();
    show(part('no-results'), false);
    show(part('loading-results'), true);
    pending = setTimeout(() => {
      const found = matching(options, input.value);
      part('results').replaceChildren(...found.map((o, i) => {
        const item = el('div', { class: 'dropdown-location', id: `location-${i}` }, o);
        item.addEventListener('mousedown', () => {
          hidden.value = JSON.stringify({ name: o });
          window.state[input.id] = o;
          memory.write(o);
          show(box, false);
        });
        return item;
      }));
      show(part('loading-results'), false);
      show(part('no-results'), !found.length);
    }, DELAY);
  });
  input.addEventListener('focusout', () => { clearTimeout(pending); show(box, false); if (!hidden.value) memory.write(''); });
}

// Workday's dropdown: a button that opens a list, and then reads as the choice.
function listbox(button) {
  const options = button.dataset.lb.split('|');
  let list = null, pending = null;
  window.state[button.id] = '';
  const close = () => { clearTimeout(pending); if (list) list.remove(); list = null; };
  button.addEventListener('click', () => {
    close();
    pending = setTimeout(() => {
      list = el('ul', { role: 'listbox' });
      options.forEach(o => {
        const item = el('li', { role: 'option' }, o);
        item.addEventListener('click', () => { button.textContent = o; window.state[button.id] = o; close(); });
        list.append(item);
      });
      button.after(list);
    }, DELAY);
  });
  button.addEventListener('keydown', e => { if (e.key === 'Escape') close(); });
}

// Ashby's Yes/No buttons: the chosen one is marked with a class.
function yesNoButtons(box) {
  window.state[box.dataset.yesno] = '';
  const buttons = [...box.querySelectorAll('button')];
  buttons.forEach(b => b.addEventListener('click', () => {
    buttons.forEach(x => x.classList.toggle('_active_1', x === b));
    window.state[box.dataset.yesno] = b.textContent;
  }));
}

function field(input) {
  const type = input.type;
  if (type === 'radio' || type === 'checkbox') {
    const key = input.name || input.id;
    const group = () => [...document.querySelectorAll(`input[name="${key}"]`)];
    const many = type === 'checkbox' && group().length > 1;
    const memory = input.memory = tracker(input, 'checked');
    window.state[key] = type === 'radio' ? '' : many ? [] : false;
    input.addEventListener('click', () => {
      if (!memory.changed()) return;
      if (type === 'radio') { group().forEach(g => g.memory.sync()); window.state[key] = input.value; }
      else window.state[key] = many ? group().filter(g => g.checked).map(g => g.value) : input.checked;
    });
  } else if (type === 'file') {
    window.state[input.id] = '';
    input.addEventListener('change', () => {
      const file = input.files[0];
      window.state[input.id] = file ? file.name : '';
      if (file) file.text().then(t => { window.fileText[input.id] = t; });
    });
  } else {
    const memory = tracker(input, 'value');
    window.state[input.id] = '';
    input.addEventListener(input.tagName === 'SELECT' ? 'change' : 'input', () => {
      if (memory.changed()) window.state[input.id] = input.value;
    });
  }
}

function wire(root) {
  root.querySelectorAll('[data-rs]').forEach(reactSelect);
  root.querySelectorAll('[data-ac]').forEach(autocomplete);
  root.querySelectorAll('[data-lb]').forEach(listbox);
  root.querySelectorAll('[data-places]').forEach(leverPlace);
  root.querySelectorAll('[data-yesno]').forEach(yesNoButtons);
  root.querySelectorAll('input:not([role="combobox"]):not([data-places]):not([type="hidden"]), textarea, select').forEach(field);
}
