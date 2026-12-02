import { chmodSync, copyFileSync, mkdtempSync, mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { spawnSync } from 'node:child_process';

const [binary, destination, ...extra] = process.argv.slice(2);
if (!binary || !destination || extra.length) {
  throw new Error('Usage: node npm/pack.mjs <native-binary> <output-directory>');
}
const supported = ['darwin-arm64', 'darwin-x64', 'linux-arm64', 'linux-x64', 'win32-arm64', 'win32-x64'];
const platform = `${process.platform}-${process.arch}`;
if (!supported.includes(platform)) throw new Error(`Unsupported platform: ${platform}`);
const staging = mkdtempSync(join(tmpdir(), 'csegraph-npm-pack-'));
try {
  const manifest = readFileSync(new URL('../rust/Cargo.toml', import.meta.url), 'utf8');
  const version = manifest.match(/^version\s*=\s*"([^"]+)"/m)?.[1];
  if (!version) throw new Error('Missing version in rust/Cargo.toml');
  const native = join(staging, 'native');
  const launcher = join(staging, 'launcher');
  const name = process.platform === 'win32' ? 'csegraph-native.exe' : 'csegraph-native';
  mkdirSync(join(native, 'bin'), { recursive: true });
  mkdirSync(join(launcher, 'bin'), { recursive: true });
  copyFileSync(resolve(binary), join(native, 'bin', name));
  chmodSync(join(native, 'bin', name), 0o755);
  copyFileSync(new URL('./launcher.cjs', import.meta.url), join(launcher, 'bin', 'csegraph.cjs'));
  chmodSync(join(launcher, 'bin', 'csegraph.cjs'), 0o755);
  writeFileSync(join(native, 'package.json'), JSON.stringify({
    name: `@csegraph/native-${platform}`, version, license: 'Apache-2.0',
    os: [process.platform], cpu: [process.arch], files: ['bin'],
  }, null, 2));
  writeFileSync(join(launcher, 'package.json'), JSON.stringify({
    name: 'csegraph-native-experimental', version, license: 'Apache-2.0',
    bin: { csegraph: 'bin/csegraph.cjs', 'csegraph-native': 'bin/csegraph.cjs' },
    optionalDependencies: Object.fromEntries(supported.map(target => [`@csegraph/native-${target}`, version])),
    engines: { node: '>=18' },
  }, null, 2));
  const command = process.platform === 'win32' ? process.execPath : 'npm';
  const prefix = process.platform === 'win32' ? [join(dirname(process.execPath), 'node_modules/npm/bin/npm-cli.js')] : [];
  for (const cwd of [native, launcher]) {
    const result = spawnSync(command, [...prefix, 'pack', '--ignore-scripts', '--pack-destination', resolve(destination)], {
      cwd, encoding: 'utf8', env: process.env,
    });
    if (result.status !== 0) throw new Error(result.stderr || String(result.error));
    process.stdout.write(result.stdout);
  }
} finally {
  rmSync(staging, { recursive: true, force: true });
}
