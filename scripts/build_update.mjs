#!/usr/bin/env node
import crypto from 'node:crypto';
import fs from 'node:fs';
import fsp from 'node:fs/promises';
import { createRequire } from 'node:module';
import path from 'node:path';
import { Transform, Writable } from 'node:stream';
import { pipeline } from 'node:stream/promises';
import { fileURLToPath } from 'node:url';
import { parseArgs } from 'node:util';
import zlib from 'node:zlib';

const require = createRequire(import.meta.url);
const {
  BLOCK_SIZE,
  inventory,
  buildId,
  makeDelta,
  verifyManifest,
} = require('../desktop/update-delta.cjs');

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const REPO_ROOT = path.resolve(__dirname, '..');
const DIST_ROOT = path.join(REPO_ROOT, 'dist');

const VERSION_RE = /^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?$/;
const MAX_OLD_VERSIONS = 3;

const CRC_TABLE = (() => {
  const table = new Uint32Array(256);
  for (let i = 0; i < 256; i += 1) {
    let c = i;
    for (let k = 0; k < 8; k += 1) {
      c = (c & 1) ? (0xedb88320 ^ (c >>> 1)) : (c >>> 1);
    }
    table[i] = c >>> 0;
  }
  return table;
})();

function crc32Update(crc, buf) {
  let c = (crc ^ 0xffffffff) >>> 0;
  for (let i = 0; i < buf.length; i += 1) {
    c = CRC_TABLE[(c ^ buf[i]) & 0xff] ^ (c >>> 8);
  }
  return (c ^ 0xffffffff) >>> 0;
}

function resolveWithRealAncestor(targetPath) {
  const abs = path.resolve(targetPath);
  const tail = [];
  let cur = abs;
  while (true) {
    try {
      fs.lstatSync(cur);
      const realBase = fs.realpathSync(cur);
      return tail.length > 0 ? path.join(realBase, ...tail.reverse()) : realBase;
    } catch (err) {
      if (err && err.code === 'ENOENT') {
        const parent = path.dirname(cur);
        if (parent === cur) return abs;
        tail.push(path.basename(cur));
        cur = parent;
      } else {
        throw err;
      }
    }
  }
}

function normalizeCmp(p) {
  return process.platform === 'win32' ? p.toLowerCase() : p;
}

function isInsideOrEqual(candidatePath, baseDir) {
  const cand = normalizeCmp(resolveWithRealAncestor(candidatePath));
  const base = normalizeCmp(resolveWithRealAncestor(baseDir));
  if (cand === base) return true;
  const prefix = base.endsWith(path.sep) ? base : base + path.sep;
  return cand.startsWith(prefix);
}

function assertOutsideRepo(targetPath, label) {
  if (isInsideOrEqual(targetPath, REPO_ROOT)) {
    throw new Error(`${label} must be stored outside the repository (${REPO_ROOT}): ${targetPath}`);
  }
}

function assertNotInsideDist(targetPath, label) {
  if (isInsideOrEqual(targetPath, DIST_ROOT)) {
    throw new Error(`${label} must not be written inside dist/ (${DIST_ROOT}): ${targetPath}`);
  }
}

async function assertNotSymlinkIfExists(filePath, label) {
  try {
    const st = await fsp.lstat(filePath);
    if (st.isSymbolicLink()) {
      throw new Error(`${label} must not be a symlink: ${filePath}`);
    }
    return st;
  } catch (err) {
    if (err && err.code === 'ENOENT') return null;
    throw err;
  }
}

async function hashFile(filePath) {
  const st = await fsp.lstat(filePath);
  if (st.isSymbolicLink() || !st.isFile()) {
    throw new Error(`Expected regular non-symlink file: ${filePath}`);
  }
  const hash = crypto.createHash('sha256');
  let size = 0;
  for await (const chunk of fs.createReadStream(filePath, { highWaterMark: BLOCK_SIZE })) {
    size += chunk.length;
    hash.update(chunk);
  }
  return { size, sha256: hash.digest('hex') };
}

async function writeAllAt(fh, buf, position) {
  let off = 0;
  while (off < buf.length) {
    const { bytesWritten } = await fh.write(buf, off, buf.length - off, position + off);
    off += bytesWritten;
  }
}

function toDosTimeDate(date) {
  const dosTime =
    ((date.getHours() & 0x1f) << 11) |
    ((date.getMinutes() & 0x3f) << 5) |
    ((date.getSeconds() >> 1) & 0x1f);
  const year = Math.max(1980, date.getFullYear()) - 1980;
  const dosDate =
    ((year & 0x7f) << 9) |
    (((date.getMonth() + 1) & 0x0f) << 5) |
    (date.getDate() & 0x1f);
  return { dosTime, dosDate };
}

async function createZipFromInventory(appDir, files, zipOutPath) {
  if (files.length > 0xffff) {
    throw new Error(`Too many files (${files.length}) for standard 32-bit ZIP`);
  }
  await fsp.mkdir(path.dirname(path.resolve(zipOutPath)), { recursive: true });
  const tempZip = `${zipOutPath}.tmp-${process.pid}-${Date.now()}-${crypto.randomBytes(4).toString('hex')}`;
  const fh = await fsp.open(tempZip, 'w');
  const cdRecords = [];
  let zipPos = 0;

  try {
    for (const entry of files) {
      if (entry.size >= 0xffffffff) {
        throw new Error(`File exceeds 4 GiB standard ZIP limit: ${entry.path}`);
      }
      const srcPath = path.join(appDir, ...entry.path.split('/'));
      const st = await fsp.lstat(srcPath);
      if (st.isSymbolicLink() || !st.isFile()) {
        throw new Error(`Refusing non-regular or symlink file when creating ZIP: ${entry.path}`);
      }
      const { dosTime, dosDate } = toDosTimeDate(st.mtime);
      const nameBuf = Buffer.from(entry.path, 'utf8');
      const method = entry.size === 0 ? 0 : 8;
      const localHeaderOffset = zipPos;

      const lfh = Buffer.alloc(30 + nameBuf.length);
      lfh.writeUInt32LE(0x04034b50, 0);
      lfh.writeUInt16LE(20, 4);
      lfh.writeUInt16LE(0x0800, 6);
      lfh.writeUInt16LE(method, 8);
      lfh.writeUInt16LE(dosTime, 10);
      lfh.writeUInt16LE(dosDate, 12);
      lfh.writeUInt16LE(nameBuf.length, 26);
      lfh.writeUInt16LE(0, 28);
      nameBuf.copy(lfh, 30);

      await writeAllAt(fh, lfh, zipPos);
      zipPos += lfh.length;

      let crc = 0;
      let uncompressedSize = 0;
      let compressedSize = 0;

      if (entry.size > 0) {
        const crcTap = new Transform({
          transform(chunk, _enc, cb) {
            crc = crc32Update(crc, chunk);
            uncompressedSize += chunk.length;
            cb(null, chunk);
          },
        });
        const sink = new Writable({
          write(chunk, _enc, cb) {
            writeAllAt(fh, chunk, zipPos)
              .then(() => {
                compressedSize += chunk.length;
                zipPos += chunk.length;
                cb();
              })
              .catch(cb);
          },
        });
        await pipeline(
          fs.createReadStream(srcPath, { highWaterMark: BLOCK_SIZE }),
          crcTap,
          zlib.createDeflateRaw({ level: 6 }),
          sink
        );
      }

      if (uncompressedSize !== entry.size) {
        throw new Error(`File size changed while zipping: ${entry.path}`);
      }
      if (compressedSize >= 0xffffffff || zipPos >= 0xffffffff) {
        throw new Error('ZIP archive exceeds 4 GiB standard ZIP limit');
      }

      const patch = Buffer.allocUnsafe(12);
      patch.writeUInt32LE(crc >>> 0, 0);
      patch.writeUInt32LE(compressedSize >>> 0, 4);
      patch.writeUInt32LE(uncompressedSize >>> 0, 8);
      await writeAllAt(fh, patch, localHeaderOffset + 14);

      cdRecords.push({
        nameBuf,
        method,
        dosTime,
        dosDate,
        crc: crc >>> 0,
        compressedSize,
        uncompressedSize,
        localHeaderOffset,
      });
    }

    const cdOffset = zipPos;
    for (const rec of cdRecords) {
      const cdfh = Buffer.alloc(46 + rec.nameBuf.length);
      cdfh.writeUInt32LE(0x02014b50, 0);
      cdfh.writeUInt16LE(20, 4);
      cdfh.writeUInt16LE(20, 6);
      cdfh.writeUInt16LE(0x0800, 8);
      cdfh.writeUInt16LE(rec.method, 10);
      cdfh.writeUInt16LE(rec.dosTime, 12);
      cdfh.writeUInt16LE(rec.dosDate, 14);
      cdfh.writeUInt32LE(rec.crc, 16);
      cdfh.writeUInt32LE(rec.compressedSize, 20);
      cdfh.writeUInt32LE(rec.uncompressedSize, 24);
      cdfh.writeUInt16LE(rec.nameBuf.length, 28);
      cdfh.writeUInt32LE(rec.localHeaderOffset >>> 0, 42);
      rec.nameBuf.copy(cdfh, 46);

      await writeAllAt(fh, cdfh, zipPos);
      zipPos += cdfh.length;
    }

    const cdSize = zipPos - cdOffset;
    if (cdOffset >= 0xffffffff || cdSize >= 0xffffffff) {
      throw new Error('Central directory exceeds 4 GiB standard ZIP limit');
    }

    const eocd = Buffer.alloc(22);
    eocd.writeUInt32LE(0x06054b50, 0);
    eocd.writeUInt16LE(cdRecords.length, 8);
    eocd.writeUInt16LE(cdRecords.length, 10);
    eocd.writeUInt32LE(cdSize >>> 0, 12);
    eocd.writeUInt32LE(cdOffset >>> 0, 16);
    await writeAllAt(fh, eocd, zipPos);

    await fh.close();
    await fsp.rename(tempZip, zipOutPath);
  } catch (err) {
    await fh.close().catch(() => {});
    await fsp.rm(tempZip, { force: true }).catch(() => {});
    throw err;
  }

  return hashFile(zipOutPath);
}

async function runKeygen(args) {
  const { values } = parseArgs({
    args,
    options: {
      private: { type: 'string' },
      public: { type: 'string' },
      force: { type: 'boolean', default: false },
      help: { type: 'boolean', short: 'h', default: false },
    },
    allowPositionals: false,
  });

  if (values.help || !values.private || !values.public) {
    console.log(
      'Usage: node scripts/build_update.mjs keygen --private <outside-repo.pem> --public <public.pem> [--force]'
    );
    if (!values.help) process.exitCode = 1;
    return;
  }

  assertOutsideRepo(values.private, '--private');
  assertNotInsideDist(values.private, '--private');
  assertNotInsideDist(values.public, '--public');

  if (normalizeCmp(resolveWithRealAncestor(values.private)) === normalizeCmp(resolveWithRealAncestor(values.public))) {
    throw new Error('--private and --public must be different file paths');
  }

  await assertNotSymlinkIfExists(values.private, '--private');
  await assertNotSymlinkIfExists(values.public, '--public');

  const { publicKey, privateKey } = crypto.generateKeyPairSync('ed25519', {
    publicKeyEncoding: { type: 'spki', format: 'pem' },
    privateKeyEncoding: { type: 'pkcs8', format: 'pem' },
  });

  await fsp.mkdir(path.dirname(path.resolve(values.private)), { recursive: true });
  await fsp.mkdir(path.dirname(path.resolve(values.public)), { recursive: true });

  const flag = values.force ? 'w' : 'wx';
  await fsp.writeFile(values.private, privateKey, { encoding: 'utf8', mode: 0o600, flag });
  await fsp.writeFile(values.public, publicKey, { encoding: 'utf8', mode: 0o644, flag });

  const spkiDer = crypto.createPublicKey(publicKey).export({ type: 'spki', format: 'der' });
  const keyFingerprint = crypto.createHash('sha256').update(spkiDer).digest('hex');

  console.log(JSON.stringify({
    privateKeyPath: path.resolve(values.private),
    publicKeyPath: path.resolve(values.public),
    keyFingerprint,
  }, null, 2));
}

function parseOldSpec(spec) {
  const eq = spec.indexOf('=');
  if (eq <= 0 || eq === spec.length - 1) {
    throw new Error(`Invalid --old format (expected <version>=<dir>): ${spec}`);
  }
  const fromVersion = spec.slice(0, eq).trim();
  const dir = spec.slice(eq + 1).trim();
  if (!VERSION_RE.test(fromVersion)) {
    throw new Error(`Invalid old version in --old: ${fromVersion}`);
  }
  return { fromVersion, dir };
}

async function runBuild(args) {
  const { values } = parseArgs({
    args,
    options: {
      version: { type: 'string' },
      'app-dir': { type: 'string' },
      'private-key': { type: 'string' },
      'out-dir': { type: 'string' },
      'full-zip': { type: 'string' },
      notes: { type: 'string' },
      'notes-file': { type: 'string' },
      old: { type: 'string', multiple: true, default: [] },
      help: { type: 'boolean', short: 'h', default: false },
    },
    allowPositionals: false,
  });

  if (values.help || !values.version || !values['app-dir'] || !values['private-key']) {
    console.log(
      [
        'Usage: node scripts/build_update.mjs build \\',
        '  --version <X.Y.Z> \\',
        '  --app-dir <packaged-app-dir> \\',
        '  --private-key <outside-repo.pem> \\',
        '  [--out-dir <release-assets/X.Y.Z>] \\',
        '  [--full-zip <existing-or-output.zip>] \\',
        '  [--notes <text> | --notes-file <notes.txt>] \\',
        '  [--old <X.Y.Z=old-dir>] (up to 3)',
      ].join('\n')
    );
    if (!values.help) process.exitCode = 1;
    return;
  }

  const version = values.version.trim();
  if (!VERSION_RE.test(version)) {
    throw new Error(`Invalid --version: ${version}`);
  }
  if (values.notes !== undefined && values['notes-file'] !== undefined) {
    throw new Error('Specify either --notes or --notes-file, not both');
  }
  if (values.old.length > MAX_OLD_VERSIONS) {
    throw new Error(`At most ${MAX_OLD_VERSIONS} --old directories are allowed, got ${values.old.length}`);
  }

  const appDir = path.resolve(values['app-dir']);
  const outDir = path.resolve(values['out-dir'] || path.join(REPO_ROOT, 'release-assets', version));
  const privateKeyPath = path.resolve(values['private-key']);

  assertOutsideRepo(privateKeyPath, '--private-key');
  assertNotInsideDist(privateKeyPath, '--private-key');
  assertNotInsideDist(outDir, '--out-dir');

  if (isInsideOrEqual(outDir, appDir) || isInsideOrEqual(appDir, outDir)) {
    throw new Error('--out-dir and --app-dir must not overlap');
  }

  const keyStat = await fsp.lstat(privateKeyPath);
  if (keyStat.isSymbolicLink() || !keyStat.isFile()) {
    throw new Error(`--private-key must be a regular non-symlink file: ${privateKeyPath}`);
  }
  const privateKeyObj = crypto.createPrivateKey(await fsp.readFile(privateKeyPath, 'utf8'));
  if (privateKeyObj.asymmetricKeyType !== 'ed25519') {
    throw new Error(`Expected ed25519 private key, got ${privateKeyObj.asymmetricKeyType}`);
  }

  // Refuse to sign a release that installed clients could not authenticate.
  const archivePath = path.join(appDir, 'resources', 'app.asar');
  const asar = require('@electron/asar');
  const packagedKey = crypto.createPublicKey(asar.extractFile(archivePath, 'desktop/update-public.pem'));
  if (!packagedKey.equals(crypto.createPublicKey(privateKeyObj))) {
    throw new Error('Signing key does not match the embedded update key');
  }
  if (JSON.parse(asar.extractFile(archivePath, 'package.json').toString('utf8')).version !== version) {
    throw new Error('Packaged application version does not match --version');
  }
  let notes = values.notes ?? '';
  if (values['notes-file'] !== undefined) {
    const notesStat = await fsp.lstat(values['notes-file']);
    if (notesStat.isSymbolicLink() || !notesStat.isFile()) {
      throw new Error(`--notes-file must be a regular non-symlink file: ${values['notes-file']}`);
    }
    notes = await fsp.readFile(values['notes-file'], 'utf8');
  }

  const oldSpecs = [];
  const seenOldVersions = new Set();
  for (const rawOld of values.old) {
    const parsed = parseOldSpec(rawOld);
    if (parsed.fromVersion === version) {
      throw new Error(`--old version cannot equal target version ${version}`);
    }
    if (seenOldVersions.has(parsed.fromVersion)) {
      throw new Error(`Duplicate --old version: ${parsed.fromVersion}`);
    }
    const oldResolved = path.resolve(parsed.dir);
    if (isInsideOrEqual(outDir, oldResolved) || isInsideOrEqual(oldResolved, outDir)) {
      throw new Error(`--out-dir must not overlap --old directory: ${oldResolved}`);
    }
    seenOldVersions.add(parsed.fromVersion);
    oldSpecs.push({ fromVersion: parsed.fromVersion, dir: oldResolved });
  }

  await fsp.mkdir(outDir, { recursive: true });

  // 1. Inventory target packaged app directory (ignores root installer files)
  const files = await inventory(appDir);
  const targetBuildId = buildId(files);

  // 2. Locate or build full ZIP
  const zipPath = path.resolve(
    values['full-zip'] || path.join(outDir, `invoice-workbench-${version}-win32-x64.zip`)
  );
  const existingZipStat = await assertNotSymlinkIfExists(zipPath, '--full-zip');
  let fullZipInfo;
  if (existingZipStat) {
    if (!existingZipStat.isFile()) {
      throw new Error(`--full-zip exists but is not a regular file: ${zipPath}`);
    }
    fullZipInfo = await hashFile(zipPath);
  } else {
    assertNotInsideDist(zipPath, '--full-zip output');
    if (isInsideOrEqual(zipPath, appDir)) {
      throw new Error(`--full-zip output must not be written inside --app-dir: ${zipPath}`);
    }
    fullZipInfo = await createZipFromInventory(appDir, files, zipPath);
  }

  // 3. Build up to 3 delta patches
  const deltas = [];
  const seenFromBuilds = new Set();
  const artifactHashes = [
    { name: path.basename(zipPath), sha256: fullZipInfo.sha256 },
  ];

  for (const oldSpec of oldSpecs) {
    const deltaName = `delta-${oldSpec.fromVersion}-to-${version}.bin`;
    const deltaPath = path.join(outDir, deltaName);
    const deltaRes = await makeDelta(oldSpec.dir, appDir, deltaPath);
    if (seenFromBuilds.has(deltaRes.fromBuild)) {
      throw new Error(`Duplicate baseline buildId across --old directories: ${deltaRes.fromBuild}`);
    }
    seenFromBuilds.add(deltaRes.fromBuild);
    deltas.push({
      fromVersion: oldSpec.fromVersion,
      fromBuild: deltaRes.fromBuild,
      sha256: deltaRes.sha256,
      size: deltaRes.size,
      name: deltaName,
    });
    artifactHashes.push({ name: deltaName, sha256: deltaRes.sha256 });
  }

  // 4. Build, sign, and self-verify manifest
  const manifest = {
    schemaVersion: 1,
    version,
    platform: 'win32-x64',
    buildId: targetBuildId,
    files,
    notes,
    fullSize: fullZipInfo.size,
    deltas,
  };
  const manifestRawBuffer = Buffer.from(`${JSON.stringify(manifest, null, 2)}\n`, 'utf8');
  if (manifestRawBuffer.length > 1024 * 1024) throw new Error('Manifest exceeds the desktop check limit');
  const signatureBuffer = crypto.sign(null, manifestRawBuffer, privateKeyObj);
  if (signatureBuffer.length !== 64) {
    throw new Error(`Unexpected Ed25519 signature length: ${signatureBuffer.length}`);
  }
  const derivedPublicPem = crypto.createPublicKey(privateKeyObj).export({ type: 'spki', format: 'pem' });
  verifyManifest(manifestRawBuffer, signatureBuffer, derivedPublicPem);

  const manifestPath = path.join(outDir, 'update-manifest.json');
  const sigPath = path.join(outDir, 'update-manifest.sig');
  await fsp.writeFile(manifestPath, manifestRawBuffer);
  await fsp.writeFile(sigPath, signatureBuffer);

  artifactHashes.push({
    name: 'update-manifest.json',
    sha256: crypto.createHash('sha256').update(manifestRawBuffer).digest('hex'),
  });
  artifactHashes.push({
    name: 'update-manifest.sig',
    sha256: crypto.createHash('sha256').update(signatureBuffer).digest('hex'),
  });

  // 5. Write complete SHA-256 record
  artifactHashes.sort((a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0));
  const shaRecordText = `${artifactHashes.map((a) => `${a.sha256}  ${a.name}`).join('\n')}\n`;
  const shaRecordPath = path.join(outDir, `SHA256SUMS-${version}.sha256`);
  await fsp.writeFile(shaRecordPath, shaRecordText, 'utf8');

  console.log(JSON.stringify({
    version,
    buildId: targetBuildId,
    outDir,
    fullZip: zipPath,
    fullSize: fullZipInfo.size,
    fullSha256: fullZipInfo.sha256,
    manifest: manifestPath,
    signature: sigPath,
    sha256Record: shaRecordPath,
    deltas: deltas.map((d) => ({ name: d.name, size: d.size, sha256: d.sha256 })),
  }, null, 2));
}

function printHelp() {
  console.log(
    [
      'Usage: node scripts/build_update.mjs <command> [options]',
      '',
      'Commands:',
      '  keygen   Generate an Ed25519 keypair (private key strictly outside repo)',
      '  build    Build manifest, 64-byte signature, deltas (max 3), ZIP, and SHA256SUMS',
      '',
      'Run `node scripts/build_update.mjs <command> --help` for options.',
    ].join('\n')
  );
}

async function main() {
  const [subcommand, ...rest] = process.argv.slice(2);
  if (!subcommand || subcommand === '-h' || subcommand === '--help') {
    printHelp();
    return;
  }
  if (subcommand === 'keygen') {
    await runKeygen(rest);
  } else if (subcommand === 'build') {
    await runBuild(rest);
  } else {
    printHelp();
    process.exitCode = 1;
  }
}

main().catch((err) => {
  console.error(err instanceof Error ? err.message : String(err));
  process.exitCode = 1;
});
