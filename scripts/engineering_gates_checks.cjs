/* Deliberately broken fixtures verify classic-script edges and Knip coverage. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { spawnSync } = require('node:child_process');

(async () => {
  const { buildGraph, findCycles } = await import('./quality/js_graph.mjs');
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'zra-gates-'));
  const write = (name, text) => {
    fs.mkdirSync(path.dirname(path.join(root, name)), { recursive: true });
    fs.writeFileSync(path.join(root, name), text);
  };
  try {
    const config = {
      roots: ['plugin', 'browser-extension', 'ui'],
      entries: ['plugin/bootstrap.js'],
      htmlEntries: [],
      manifests: [],
      globals: {
        plugin: { Controller: 'plugin/controller.js', View: 'plugin/view.js' }
      },
      forbidden: [{ from: 'plugin/view.js', to: ['plugin/controller.js'] }]
    };
    for (const dir of config.roots) fs.mkdirSync(path.join(root, dir));
    write(
      'plugin/bootstrap.js',
      "Services.scriptloader.loadSubScript(rootURI + 'controller.js', scope);"
    );
    write(
      'plugin/controller.js',
      'var Controller = {run() { return View.render(); }};'
    );
    write(
      'plugin/view.js',
      "var View = {render() { return 'Controller in a string is not a dependency'; }};"
    );
    write('plugin/orphan.js', 'const abandoned = 1;');
    let graph = buildGraph(root, config);
    assert.deepEqual(graph.problems, []);
    assert(graph.loaded.includes('plugin/view.js'));
    assert(!graph.loaded.includes('plugin/orphan.js'));
    assert.deepEqual(findCycles(graph.edges), []);
    write(
      'plugin/view.js',
      'var View = {render() { return Controller.run(); }};'
    );
    graph = buildGraph(root, config);
    assert(graph.problems.some((item) => item.startsWith('Layer boundary:')));
    assert.deepEqual(findCycles(graph.edges), [
      ['plugin/controller.js', 'plugin/view.js', 'plugin/controller.js']
    ]);
    write(
      'plugin/view.js',
      'var View = {render(Controller) { return Controller.run(); }};'
    );
    assert.deepEqual(buildGraph(root, config).problems, []); // Local shadowing is not an import.
    write('browser-extension/worker.js', 'importScripts("../plugin/view.js");');
    assert(
      buildGraph(root, config).problems.some((item) =>
        item.startsWith('Host boundary:')
      )
    );
    write('browser-extension/worker.js', 'importScripts(dynamicPath);');
    assert(
      buildGraph(root, config).problems.some((item) =>
        item.startsWith('Nonliteral importScripts')
      )
    );
    write('browser-extension/worker.js', 'const broken = ;');
    assert.throws(() => buildGraph(root, config), SyntaxError);

    // Run the real analyzer on an isolated project, including an unused export.
    write(
      'package.json',
      JSON.stringify({ name: 'quality-fixture', private: true })
    );
    write(
      'knip.json',
      JSON.stringify({ entry: ['entry.mjs'], project: ['*.mjs'] })
    );
    write('entry.mjs', "import {used} from './helper.mjs'; console.log(used);");
    write('helper.mjs', 'export const used = 1; export const unused = 2;');
    write('orphan.mjs', 'export const abandoned = 3;');
    const result = spawnSync(
      process.execPath,
      [
        path.resolve(__dirname, '../node_modules/knip/bin/knip.js'),
        '--no-progress'
      ],
      { cwd: root, encoding: 'utf8', timeout: 30000 }
    );
    assert.equal(result.status, 1, result.stdout + result.stderr);
    assert.match(result.stdout, /orphan\.mjs/);
    assert.match(result.stdout, /unused/);
  } finally {
    assert(
      path
        .resolve(root)
        .startsWith(path.resolve(os.tmpdir()) + path.sep + 'zra-gates-')
    );
    fs.rmSync(root, { recursive: true, force: true });
  }
  console.log('Architecture and unused-code negative fixtures passed.');
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
