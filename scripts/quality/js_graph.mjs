/* Classic Zotero/browser scripts need host loading and global-reference edges
 * in addition to ordinary imports. Knip consumes the reachable host entries. */
import fs from 'node:fs';
import path from 'node:path';
import { parse } from 'espree';
import { analyze } from 'eslint-scope';

const slash = (value) => value.split(path.sep).join('/');
const walk = (node, visit) => {
  if (!node || typeof node !== 'object') return;
  if (node.type) visit(node);
  for (const value of Object.values(node)) {
    if (Array.isArray(value)) value.forEach((child) => walk(child, visit));
    else if (value && typeof value === 'object') walk(value, visit);
  }
};

export function findCycles(edges) {
  const done = new Set(),
    stack = [],
    positions = new Map(),
    cycles = [];
  function visit(node) {
    if (positions.has(node)) {
      cycles.push([...stack.slice(positions.get(node)), node]);
      return;
    }
    if (done.has(node)) return;
    positions.set(node, stack.length);
    stack.push(node);
    for (const target of [...(edges.get(node) || [])].sort()) visit(target);
    stack.pop();
    positions.delete(node);
    done.add(node);
  }
  for (const node of [...edges.keys()].sort()) visit(node);
  return cycles;
}

export function buildGraph(root, config) {
  const edges = new Map(),
    problems = [],
    entry = new Set(config.entries);
  const group = (file) =>
    config.roots.find((prefix) => file.startsWith(prefix + '/'));
  for (const dir of config.roots) {
    for (const file of fs.readdirSync(path.join(root, dir), {
      recursive: true
    })) {
      if (/\.[cm]?js$/.test(file))
        edges.set(slash(path.join(dir, file)), new Set());
    }
  }
  function resolve(from, spec) {
    const target = path.posix.normalize(
      path.posix.join(path.posix.dirname(from), spec)
    );
    const found = [
      target,
      target + '.js',
      target + '.mjs',
      target + '/index.js'
    ].find((file) => edges.has(file));
    if (!found) problems.push(`Unresolved host script: ${from} -> ${spec}`);
    return found;
  }
  for (const file of config.htmlEntries) {
    const html = fs.readFileSync(path.join(root, file), 'utf8');
    for (const match of html.matchAll(
      /<script\b[^>]*\bsrc\s*=\s*['"]([^'"]+)['"]/gi
    )) {
      const target = resolve(file, match[1]);
      if (target) entry.add(target);
    }
  }
  for (const file of config.manifests) {
    const manifest = JSON.parse(fs.readFileSync(path.join(root, file), 'utf8'));
    const target = resolve(file, manifest.background.service_worker);
    if (target) entry.add(target);
  }
  for (const [file, deps] of edges) {
    const source = fs.readFileSync(path.join(root, file), 'utf8');
    const sourceType =
      file.endsWith('.mjs') || (config.modules || []).includes(file)
        ? 'module'
        : 'script';
    const ast = parse(source, {
      ecmaVersion: 'latest',
      sourceType,
      range: true
    });
    const scopes = analyze(ast, { ecmaVersion: 2024, sourceType });
    for (const ref of scopes.globalScope.through) {
      const owner = config.globals[group(file)]?.[ref.identifier.name];
      if (owner && owner !== file) deps.add(owner);
    }
    walk(ast, (node) => {
      let argument,
        relativeOnly = false;
      if (
        [
          'ImportDeclaration',
          'ExportNamedDeclaration',
          'ExportAllDeclaration'
        ].includes(node.type)
      ) {
        argument = node.source;
        relativeOnly = true;
      } else if (node.type === 'ImportExpression') {
        argument = node.source;
        relativeOnly = true;
      } else if (node.type === 'CallExpression') {
        const name = node.callee.name || node.callee.property?.name;
        if (name === 'importScripts') {
          for (const item of node.arguments) {
            if (typeof item.value !== 'string')
              problems.push(`Nonliteral importScripts in ${file}`);
            else {
              const target = resolve(file, item.value);
              if (target) deps.add(target);
            }
          }
        } else if (name === 'loadSubScript') {
          const expr = node.arguments[0];
          argument =
            expr?.type === 'BinaryExpression' &&
            expr.operator === '+' &&
            expr.left.name === 'rootURI'
              ? expr.right
              : expr;
        } else if (name === 'require') {
          argument = node.arguments[0];
          relativeOnly = true;
        }
      }
      if (!argument) return;
      if (typeof argument.value !== 'string') {
        problems.push(`Nonliteral script import in ${file}`);
        return;
      }
      if (relativeOnly && !argument.value.startsWith('.')) return;
      const target = resolve(file, argument.value);
      if (target) deps.add(target);
    });
  }
  for (const [file, deps] of edges) {
    for (const target of deps) {
      if (!edges.has(target)) problems.push(`Missing global owner: ${target}`);
      if (group(file) !== group(target) && group(target) !== 'ui')
        problems.push(`Host boundary: ${file} -> ${target}`);
    }
  }
  // Follow transitive paths too: inserting a helper cannot bypass a boundary.
  const reachable = (start) => {
    const found = new Set();
    const visit = (node) => {
      if (found.has(node)) return;
      found.add(node);
      for (const dep of edges.get(node) || []) visit(dep);
    };
    visit(start);
    return found;
  };
  for (const rule of config.forbidden) {
    if (!edges.has(rule.from))
      problems.push(`Stale architecture rule: ${rule.from}`);
    for (const target of rule.to) {
      if (!edges.has(target))
        problems.push(`Stale architecture target: ${target}`);
      if (reachable(rule.from).has(target))
        problems.push(`Layer boundary: ${rule.from} -> ${target}`);
    }
  }
  const loaded = new Set();
  for (const file of entry) {
    if (!edges.has(file)) problems.push(`Missing host entry: ${file}`);
    for (const dep of reachable(file)) loaded.add(dep);
  }
  return { edges, loaded: [...loaded].sort(), problems };
}
