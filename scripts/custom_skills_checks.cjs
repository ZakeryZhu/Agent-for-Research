const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

// Older profiles stored just a name and Markdown per skill.
let data = [
  { name: 'academic-humanizer', content: 'Preserve the citations.' },
  { name: 'Compare', content: 'Compare the methods.' }
];
let fail = false;
const context = vm.createContext({
  PathUtils: { join: path.join },
  ZRAI18n: { t: (s) => s },
  IOUtils: {
    exists: async () => true,
    readJSON: async () => structuredClone(data),
    async writeUTF8(file, text, { tmpPath }) {
      assert.equal(tmpPath, file + '.tmp');
      if (fail) throw Error('Profile read-only');
      data = JSON.parse(text);
    }
  }
});
vm.runInContext(
  fs.readFileSync(path.join(__dirname, '../plugin/custom-skills.js'), 'utf8'),
  context
);
(async () => {
  const app = { views: new Map(), drafts: new Map(), failedDrafts: new Map() };
  const library = new context.ZRACustomSkills(app, 'profile');
  await library.load();
  const [one, two] = library.enabledEntries;
  assert.equal(one.name, 'academic-humanizer');
  assert.equal(two.name, 'Compare');
  app.selectedSkill = one;
  app.drafts.set('a', { text: 'a', skill: one });
  app.failedDrafts.set('b', { text: 'b', skill: two });
  const disable = (item) => library.save(item, { ...item, enabled: false });
  fail = true;
  await assert.rejects(disable(one), /read-only/);
  assert.equal(app.selectedSkill, one);
  assert.equal(library.enabledEntries.length, 2);
  fail = false;
  await Promise.all([disable(one), disable(two)]);
  assert.equal(app.selectedSkill, null);
  assert.deepEqual(app.drafts.get('a'), { text: 'a' });
  assert.deepEqual(app.failedDrafts.get('b'), { text: 'b' });
  await library.load();
  assert.equal(library.enabledEntries.length, 0);
  assert.equal(library.entries.length, 2);
  const current = library.entries[0];
  await library.save(current, { ...current, enabled: true });
  await library.load();
  assert.equal(library.enabledEntries.length, 1);
  assert.equal(library.enabledEntries[0].content, one.content);
  assert.equal(app.selectedSkill, null);
  await assert.rejects(disable(one), /技能列表已变化/);
  console.log(
    'PASS: legacy skills, atomic toggles, draft cleanup, persistence and recovery'
  );
})();
