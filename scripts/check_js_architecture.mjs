import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { buildGraph, findCycles } from './quality/js_graph.mjs';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const config = JSON.parse(
  fs.readFileSync(path.join(root, 'architecture-js.json'), 'utf8')
);
const graph = buildGraph(root, config);
const cycles = findCycles(graph.edges);
for (const problem of graph.problems) console.error(problem);
for (const cycle of cycles)
  console.error('JavaScript cycle: ' + cycle.join(' -> '));
console.log(
  `JavaScript architecture: ${graph.edges.size} scripts, ${graph.problems.length} boundary problems, ${cycles.length} cycles.`
);
process.exitCode = graph.problems.length || cycles.length ? 1 : 0;
