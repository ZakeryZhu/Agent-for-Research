/* Run the offline VM/DOM regressions; native Zotero smoke tests are separate. */
const fs = require('node:fs');
const path = require('node:path');
const { spawnSync } = require('node:child_process');

const root = path.resolve(__dirname, '..');
const domTests = new Set([
  'browser_search_entry_checks.cjs',
  'browser_generic_publisher_checks.cjs'
]);
const files = fs
  .readdirSync(__dirname)
  .filter(
    (name) =>
      name.endsWith('_checks.cjs') || name === 'check_native_discovery.cjs'
  )
  .sort();
let failures = 0;
for (const file of files) {
  const variants =
    file === 'browser_background_checks.cjs'
      ? [['Chrome'], ['Edge']]
      : [
          domTests.has(file)
            ? [path.dirname(require.resolve('linkedom/package.json'))]
            : []
        ];
  for (const args of variants) {
    console.log(`\nRunning ${file} ${args.join(' ')}`);
    const result = spawnSync(
      process.execPath,
      [path.join(__dirname, file), ...args],
      {
        cwd: root,
        stdio: 'inherit',
        timeout: 120000
      }
    );
    if (result.error || result.status !== 0) {
      failures++;
      console.error(
        `FAILED ${file}: ${result.error?.message || `exit ${result.status}`}`
      );
    }
  }
}
console.log(
  `\n${files.length} JavaScript regression scripts; ${failures} failed.`
);
process.exitCode = failures ? 1 : 0;
