import { test } from 'node:test';
import { strict as assert } from 'node:assert';
import { mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { createHash } from 'node:crypto';

const platforms = ['darwin-arm64', 'darwin-x64', 'linux-arm64', 'linux-x64', 'win32-arm64', 'win32-x64'];
const script = fileURLToPath(new URL('./assemble.mjs', import.meta.url));

test('assembles six validated native artifacts and rejects a mismatched package', { skip: process.platform === 'win32' }, () => {
  const root = mkdtempSync(join(tmpdir(), 'csegraph-assembly-'));
  try {
    const source = join(root, 'source');
    const downloads = join(root, 'downloads');
    const output = join(root, 'output');
    mkdirSync(join(source, 'package'), { recursive: true });
    mkdirSync(join(source, 'package/bin'));
    writeFileSync(join(source, 'package/bin/csegraph.cjs'), 'launcher');
    const version = '0.1.0';
    const launcher = {
      name: 'csegraph-native-experimental', version,
      bin: { csegraph: 'bin/csegraph.cjs', 'csegraph-native': 'bin/csegraph.cjs' },
      optionalDependencies: Object.fromEntries(platforms.map(target => [`@csegraph/native-${target}`, version])),
      engines: { node: '>=18' },
    };
    for (const platform of platforms) {
      const destination = join(downloads, `native-${platform}`);
      mkdirSync(destination, { recursive: true });
      const header = Buffer.alloc(128);
      if (platform.startsWith('linux-')) {
        header.set([0x7f, 0x45, 0x4c, 0x46, 2, 1]);
        header.writeUInt16LE(platform.endsWith('x64') ? 62 : 183, 18);
      } else if (platform.startsWith('darwin-')) {
        header.writeUInt32LE(0xfeedfacf, 0);
        header.writeUInt32LE(platform.endsWith('x64') ? 0x01000007 : 0x0100000c, 4);
      } else {
        header.write('MZ');
        header.writeUInt32LE(64, 0x3c);
        header.write('PE\0\0', 64);
        header.writeUInt16LE(platform.endsWith('x64') ? 0x8664 : 0xaa64, 68);
      }
      writeFileSync(join(source, `package/bin/${platform.startsWith('win32-') ? 'csegraph-native.exe' : 'csegraph-native'}`), header);
      for (const manifest of [launcher, {
        name: `@csegraph/native-${platform}`, version,
        os: [platform.split('-')[0]], cpu: [platform.split('-')[1]], files: ['bin'],
      }]) {
        writeFileSync(join(source, 'package/package.json'), JSON.stringify(manifest));
        const filename = manifest === launcher ? 'launcher.tgz' : 'native.tgz';
        const tar = spawnSync('tar', ['-czf', join(destination, filename), '-C', source, 'package'], { encoding: 'utf8' });
        assert.equal(tar.status, 0, tar.stderr);
      }
    }
    const run = spawnSync(process.execPath, [script, downloads, output], { encoding: 'utf8' });
    assert.equal(run.status, 0, run.stderr);
    assert.equal(readdirSync(output).filter(name => name.endsWith('.tgz')).length, 7);
    const hashes = readFileSync(join(output, 'SHA256SUMS'), 'utf8').trim().split('\n');
    assert.equal(hashes.length, 7);
    for (const line of hashes) {
      const [hash, filename] = line.split('  ');
      assert.equal(hash, createHash('sha256').update(readFileSync(join(output, filename))).digest('hex'));
    }
    const linuxHeader = Buffer.alloc(128);
    linuxHeader.set([0x7f, 0x45, 0x4c, 0x46, 2, 1]);
    linuxHeader.writeUInt16LE(183, 18);
    writeFileSync(join(source, 'package/bin/csegraph-native'), linuxHeader);
    writeFileSync(join(source, 'package/package.json'), JSON.stringify({ name: '@csegraph/native-linux-x64', version, os: ['linux'], cpu: ['x64'] }));
    const tar = spawnSync('tar', ['-czf', join(downloads, 'native-linux-x64', 'native.tgz'), '-C', source, 'package'], { encoding: 'utf8' });
    assert.equal(tar.status, 0, tar.stderr);
    const badOutput = join(root, 'bad-output');
    const bad = spawnSync(process.execPath, [script, downloads, badOutput], { encoding: 'utf8' });
    assert.notEqual(bad.status, 0);
    assert.match(bad.stderr, /binary architecture.*linux-x64/);
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});
