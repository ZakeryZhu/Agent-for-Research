/* The provider menu must accept a mouse click where clicking does not focus a
   button (macOS): the press must not move focus out of the open list. */
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const assert = require('node:assert/strict');
const { parseHTML } = require('linkedom');

const { window, document } = parseHTML('<html><body></body></html>');
const context = vm.createContext({});
vm.runInContext(
  fs.readFileSync(path.join(__dirname, '../plugin/settings-ui.js'), 'utf8'),
  context
);
const app = {
  el(doc, tag, text, cls) {
    const node = doc.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (cls) node.className = cls;
    return node;
  },
  button(doc, label, fn) {
    const node = this.el(doc, 'button', label);
    node.addEventListener('click', fn);
    return node;
  }
};
const presets = { openai: { name: 'OpenAI' }, custom: { name: 'Custom' } };
const select = document.createElement('select');
for (const [value, label] of [
  ['', 'Select'],
  ['openai', 'OpenAI'],
  ['custom', 'Custom']
]) {
  const option = document.createElement('option');
  option.value = value;
  option.textContent = label;
  select.append(option);
}
let chosen = '';
Object.defineProperty(select, 'value', {
  get: () => chosen,
  set: (value) => {
    chosen = value;
  }
});
Object.defineProperty(select, 'selectedOptions', {
  get: () => [...select.children].filter((option) => option.value === chosen)
});
if (!window.HTMLElement.prototype.focus)
  window.HTMLElement.prototype.focus = () => {};

const menu = context.ZRASettingsUI.providerMenu(
  app,
  document,
  select,
  presets,
  'Model provider',
  'resource://zra/'
);
document.body.append(menu.wrapper);
const list = menu.wrapper.querySelector('.zra-provider-options');
const option = list.querySelector('[data-provider="custom"]');

menu.button.dispatchEvent(new window.Event('click'));
assert.equal(list.hidden, false, 'the trigger opens the list');

/* A macOS mouse press: unless it is cancelled, focus leaves the menu before
   the click is delivered, and the focusout handler closes the list. */
const press = new window.Event('mousedown', {
  bubbles: true,
  cancelable: true
});
option.dispatchEvent(press);
if (!press.defaultPrevented) {
  const blur = new window.Event('focusout', { bubbles: true });
  blur.relatedTarget = null;
  option.dispatchEvent(blur);
}
assert.equal(list.hidden, false, 'a mouse press keeps the list open');
option.dispatchEvent(new window.Event('click'));
assert.equal(select.value, 'custom', 'the clicked provider is selected');
assert.equal(list.hidden, true, 'the list closes after a selection');

/* Leaving the menu by keyboard or by clicking elsewhere still closes it. */
menu.button.dispatchEvent(new window.Event('click'));
const leave = new window.Event('focusout', { bubbles: true });
leave.relatedTarget = null;
option.dispatchEvent(leave);
assert.equal(list.hidden, true, 'moving focus away closes the list');

console.log('provider menu checks passed');
