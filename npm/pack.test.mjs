import { test } from 'node:test';
import { strict as assert } from 'node:assert';
import { copyFileSync, mkdtempSync, mkdirSync, readFileSync, writeFileSync, readdirSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

function npm(args, options) {
  return process.platform === 'win32'
    ? spawnSync(process.execPath, [join(dirname(process.execPath), 'node_modules/npm/bin/npm-cli.js'), ...args], options)
    : spawnSync('npm', args, options);
}

function runBinary(binary, args) {
  const env = { ...process.env, PATH: dirname(process.execPath) };
  return process.platform === 'win32'
    ? spawnSync(process.env.ComSpec, ['/d', '/s', '/c', `""${binary}.cmd" ${args.map(arg => `"${arg}"`).join(' ')}"`], { encoding: 'utf8', env, windowsVerbatimArguments: true })
    : spawnSync(binary, args, { encoding: 'utf8', env });
}

test('launcher reports missing packages and unsupported platforms', () => {
  const root = mkdtempSync(join(tmpdir(), 'csegraph-launcher-test-'));
  try {
    const launcher = join(root, 'launcher.cjs');
    copyFileSync(new URL('./launcher.cjs', import.meta.url), launcher);
    const missing = spawnSync(process.execPath, [launcher], { encoding: 'utf8' });
    assert.equal(missing.status, 1);
    assert.match(missing.stderr, /missing @csegraph\/native-.*optional dependencies/);
    const script = `Object.defineProperty(process, 'platform', { value: 'unsupported' }); require(${JSON.stringify(launcher)});`;
    const unsupported = spawnSync(process.execPath, ['-e', script], { encoding: 'utf8' });
    assert.equal(unsupported.status, 1);
    assert.match(unsupported.stderr, /unsupported platform unsupported-/);
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});

test('package installs a native executable without Python', () => {
  const root = mkdtempSync(join(tmpdir(), 'csegraph npm test '));
  try {
    const binary = process.execPath;
    const output = join(root, 'output');
    mkdirSync(output);
    const pack = spawnSync(process.execPath, [fileURLToPath(new URL('./pack.mjs', import.meta.url)), binary, output], {
      encoding: 'utf8', env: { ...process.env, npm_config_cache: join(root, 'cache') },
    });
    assert.equal(pack.status, 0, pack.stderr);
    const archives = readdirSync(output).filter(name => name.endsWith('.tgz')).map(name => join(output, name));
    assert.equal(archives.length, 2);
    const install = npm(['install', '--offline', '--ignore-scripts', '--no-audit', '--no-fund', '--prefix', join(root, 'install'), ...archives], {
      encoding: 'utf8', env: { ...process.env, npm_config_cache: join(root, 'cache') },
    });
    assert.equal(install.status, 0, install.stderr);
    const manifest = JSON.parse(readFileSync(join(root, 'install/node_modules/csegraph-native-experimental/package.json'), 'utf8'));
    const cargo = readFileSync(fileURLToPath(new URL('../rust/Cargo.toml', import.meta.url)), 'utf8');
    assert.equal(manifest.version, cargo.match(/^version\s*=\s*"([^"]+)"/m)[1]);
    const platform = `${process.platform}-${process.arch}`;
    const native = JSON.parse(readFileSync(join(root, `install/node_modules/@csegraph/native-${platform}/package.json`), 'utf8'));
    assert.deepEqual(native.os, [process.platform]);
    assert.deepEqual(native.cpu, [process.arch]);
    assert.equal(manifest.optionalDependencies[`@csegraph/native-${platform}`], manifest.version);
    const run = runBinary(join(root, 'install/node_modules/.bin/csegraph-native'), ['--version']);
    assert.equal(run.status, 0, run.stderr);
    assert.equal(run.stdout.trim(), process.version);
    const alias = runBinary(join(root, 'install/node_modules/.bin/csegraph'), ['--version']);
    assert.equal(alias.status, 0, alias.stderr);
    assert.equal(alias.stdout.trim(), process.version);
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});

test('packaged Rust binary indexes and retrieves without Python or Git', { skip: !process.env.CSEGRAPH_TEST_BINARY }, () => {
  const root = mkdtempSync(join(tmpdir(), 'csegraph native package test '));
  try {
    const output = join(root, 'output');
    const repo = join(root, 'repo');
    mkdirSync(output);
    mkdirSync(repo);
    writeFileSync(join(repo, 'module.py'), 'def greet():\n    return 42\n');
    const env = { ...process.env, npm_config_cache: join(root, 'cache') };
    const pack = spawnSync(process.execPath, [fileURLToPath(new URL('./pack.mjs', import.meta.url)), process.env.CSEGRAPH_TEST_BINARY, output], { encoding: 'utf8', env });
    assert.equal(pack.status, 0, pack.stderr);
    const archives = readdirSync(output).filter(name => name.endsWith('.tgz')).map(name => join(output, name));
    assert.equal(archives.length, 2);
    const install = npm(['install', '--offline', '--ignore-scripts', '--no-audit', '--no-fund', '--prefix', join(root, 'install'), ...archives], { encoding: 'utf8', env });
    assert.equal(install.status, 0, install.stderr);
    const binary = join(root, 'install/node_modules/.bin/csegraph');
    const index = runBinary(binary, ['index', repo, '--json']);
    assert.equal(index.status, 0, index.stderr);
    assert.equal(JSON.parse(index.stdout).files_indexed, 1);
    const context = runBinary(binary, ['context', 'Explain greet', '--repo', repo]);
    assert.equal(context.status, 0, context.stderr);
    assert.match(context.stdout, /return 42/);
    const launcher = join(root, 'install/node_modules/csegraph-native-experimental/bin/csegraph.cjs');
    const withoutPath = spawnSync(process.execPath, [launcher, '--version'], { encoding: 'utf8', env: { ...process.env, PATH: '' } });
    assert.equal(withoutPath.status, 0, withoutPath.stderr);
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});
