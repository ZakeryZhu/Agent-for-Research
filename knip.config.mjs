import fs from 'node:fs';
import { buildGraph } from './scripts/quality/js_graph.mjs';

const config = JSON.parse(
  fs.readFileSync(new URL('./architecture-js.json', import.meta.url), 'utf8')
);
const host = buildGraph(import.meta.dirname, config);
if (host.problems.length) throw new Error(host.problems.join('\n'));

export default {
  entry: [
    ...host.loaded,
    // Executed by the Python/native test runners, not imported by application code.
    'scripts/*_checks.cjs',
    'scripts/*_checks.js',
    'scripts/check_native_discovery.cjs',
    'scripts/interaction_bench.js',
    'scripts/native_stages.js',
    'scripts/zotero_smoke.js'
  ],
  project: [
    'plugin/**/*.{js,mjs,cjs}',
    'browser-extension/**/*.{js,mjs,cjs}',
    'ui/**/*.js',
    'backend/src/thesis_research/chat_assets/**/*.js',
    'scripts/**/*.{js,cjs,mjs}',
    '*.mjs'
  ]
};
