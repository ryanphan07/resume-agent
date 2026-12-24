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

// Greenhouse's dropdown (react-select): the chosen value is shown beside the input, which is emptied.
function reactSelect(root) {
  const control = root.querySelector('.select__control'), input = root.querySelector('input');
  const options = root.dataset.options.split('|');
  const memory = tracker(input, 'value');
  let menu = null, pending = null;
  window.state[input.id] = '';
  const close = () => { clearTimeout(pending); if (menu) menu.remove(); menu = null; };
  const commit = text => {
    window.state[input.id] = text;
    control.querySelectorAll('.select__placeholder, .select__single-value').forEach(n => n.remove());
    control.querySelector('.select__value-container').prepend(el('div', { class: 'select__single-value' }, text));
    memory.write('');
    close();
  };
  const open = () => {
    close();
    menu = el('div', { class: 'select__menu' });
    menu.addEventListener('mousedown', e => e.preventDefault());
    menu.append(el('div', { class: 'select__menu-notice select__menu-notice--loading' }, 'Loading...'));
    root.append(menu);
    pending = setTimeout(() => {
      menu.replaceChildren(...matching(options, input.value).map(o => {
        const item = el('div', { class: 'select__option', role: 'option' }, o);
        item.addEventListener('click', () => commit(o));
        return item;
      }));
    }, DELAY);
  };
  control.addEventListener('mousedown', () => { if (!menu) open(); });
  input.addEventListener('input', () => { if (memory.changed()) open(); });
  input.addEventListener('keydown', e => {
    if (e.key === 'ArrowDown' && !menu) open();
    if (e.key === 'Enter') { e.preventDefault(); const first = menu && menu.querySelector('[role="option"]'); if (first) commit(first.textContent); }
    if (e.key === 'Escape') close();
  });
  input.addEventListener('focusout', () => { close(); memory.write(''); });
}

// A search-as-you-type box (Lever's and Ashby's location): only a picked suggestion counts.
function autocomplete(input) {
  const options = input.dataset.ac.split('|');
  const memory = tracker(input, 'value');
  let list = null, pending = null;
  window.state[input.id] = '';
  const close = () => { clearTimeout(pending); if (list) list.remove(); list = null; };
  const commit = text => { window.state[input.id] = text; memory.write(text); close(); };
  input.addEventListener('input', () => {
    if (!memory.changed()) return;
    close();
    window.state[input.id] = '';
    pending = setTimeout(() => {
      list = el('ul', { role: 'listbox' });
      list.addEventListener('mousedown', e => e.preventDefault());
      matching(options, input.value).forEach(o => {
        const item = el('li', { role: 'option' }, o);
        item.addEventListener('click', () => commit(o));
        list.append(item);
      });
      input.after(list);
    }, DELAY);
  });
  input.addEventListener('keydown', e => {
    if (e.key === 'Enter') { e.preventDefault(); const first = list && list.querySelector('[role="option"]'); if (first) commit(first.textContent); }
    if (e.key === 'Escape') close();
  });
  input.addEventListener('focusout', () => { close(); if (!window.state[input.id]) memory.write(''); });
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
  root.querySelectorAll('[data-yesno]').forEach(yesNoButtons);
  root.querySelectorAll('input:not([role="combobox"]), textarea, select').forEach(field);
}
