#!/usr/bin/env node
'use strict';

const { spawnSync } = require('node:child_process');
const { dirname, join } = require('node:path');

const supported = ['darwin-arm64', 'darwin-x64', 'linux-arm64', 'linux-x64', 'win32-arm64', 'win32-x64'];
const platform = `${process.platform}-${process.arch}`;
if (!supported.includes(platform)) {
  console.error(`csegraph: unsupported platform ${platform}`);
  process.exit(1);
}
const name = `@csegraph/native-${platform}`;
let directory;
try {
  directory = dirname(require.resolve(`${name}/package.json`));
} catch (error) {
  if (error.code !== 'MODULE_NOT_FOUND') throw error;
  console.error(`csegraph: missing ${name}; reinstall with optional dependencies enabled`);
  process.exit(1);
}
const binary = join(directory, 'bin', process.platform === 'win32' ? 'csegraph-native.exe' : 'csegraph-native');
const result = spawnSync(binary, process.argv.slice(2), { stdio: 'inherit' });
if (result.error) {
  console.error(`csegraph: failed to launch ${binary}: ${result.error.message}`);
  process.exit(1);
}
if (result.signal) {
  process.kill(process.pid, result.signal);
} else {
  process.exit(result.status ?? 1);
}
