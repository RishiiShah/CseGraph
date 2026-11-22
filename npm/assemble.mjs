import { copyFileSync, mkdirSync, readFileSync, readdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';

const platforms = ['darwin-arm64', 'darwin-x64', 'linux-arm64', 'linux-x64', 'win32-arm64', 'win32-x64'];
const [downloads, output, ...extra] = process.argv.slice(2);
if (!downloads || !output || extra.length) throw new Error('Usage: node npm/assemble.mjs <artifact-directory> <output-directory>');
const artifacts = [];
let launcher;
let version;
function validBinary(bytes, platform) {
  if (platform.startsWith('linux-')) {
    return bytes.length >= 20 && bytes.subarray(0, 6).equals(Buffer.from([0x7f, 0x45, 0x4c, 0x46, 2, 1])) &&
      bytes.readUInt16LE(18) === (platform.endsWith('x64') ? 62 : 183);
  }
  if (platform.startsWith('darwin-')) {
    return bytes.length >= 8 && bytes.readUInt32LE(0) === 0xfeedfacf &&
      bytes.readUInt32LE(4) === (platform.endsWith('x64') ? 0x01000007 : 0x0100000c);
  }
  if (bytes.length < 64 || bytes.toString('ascii', 0, 2) !== 'MZ') return false;
  const offset = bytes.readUInt32LE(0x3c);
  return offset <= bytes.length - 6 && bytes.toString('ascii', offset, offset + 4) === 'PE\0\0' &&
    bytes.readUInt16LE(offset + 4) === (platform.endsWith('x64') ? 0x8664 : 0xaa64);
}
for (const platform of platforms) {
  const dir = join(downloads, `native-${platform}`);
  const files = readdirSync(dir).filter(name => name.endsWith('.tgz'));
  if (files.length !== 2) throw new Error(`Expected two tarballs for ${platform}`);
  let foundNative = false;
  let foundLauncher = false;
  for (const file of files) {
    const path = join(dir, file);
    const manifest = JSON.parse(execFileSync('tar', ['-xOf', path, 'package/package.json'], { encoding: 'utf8', maxBuffer: 1024 * 1024 }));
    const entries = execFileSync('tar', ['-tzf', path], { encoding: 'utf8', maxBuffer: 1024 * 1024 }).split('\n');
    if (!/^\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?$/.test(manifest.version)) throw new Error(`Invalid version for ${platform}`);
    version ??= manifest.version;
    if (version !== manifest.version) throw new Error(`Version mismatch for ${platform}`);
    if (manifest.name === `@csegraph/native-${platform}`) {
      if (foundNative || manifest.os?.join() !== platform.split('-')[0] || manifest.cpu?.join() !== platform.split('-')[1]) throw new Error(`Invalid native metadata for ${platform}`);
      const binary = platform.startsWith('win32-') ? 'csegraph-native.exe' : 'csegraph-native';
      if (!entries.includes(`package/bin/${binary}`)) throw new Error(`Missing native binary for ${platform}`);
      const bytes = execFileSync('tar', ['-xOf', path, `package/bin/${binary}`], { maxBuffer: 128 * 1024 * 1024 });
      if (!validBinary(bytes, platform)) throw new Error(`Invalid binary architecture for ${platform}`);
      foundNative = true;
      artifacts.push({ path, name: `csegraph-native-${platform}-${version}.tgz` });
    } else if (manifest.name === 'csegraph-native-experimental') {
      if (foundLauncher || !entries.includes('package/bin/csegraph.cjs')) throw new Error(`Invalid launcher for ${platform}`);
      if (manifest.bin?.csegraph !== 'bin/csegraph.cjs' || manifest.bin?.['csegraph-native'] !== 'bin/csegraph.cjs') throw new Error(`Invalid launcher commands for ${platform}`);
      const expected = Object.fromEntries(platforms.map(target => [`@csegraph/native-${target}`, version]));
      if (JSON.stringify(manifest.optionalDependencies) !== JSON.stringify(expected)) throw new Error(`Invalid launcher dependencies for ${platform}`);
      if (launcher && JSON.stringify(launcher.manifest) !== JSON.stringify(manifest)) throw new Error(`Launcher mismatch for ${platform}`);
      const code = execFileSync('tar', ['-xOf', path, 'package/bin/csegraph.cjs']);
      if (launcher && !launcher.code.equals(code)) throw new Error(`Launcher code mismatch for ${platform}`);
      launcher ??= { path, manifest, code };
      foundLauncher = true;
    } else {
      throw new Error(`Unexpected package ${manifest.name} for ${platform}`);
    }
  }
  if (!foundNative || !foundLauncher) throw new Error(`Missing package for ${platform}`);
}
artifacts.push({ path: launcher.path, name: `csegraph-native-experimental-${version}.tgz` });
mkdirSync(output, { recursive: true });
const checksums = [];
for (const artifact of artifacts) {
  copyFileSync(artifact.path, join(output, artifact.name));
  checksums.push(`${createHash('sha256').update(readFileSync(artifact.path)).digest('hex')}  ${artifact.name}`);
}
writeFileSync(join(output, 'SHA256SUMS'), `${checksums.join('\n')}\n`);
