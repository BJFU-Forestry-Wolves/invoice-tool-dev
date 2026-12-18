'use strict';

const crypto = require('node:crypto');
// Electron otherwise treats a distribution's app.asar as a virtual directory.
const fs = process.versions.electron ? require('original-fs') : require('node:fs');
const fsp = fs.promises;
const path = require('node:path');
const { Readable, Transform } = require('node:stream');
const { pipeline } = require('node:stream/promises');
const zlib = require('node:zlib');

const BLOCK_SIZE = 65536; // 64 KiB fixed chunk size
const HEADER_SIZE = 82;
const MAGIC = Buffer.from('INVUPD01', 'ascii');
const DELTA_FORMAT_VERSION = 1;
const CODEC_GZIP = 1;

const OP_HEADER = 0x00;
const OP_FILE = 0x01;
const OP_COPY = 0x02;
const OP_DATA = 0x03;
const OP_END_FILE = 0x04;
const OP_END = 0x05;

const MAX_DATA_OP = 1024 * 1024; // 1 MiB literal record limit
const MAX_COPY_OP = 16 * 1024 * 1024; // 16 MiB copy record limit
const MAX_MANIFEST_BYTES = 64 * 1024 * 1024;
const MAX_PATH_LENGTH = 4096;
const MAX_SEGMENT_LENGTH = 255;
const MAX_OLD_HANDLE_CACHE = 16;

const IGNORED_ROOT_NAMES = new Set(['.invoice-electron-install', '卸载工作台.exe']);
const RESERVED_WIN_NAMES = new Set([
  'CON', 'PRN', 'AUX', 'NUL',
  'COM1', 'COM2', 'COM3', 'COM4', 'COM5', 'COM6', 'COM7', 'COM8', 'COM9',
  'LPT1', 'LPT2', 'LPT3', 'LPT4', 'LPT5', 'LPT6', 'LPT7', 'LPT8', 'LPT9',
  'CONIN$', 'CONOUT$',
]);

const SHA256_HEX_RE = /^[0-9a-f]{64}$/;
const VERSION_RE = /^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?$/;
const INVALID_WIN_CHARS_RE = /[<>:"|?*]/;
const utf8Decoder = new TextDecoder('utf-8', { fatal: true });

function isInsideResolved(rootResolved, targetResolved) {
  const prefix = rootResolved.endsWith(path.sep) ? rootResolved : rootResolved + path.sep;
  if (process.platform === 'win32') {
    return targetResolved.toLowerCase().startsWith(prefix.toLowerCase());
  }
  return targetResolved.startsWith(prefix);
}

function isSameOrNested(pathA, pathB) {
  const a = path.resolve(pathA);
  const b = path.resolve(pathB);
  const normA = process.platform === 'win32' ? a.toLowerCase() : a;
  const normB = process.platform === 'win32' ? b.toLowerCase() : b;
  if (normA === normB) return true;
  const prefA = normA.endsWith(path.sep) ? normA : normA + path.sep;
  const prefB = normB.endsWith(path.sep) ? normB : normB + path.sep;
  return normB.startsWith(prefA) || normA.startsWith(prefB);
}

function assertSafeSegment(segment) {
  if (typeof segment !== 'string' || segment.length === 0) {
    throw new Error('Invalid empty path segment');
  }
  if (segment.length > MAX_SEGMENT_LENGTH) {
    throw new Error(`Path segment exceeds ${MAX_SEGMENT_LENGTH} characters: ${segment}`);
  }
  if (segment === '.' || segment === '..') {
    throw new Error(`Path traversal segment is not allowed: ${segment}`);
  }
  for (let i = 0; i < segment.length; i += 1) {
    const code = segment.charCodeAt(i);
    if (code < 0x20 || code === 0x7f) {
      throw new Error(`Control character in path segment: ${JSON.stringify(segment)}`);
    }
  }
  if (segment.includes('/') || segment.includes('\\') || INVALID_WIN_CHARS_RE.test(segment)) {
    throw new Error(`Invalid Windows character or ADS/drive delimiter in segment: ${segment}`);
  }
  if (segment.endsWith(' ') || segment.endsWith('.')) {
    throw new Error(`Trailing space or dot is not allowed in segment: ${JSON.stringify(segment)}`);
  }
  const base = segment.split('.')[0].toUpperCase();
  if (RESERVED_WIN_NAMES.has(base)) {
    throw new Error(`Reserved Windows device name in path: ${segment}`);
  }
}

function assertSafeRelPath(relPath) {
  if (typeof relPath !== 'string' || relPath.length === 0 || relPath.length > MAX_PATH_LENGTH) {
    throw new Error('Invalid relative path');
  }
  if (relPath.startsWith('/') || relPath.endsWith('/') || relPath.includes('\\') || relPath.includes('//')) {
    throw new Error(`Unsafe relative POSIX path: ${relPath}`);
  }
  const segments = relPath.split('/');
  for (const seg of segments) {
    assertSafeSegment(seg);
  }
}

function assertNoPathCollisions(filePaths, extraDirPaths = []) {
  const seenFiles = new Set();
  const seenDirs = new Set();

  for (const dirPath of extraDirPaths) {
    const lowerDir = dirPath.toLowerCase();
    const parts = lowerDir.split('/');
    let prefix = '';
    for (const part of parts) {
      prefix = prefix ? `${prefix}/${part}` : part;
      seenDirs.add(prefix);
    }
  }

  for (const filePath of filePaths) {
    const lower = filePath.toLowerCase();
    if (seenFiles.has(lower)) {
      throw new Error(`Case-insensitive or duplicate file path collision: ${filePath}`);
    }
    seenFiles.add(lower);

    const parts = lower.split('/');
    let prefix = '';
    for (let i = 0; i < parts.length - 1; i += 1) {
      prefix = prefix ? `${prefix}/${parts[i]}` : parts[i];
      seenDirs.add(prefix);
    }
  }

  for (const fileLower of seenFiles) {
    if (seenDirs.has(fileLower)) {
      throw new Error(`File path collides with directory path: ${fileLower}`);
    }
  }
}

async function hashFileStream(filePath, expectedSize) {
  const hash = crypto.createHash('sha256');
  let bytesRead = 0;
  const stream = fs.createReadStream(filePath, { highWaterMark: BLOCK_SIZE });
  for await (const chunk of stream) {
    bytesRead += chunk.length;
    hash.update(chunk);
  }
  if (expectedSize !== undefined && bytesRead !== expectedSize) {
    throw new Error(`File changed while hashing: ${filePath}`);
  }
  return { size: bytesRead, sha256: hash.digest('hex') };
}

async function assertRealDirectory(dirPath, label) {
  if (typeof dirPath !== 'string' || dirPath.length === 0) {
    throw new Error(`${label} must be a non-empty directory path`);
  }
  const st = await fsp.lstat(dirPath);
  if (st.isSymbolicLink() || !st.isDirectory()) {
    throw new Error(`${label} must be a real directory (symlinks/reparse points rejected): ${dirPath}`);
  }
}

/**
 * Scan root directory recursively, enforce Windows path & symlink safety,
 * ignore only root-level installer files, and return sorted [{path, size, sha256}].
 */
async function inventory(root) {
  await assertRealDirectory(root, 'root');
  const resolvedRoot = path.resolve(root);
  const stack = [{ fullDir: resolvedRoot, relDir: '' }];
  const entries = [];
  const dirPaths = [];

  while (stack.length > 0) {
    const { fullDir, relDir } = stack.pop();
    const dirents = await fsp.readdir(fullDir, { withFileTypes: true });
    for (const dirent of dirents) {
      if (relDir === '' && IGNORED_ROOT_NAMES.has(dirent.name.toLowerCase())) {
        continue;
      }
      if (dirent.isSymbolicLink()) {
        throw new Error(`Symlink or reparse point is not allowed: ${path.join(fullDir, dirent.name)}`);
      }
      assertSafeSegment(dirent.name);
      const relPath = relDir ? `${relDir}/${dirent.name}` : dirent.name;
      assertSafeRelPath(relPath);

      const fullPath = path.join(fullDir, dirent.name);
      const resolvedChild = path.resolve(fullPath);
      if (!isInsideResolved(resolvedRoot, resolvedChild)) {
        throw new Error(`Path escapes root boundary: ${relPath}`);
      }

      const st = await fsp.lstat(fullPath);
      if (st.isSymbolicLink()) {
        throw new Error(`Symlink or reparse point is not allowed: ${relPath}`);
      }
      if (st.isDirectory()) {
        dirPaths.push(relPath);
        stack.push({ fullDir: fullPath, relDir: relPath });
      } else if (st.isFile()) {
        const { size, sha256 } = await hashFileStream(fullPath, st.size);
        entries.push({ path: relPath, size, sha256 });
      } else {
        throw new Error(`Unsupported filesystem entry type: ${relPath}`);
      }
    }
  }

  entries.sort((a, b) => (a.path < b.path ? -1 : a.path > b.path ? 1 : 0));
  assertNoPathCollisions(entries.map((e) => e.path), dirPaths);
  return entries;
}

/**
 * Synchronously compute buildId as SHA-256 hex of JSON.stringify(files).
 */
function buildId(files) {
  if (!Array.isArray(files)) {
    throw new TypeError('files must be an array');
  }
  return crypto.createHash('sha256').update(JSON.stringify(files)).digest('hex');
}

function validateDeltaMeta(delta, targetVersion) {
  if (!delta || typeof delta !== 'object' || Array.isArray(delta)) {
    throw new Error('Invalid delta metadata entry');
  }
  if (typeof delta.fromVersion !== 'string' || !VERSION_RE.test(delta.fromVersion)) {
    throw new Error(`Invalid delta.fromVersion: ${delta.fromVersion}`);
  }
  if (typeof delta.fromBuild !== 'string' || !SHA256_HEX_RE.test(delta.fromBuild)) {
    throw new Error(`Invalid delta.fromBuild: ${delta.fromBuild}`);
  }
  if (typeof delta.sha256 !== 'string' || !SHA256_HEX_RE.test(delta.sha256)) {
    throw new Error(`Invalid delta.sha256: ${delta.sha256}`);
  }
  if (typeof delta.size !== 'number' || !Number.isSafeInteger(delta.size) || delta.size <= 0) {
    throw new Error(`Invalid delta.size: ${delta.size}`);
  }
  const expectedName = `delta-${delta.fromVersion}-to-${targetVersion}.bin`;
  if (typeof delta.name !== 'string' || delta.name !== expectedName) {
    throw new Error(`Invalid delta.name: expected ${expectedName}, got ${delta.name}`);
  }
  assertSafeSegment(delta.name);
}

function validateManifest(manifest) {
  if (!manifest || typeof manifest !== 'object' || Array.isArray(manifest)) {
    throw new Error('Manifest must be a JSON object');
  }
  if (manifest.schemaVersion !== 1) {
    throw new Error(`Unsupported manifest schemaVersion: ${manifest.schemaVersion}`);
  }
  if (typeof manifest.version !== 'string' || !VERSION_RE.test(manifest.version)) {
    throw new Error(`Invalid manifest version: ${manifest.version}`);
  }
  if (manifest.platform !== 'win32-x64') {
    throw new Error(`Unsupported manifest platform: ${manifest.platform}`);
  }
  if (typeof manifest.buildId !== 'string' || !SHA256_HEX_RE.test(manifest.buildId)) {
    throw new Error('Invalid manifest buildId');
  }
  if (!Array.isArray(manifest.files)) {
    throw new Error('manifest.files must be an array');
  }

  let prevPath = null;
  const filePaths = [];
  for (const entry of manifest.files) {
    if (!entry || typeof entry !== 'object' || Array.isArray(entry)) {
      throw new Error('Invalid entry in manifest.files');
    }
    assertSafeRelPath(entry.path);
    if (prevPath !== null && !(prevPath < entry.path)) {
      throw new Error(`manifest.files is not strictly sorted ascending near ${entry.path}`);
    }
    prevPath = entry.path;
    if (typeof entry.size !== 'number' || !Number.isSafeInteger(entry.size) || entry.size < 0) {
      throw new Error(`Invalid file size for ${entry.path}`);
    }
    if (typeof entry.sha256 !== 'string' || !SHA256_HEX_RE.test(entry.sha256)) {
      throw new Error(`Invalid file sha256 for ${entry.path}`);
    }
    filePaths.push(entry.path);
  }
  assertNoPathCollisions(filePaths);

  if (buildId(manifest.files) !== manifest.buildId) {
    throw new Error('manifest.buildId does not match manifest.files');
  }
  if (typeof manifest.notes !== 'string') {
    throw new Error('manifest.notes must be a string');
  }
  if (typeof manifest.fullSize !== 'number' || !Number.isSafeInteger(manifest.fullSize) || manifest.fullSize < 0) {
    throw new Error(`Invalid manifest.fullSize: ${manifest.fullSize}`);
  }
  if (!Array.isArray(manifest.deltas)) {
    throw new Error('manifest.deltas must be an array');
  }

  const seenBuilds = new Set();
  const seenNames = new Set();
  for (const d of manifest.deltas) {
    validateDeltaMeta(d, manifest.version);
    if (seenBuilds.has(d.fromBuild) || seenNames.has(d.name)) {
      throw new Error(`Duplicate delta entry in manifest: ${d.name}`);
    }
    seenBuilds.add(d.fromBuild);
    seenNames.add(d.name);
  }
  return manifest;
}

/**
 * Synchronously verify raw manifest JSON bytes with a 64-byte Ed25519 signature
 * and SPKI public key PEM, validate schema/fields, and return the manifest object.
 */
function verifyManifest(rawBuffer, signatureBuffer, publicKeyPem) {
  if (!(rawBuffer instanceof Uint8Array) || rawBuffer.byteLength === 0 || rawBuffer.byteLength > MAX_MANIFEST_BYTES) {
    throw new Error('rawBuffer must be a non-empty Buffer/Uint8Array within size limit');
  }
  if (!(signatureBuffer instanceof Uint8Array) || signatureBuffer.byteLength !== 64) {
    throw new Error('signatureBuffer must be exactly 64 bytes');
  }
  const rawBuf = Buffer.isBuffer(rawBuffer)
    ? rawBuffer
    : Buffer.from(rawBuffer.buffer, rawBuffer.byteOffset, rawBuffer.byteLength);
  const sigBuf = Buffer.isBuffer(signatureBuffer)
    ? signatureBuffer
    : Buffer.from(signatureBuffer.buffer, signatureBuffer.byteOffset, signatureBuffer.byteLength);

  const keyObj = crypto.createPublicKey(publicKeyPem);
  if (keyObj.asymmetricKeyType !== 'ed25519') {
    throw new Error(`Expected ed25519 public key, got ${keyObj.asymmetricKeyType}`);
  }
  if (!crypto.verify(null, rawBuf, keyObj, sigBuf)) {
    throw new Error('Manifest Ed25519 signature verification failed');
  }

  const text = utf8Decoder.decode(rawBuf);
  const manifest = JSON.parse(text);
  return validateManifest(manifest);
}

function buildDeltaHeader(fromBuildHex, toBuildHex) {
  const header = Buffer.alloc(HEADER_SIZE);
  MAGIC.copy(header, 0);
  header.writeUInt16BE(DELTA_FORMAT_VERSION, 8);
  header.writeUInt32BE(BLOCK_SIZE, 10);
  Buffer.from(fromBuildHex, 'hex').copy(header, 14);
  Buffer.from(toBuildHex, 'hex').copy(header, 46);
  header.writeUInt8(CODEC_GZIP, 78);
  return header;
}

function parseDeltaHeader(header) {
  if (header.length !== HEADER_SIZE) {
    throw new Error('Invalid delta header size');
  }
  if (!header.subarray(0, 8).equals(MAGIC)) {
    throw new Error('Invalid delta magic header');
  }
  const version = header.readUInt16BE(8);
  if (version !== DELTA_FORMAT_VERSION) {
    throw new Error(`Unsupported delta format version: ${version}`);
  }
  const blockSize = header.readUInt32BE(10);
  if (blockSize !== BLOCK_SIZE) {
    throw new Error(`Unexpected delta block size: ${blockSize}`);
  }
  const fromBuild = header.subarray(14, 46).toString('hex');
  const toBuild = header.subarray(46, 78).toString('hex');
  const codec = header.readUInt8(78);
  if (codec !== CODEC_GZIP) {
    throw new Error(`Unsupported delta compression codec: ${codec}`);
  }
  return { fromBuild, toBuild, blockSize, codec };
}

async function indexOldBlocks(oldRoot, oldInv) {
  const oldShaMap = new Map();
  const blockMap = new Map();
  const chunkBuf = Buffer.allocUnsafe(BLOCK_SIZE);

  for (let fileIdx = 0; fileIdx < oldInv.length; fileIdx += 1) {
    const entry = oldInv[fileIdx];
    const shaKey = `${entry.size}:${entry.sha256}`;
    if (!oldShaMap.has(shaKey)) {
      oldShaMap.set(shaKey, fileIdx);
    }
    if (entry.size === 0) continue;

    const fullPath = path.join(oldRoot, ...entry.path.split('/'));
    const fh = await fsp.open(fullPath, 'r');
    try {
      let offset = 0;
      while (offset < entry.size) {
        const toRead = Math.min(BLOCK_SIZE, entry.size - offset);
        let filled = 0;
        while (filled < toRead) {
          const { bytesRead } = await fh.read(chunkBuf, filled, toRead - filled, offset + filled);
          if (bytesRead === 0) {
            throw new Error(`Unexpected EOF while indexing ${entry.path}`);
          }
          filled += bytesRead;
        }
        const chunkDigest = crypto.createHash('sha256').update(chunkBuf.subarray(0, filled)).digest('hex');
        if (!blockMap.has(chunkDigest)) {
          blockMap.set(chunkDigest, { fileIdx, offset, len: filled });
        }
        offset += filled;
      }
    } finally {
      await fh.close();
    }
  }
  return { oldShaMap, blockMap };
}

function encodeCopyRecord(fileIdx, offset, length) {
  const buf = Buffer.allocUnsafe(17);
  buf.writeUInt8(OP_COPY, 0);
  buf.writeUInt32BE(fileIdx, 1);
  buf.writeBigUInt64BE(BigInt(offset), 5);
  buf.writeUInt32BE(length, 13);
  return buf;
}

function encodeFileHeaderRecord(entry) {
  const pathBuf = Buffer.from(entry.path, 'utf8');
  if (pathBuf.length > 0xffff) {
    throw new Error(`Path UTF-8 length exceeds uint16 limit: ${entry.path}`);
  }
  const buf = Buffer.allocUnsafe(1 + 2 + pathBuf.length + 8 + 32);
  let pos = 0;
  buf.writeUInt8(OP_FILE, pos); pos += 1;
  buf.writeUInt16BE(pathBuf.length, pos); pos += 2;
  pathBuf.copy(buf, pos); pos += pathBuf.length;
  buf.writeBigUInt64BE(BigInt(entry.size), pos); pos += 8;
  Buffer.from(entry.sha256, 'hex').copy(buf, pos);
  return buf;
}

async function* generateDeltaRecords(newRoot, oldInv, newInv, oldShaMap, blockMap) {
  const preamble = Buffer.allocUnsafe(9);
  preamble.writeUInt8(OP_HEADER, 0);
  preamble.writeUInt32BE(oldInv.length, 1);
  preamble.writeUInt32BE(newInv.length, 5);
  yield preamble;

  const endFileBuf = Buffer.from([OP_END_FILE]);
  const readBuf = Buffer.allocUnsafe(BLOCK_SIZE);

  for (const entry of newInv) {
    yield encodeFileHeaderRecord(entry);
    if (entry.size === 0) {
      yield endFileBuf;
      continue;
    }

    const wholeIdx = oldShaMap.get(`${entry.size}:${entry.sha256}`);
    if (wholeIdx !== undefined) {
      let off = 0;
      while (off < entry.size) {
        const len = Math.min(MAX_COPY_OP, entry.size - off);
        yield encodeCopyRecord(wholeIdx, off, len);
        off += len;
      }
      yield endFileBuf;
      continue;
    }

    const fullPath = path.join(newRoot, ...entry.path.split('/'));
    const fh = await fsp.open(fullPath, 'r');
    const fileHasher = crypto.createHash('sha256');
    let copyRun = null;
    let dataChunks = [];
    let dataBytes = 0;

    const flushCopy = () => {
      if (!copyRun) return null;
      const rec = encodeCopyRecord(copyRun.fileIdx, copyRun.offset, copyRun.len);
      copyRun = null;
      return rec;
    };

    const flushData = () => {
      if (dataBytes === 0) return null;
      const header = Buffer.allocUnsafe(5);
      header.writeUInt8(OP_DATA, 0);
      header.writeUInt32BE(dataBytes, 1);
      const out = Buffer.concat([header, ...dataChunks], 5 + dataBytes);
      dataChunks = [];
      dataBytes = 0;
      return out;
    };

    try {
      let offset = 0;
      while (offset < entry.size) {
        const toRead = Math.min(BLOCK_SIZE, entry.size - offset);
        let filled = 0;
        while (filled < toRead) {
          const { bytesRead } = await fh.read(readBuf, filled, toRead - filled, offset + filled);
          if (bytesRead === 0) {
            throw new Error(`Unexpected EOF while reading ${entry.path}`);
          }
          filled += bytesRead;
        }
        const chunk = readBuf.subarray(0, filled);
        fileHasher.update(chunk);
        const chunkDigest = crypto.createHash('sha256').update(chunk).digest('hex');
        const match = blockMap.get(chunkDigest);

        if (match && match.len === filled) {
          const dataRec = flushData();
          if (dataRec) yield dataRec;

          if (
            copyRun &&
            copyRun.fileIdx === match.fileIdx &&
            copyRun.offset + copyRun.len === match.offset &&
            copyRun.len + match.len <= MAX_COPY_OP
          ) {
            copyRun.len += match.len;
          } else {
            const copyRec = flushCopy();
            if (copyRec) yield copyRec;
            copyRun = { fileIdx: match.fileIdx, offset: match.offset, len: match.len };
          }
        } else {
          const copyRec = flushCopy();
          if (copyRec) yield copyRec;

          if (dataBytes + filled > MAX_DATA_OP) {
            const dataRec = flushData();
            if (dataRec) yield dataRec;
          }
          dataChunks.push(Buffer.from(chunk));
          dataBytes += filled;
        }
        offset += filled;
      }

      if (fileHasher.digest('hex') !== entry.sha256) {
        throw new Error(`Source file modified during delta creation: ${entry.path}`);
      }
      const remCopy = flushCopy();
      if (remCopy) yield remCopy;
      const remData = flushData();
      if (remData) yield remData;
      yield endFileBuf;
    } finally {
      await fh.close();
    }
  }

  yield Buffer.from([OP_END]);
}

/**
 * Create a 64 KiB fixed-block gzip-compressed binary delta from oldRoot to newRoot.
 * Returns { fromBuild, sha256, size }.
 */
async function makeDelta(oldRoot, newRoot, outputFile) {
  if (typeof outputFile !== 'string' || outputFile.length === 0) {
    throw new Error('outputFile must be a non-empty path');
  }
  const oldInv = await inventory(oldRoot);
  const newInv = await inventory(newRoot);
  const fromBuild = buildId(oldInv);
  const toBuild = buildId(newInv);

  const { oldShaMap, blockMap } = await indexOldBlocks(oldRoot, oldInv);
  const outDir = path.dirname(path.resolve(outputFile));
  await fsp.mkdir(outDir, { recursive: true });

  const tempFile = `${outputFile}.tmp-${process.pid}-${Date.now()}-${crypto.randomBytes(4).toString('hex')}`;
  const header = buildDeltaHeader(fromBuild, toBuild);
  const outHash = crypto.createHash('sha256').update(header);
  let outSize = header.length;

  try {
    await fsp.writeFile(tempFile, header);
    const writeStream = fs.createWriteStream(tempFile, { flags: 'a', highWaterMark: BLOCK_SIZE });
    const hashCounter = new Transform({
      transform(chunk, _encoding, callback) {
        outHash.update(chunk);
        outSize += chunk.length;
        callback(null, chunk);
      },
    });
    const source = Readable.from(generateDeltaRecords(newRoot, oldInv, newInv, oldShaMap, blockMap));
    const gzip = zlib.createGzip({ level: 6 });

    await pipeline(source, gzip, hashCounter, writeStream);
    await fsp.rename(tempFile, outputFile);
    return {
      fromBuild,
      sha256: outHash.digest('hex'),
      size: outSize,
    };
  } catch (err) {
    await fsp.rm(tempFile, { force: true }).catch(() => {});
    throw err;
  }
}

class StreamByteReader {
  constructor(readable, maxBytes) {
    this.iterator = readable[Symbol.asyncIterator]();
    this.maxBytes = maxBytes;
    this.totalRead = 0;
    this.chunks = [];
    this.headOffset = 0;
    this.buffered = 0;
    this.done = false;
  }

  async _pull() {
    if (this.done) return false;
    const { value, done } = await this.iterator.next();
    if (done) {
      this.done = true;
      return false;
    }
    const buf = Buffer.isBuffer(value) ? value : Buffer.from(value);
    if (buf.length === 0) return this._pull();
    this.totalRead += buf.length;
    if (this.totalRead > this.maxBytes) {
      throw new Error(`Delta decompressed stream exceeded safe limit (${this.maxBytes} bytes)`);
    }
    this.chunks.push(buf);
    this.buffered += buf.length;
    return true;
  }

  async readExact(n) {
    if (n === 0) return Buffer.alloc(0);
    while (this.buffered < n) {
      const ok = await this._pull();
      if (!ok) {
        throw new Error('Unexpected end of compressed delta stream');
      }
    }
    const first = this.chunks[0];
    const avail = first.length - this.headOffset;
    if (avail >= n) {
      const slice = first.subarray(this.headOffset, this.headOffset + n);
      this.headOffset += n;
      this.buffered -= n;
      if (this.headOffset === first.length) {
        this.chunks.shift();
        this.headOffset = 0;
      }
      return slice;
    }
    const out = Buffer.allocUnsafe(n);
    let written = 0;
    while (written < n) {
      const head = this.chunks[0];
      const take = Math.min(n - written, head.length - this.headOffset);
      head.copy(out, written, this.headOffset, this.headOffset + take);
      written += take;
      this.headOffset += take;
      this.buffered -= take;
      if (this.headOffset === head.length) {
        this.chunks.shift();
        this.headOffset = 0;
      }
    }
    return out;
  }

  async readUInt8() {
    return (await this.readExact(1)).readUInt8(0);
  }

  async readUInt16BE() {
    return (await this.readExact(2)).readUInt16BE(0);
  }

  async readUInt32BE() {
    return (await this.readExact(4)).readUInt32BE(0);
  }

  async readBigUInt64BE() {
    return (await this.readExact(8)).readBigUInt64BE(0);
  }

  async assertEof() {
    if (this.buffered > 0) {
      throw new Error('Unexpected trailing bytes after OP_END in delta stream');
    }
    if (await this._pull()) {
      throw new Error('Unexpected trailing data after OP_END in delta stream');
    }
  }
}

class OldFileHandleCache {
  constructor(oldRoot, oldInv) {
    this.oldRoot = oldRoot;
    this.oldInv = oldInv;
    this.handles = new Map();
  }

  async getHandle(fileIdx) {
    if (this.handles.has(fileIdx)) {
      const fh = this.handles.get(fileIdx);
      this.handles.delete(fileIdx);
      this.handles.set(fileIdx, fh);
      return fh;
    }
    if (this.handles.size >= MAX_OLD_HANDLE_CACHE) {
      const oldestKey = this.handles.keys().next().value;
      const oldestFh = this.handles.get(oldestKey);
      this.handles.delete(oldestKey);
      await oldestFh.close().catch(() => {});
    }
    const relPath = this.oldInv[fileIdx].path;
    const fullPath = path.join(this.oldRoot, ...relPath.split('/'));
    const fh = await fsp.open(fullPath, 'r');
    this.handles.set(fileIdx, fh);
    return fh;
  }

  async closeAll() {
    const closing = [];
    for (const fh of this.handles.values()) {
      closing.push(fh.close().catch(() => {}));
    }
    this.handles.clear();
    await Promise.all(closing);
  }
}

async function prepareEmptyStage(emptyStage) {
  if (typeof emptyStage !== 'string' || emptyStage.length === 0) {
    throw new Error('emptyStage must be a non-empty directory path');
  }
  let existed = false;
  try {
    const st = await fsp.lstat(emptyStage);
    existed = true;
    if (st.isSymbolicLink() || !st.isDirectory()) {
      throw new Error(`emptyStage must be a real directory: ${emptyStage}`);
    }
    const existing = await fsp.readdir(emptyStage);
    if (existing.length > 0) {
      throw new Error(`emptyStage is not empty: ${emptyStage}`);
    }
  } catch (err) {
    if (err && err.code === 'ENOENT') {
      await fsp.mkdir(emptyStage, { recursive: true });
      const st = await fsp.lstat(emptyStage);
      if (st.isSymbolicLink() || !st.isDirectory()) {
        throw new Error(`emptyStage must be a real directory: ${emptyStage}`);
      }
    } else {
      throw err;
    }
  }
  return existed;
}

async function cleanDirectoryContents(dirPath) {
  try {
    const entries = await fsp.readdir(dirPath);
    await Promise.all(
      entries.map((name) => fsp.rm(path.join(dirPath, name), { recursive: true, force: true }))
    );
  } catch {
    // Best-effort cleanup on failed rebuild
  }
}

async function ensureSafeParentDirs(stageResolved, relPath, verifiedDirs) {
  const parts = relPath.split('/');
  let cur = stageResolved;
  for (let i = 0; i < parts.length - 1; i += 1) {
    cur = path.join(cur, parts[i]);
    if (verifiedDirs.has(cur)) continue;
    if (!isInsideResolved(stageResolved, cur)) {
      throw new Error(`Staging directory path escapes stage boundary: ${relPath}`);
    }
    try {
      const st = await fsp.lstat(cur);
      if (st.isSymbolicLink() || !st.isDirectory()) {
        throw new Error(`Non-directory or symlink encountered in staging path: ${cur}`);
      }
    } catch (err) {
      if (err && err.code === 'ENOENT') {
        await fsp.mkdir(cur);
        const st = await fsp.lstat(cur);
        if (st.isSymbolicLink() || !st.isDirectory()) {
          throw new Error(`Symlink created unexpectedly in staging path: ${cur}`);
        }
      } else {
        throw err;
      }
    }
    verifiedDirs.add(cur);
  }
}

async function writeFullBuffer(fh, buf, length) {
  let off = 0;
  while (off < length) {
    const { bytesWritten } = await fh.write(buf, off, length - off);
    off += bytesWritten;
  }
}

/**
 * Rebuild target version into emptyStage from verified oldRoot and deltaFile,
 * validating delta size/sha256, baseline inventory, decompression bounds,
 * per-file hashes, and final directory inventory.
 */
async function rebuild(oldRoot, emptyStage, deltaFile, manifest, delta) {
  validateManifest(manifest);
  validateDeltaMeta(delta, manifest.version);

  const matchedDelta = manifest.deltas.find(
    (d) =>
      d.fromVersion === delta.fromVersion &&
      d.fromBuild === delta.fromBuild &&
      d.sha256 === delta.sha256 &&
      d.size === delta.size &&
      d.name === delta.name
  );
  if (!matchedDelta) {
    throw new Error('Provided delta metadata does not match any entry in signed manifest');
  }
  if (isSameOrNested(oldRoot, emptyStage)) {
    throw new Error('oldRoot and emptyStage must be distinct non-overlapping directories');
  }
  if (typeof deltaFile !== 'string' || deltaFile.length === 0) {
    throw new Error('deltaFile must be a non-empty path');
  }

  // 1. Verify downloaded delta package size and SHA-256 before reading
  const deltaStat = await fsp.lstat(deltaFile);
  if (deltaStat.isSymbolicLink() || !deltaStat.isFile()) {
    throw new Error(`deltaFile must be a real regular file: ${deltaFile}`);
  }
  if (deltaStat.size !== delta.size) {
    throw new Error(`Delta size mismatch: expected ${delta.size}, got ${deltaStat.size}`);
  }
  const { sha256: actualDeltaSha } = await hashFileStream(deltaFile, delta.size);
  if (actualDeltaSha !== delta.sha256) {
    throw new Error(`Delta SHA-256 mismatch: expected ${delta.sha256}, got ${actualDeltaSha}`);
  }

  // 2. Verify delta binary header
  const deltaFh = await fsp.open(deltaFile, 'r');
  let header;
  try {
    const headerBuf = Buffer.allocUnsafe(HEADER_SIZE);
    let readTotal = 0;
    while (readTotal < HEADER_SIZE) {
      const { bytesRead } = await deltaFh.read(headerBuf, readTotal, HEADER_SIZE - readTotal, readTotal);
      if (bytesRead === 0) throw new Error('Truncated delta header');
      readTotal += bytesRead;
    }
    header = parseDeltaHeader(headerBuf);
  } finally {
    await deltaFh.close();
  }
  if (header.fromBuild !== delta.fromBuild) {
    throw new Error('Delta header fromBuild does not match delta metadata');
  }
  if (header.toBuild !== manifest.buildId) {
    throw new Error('Delta header toBuild does not match manifest.buildId');
  }

  // 3. Validate baseline oldRoot completely (rejects unknown/modified/missing files & symlinks)
  const oldInv = await inventory(oldRoot);
  const actualOldBuild = buildId(oldInv);
  if (actualOldBuild !== delta.fromBuild) {
    throw new Error(`Baseline verification failed: expected build ${delta.fromBuild}, got ${actualOldBuild}`);
  }

  // 4. Prepare empty staging directory
  await prepareEmptyStage(emptyStage);
  const stageResolved = path.resolve(emptyStage);

  let totalTargetBytes = 0;
  let fileHeaderBytes = 0;
  for (const f of manifest.files) {
    totalTargetBytes += f.size;
    fileHeaderBytes += 44 + Buffer.byteLength(f.path, 'utf8');
  }
  const maxCopyOpsEst = Math.ceil(totalTargetBytes / BLOCK_SIZE) + manifest.files.length;
  const maxDecompressedBytes = totalTargetBytes + fileHeaderBytes + maxCopyOpsEst * 24 + 4096;

  const rawStream = fs.createReadStream(deltaFile, { start: HEADER_SIZE, highWaterMark: BLOCK_SIZE });
  const gunzip = zlib.createGunzip();
  rawStream.on('error', (err) => gunzip.destroy(err));
  gunzip.on('close', () => rawStream.destroy());
  rawStream.pipe(gunzip);

  const reader = new StreamByteReader(gunzip, maxDecompressedBytes);
  const handleCache = new OldFileHandleCache(oldRoot, oldInv);
  const verifiedDirs = new Set([stageResolved]);
  const copyBuf = Buffer.allocUnsafe(BLOCK_SIZE);

  let currentWriteFh = null;
  try {
    const firstOp = await reader.readUInt8();
    if (firstOp !== OP_HEADER) {
      throw new Error(`Expected OP_HEADER, got 0x${firstOp.toString(16)}`);
    }
    const oldFileCount = await reader.readUInt32BE();
    const newFileCount = await reader.readUInt32BE();
    if (oldFileCount !== oldInv.length) {
      throw new Error(`Delta oldFileCount (${oldFileCount}) does not match baseline (${oldInv.length})`);
    }
    if (newFileCount !== manifest.files.length) {
      throw new Error(`Delta newFileCount (${newFileCount}) does not match manifest (${manifest.files.length})`);
    }

    for (let fileIndex = 0; fileIndex < manifest.files.length; fileIndex += 1) {
      const expected = manifest.files[fileIndex];
      const op = await reader.readUInt8();
      if (op !== OP_FILE) {
        throw new Error(`Expected OP_FILE for index ${fileIndex}, got 0x${op.toString(16)}`);
      }
      const pathLen = await reader.readUInt16BE();
      if (pathLen === 0 || pathLen > MAX_PATH_LENGTH) {
        throw new Error(`Invalid path length in delta: ${pathLen}`);
      }
      const relPath = utf8Decoder.decode(await reader.readExact(pathLen));
      assertSafeRelPath(relPath);
      const fileSizeBig = await reader.readBigUInt64BE();
      const fileSha = (await reader.readExact(32)).toString('hex');

      if (relPath !== expected.path || Number(fileSizeBig) !== expected.size || fileSha !== expected.sha256) {
        throw new Error(`Delta file record mismatch at index ${fileIndex}: ${relPath}`);
      }

      await ensureSafeParentDirs(stageResolved, relPath, verifiedDirs);
      const targetPath = path.join(stageResolved, ...relPath.split('/'));
      if (!isInsideResolved(stageResolved, path.resolve(targetPath))) {
        throw new Error(`Target file path escapes emptyStage: ${relPath}`);
      }

      currentWriteFh = await fsp.open(targetPath, 'wx');
      const fileHasher = crypto.createHash('sha256');
      let written = 0;

      while (true) {
        const bodyOp = await reader.readUInt8();
        if (bodyOp === OP_END_FILE) {
          break;
        } else if (bodyOp === OP_COPY) {
          const oldIdx = await reader.readUInt32BE();
          const copyOffsetBig = await reader.readBigUInt64BE();
          const copyLen = await reader.readUInt32BE();
          if (oldIdx >= oldInv.length) {
            throw new Error(`OP_COPY oldFileIdx out of range: ${oldIdx}`);
          }
          if (copyLen === 0 || copyLen > MAX_COPY_OP) {
            throw new Error(`Invalid OP_COPY length: ${copyLen}`);
          }
          if (copyOffsetBig > BigInt(Number.MAX_SAFE_INTEGER)) {
            throw new Error('OP_COPY offset exceeds safe integer');
          }
          const copyOffset = Number(copyOffsetBig);
          if (copyOffset + copyLen > oldInv[oldIdx].size) {
            throw new Error(`OP_COPY out of bounds on old file ${oldInv[oldIdx].path}`);
          }
          if (written + copyLen > expected.size) {
            throw new Error(`OP_COPY exceeds expected target file size for ${relPath}`);
          }

          const oldFh = await handleCache.getHandle(oldIdx);
          let remaining = copyLen;
          let srcPos = copyOffset;
          while (remaining > 0) {
            const chunkLen = Math.min(BLOCK_SIZE, remaining);
            let filled = 0;
            while (filled < chunkLen) {
              const { bytesRead } = await oldFh.read(copyBuf, filled, chunkLen - filled, srcPos + filled);
              if (bytesRead === 0) {
                throw new Error(`Unexpected EOF reading old file ${oldInv[oldIdx].path}`);
              }
              filled += bytesRead;
            }
            const slice = copyBuf.subarray(0, filled);
            fileHasher.update(slice);
            await writeFullBuffer(currentWriteFh, slice, filled);
            written += filled;
            srcPos += filled;
            remaining -= filled;
          }
        } else if (bodyOp === OP_DATA) {
          const dataLen = await reader.readUInt32BE();
          if (dataLen === 0 || dataLen > MAX_DATA_OP) {
            throw new Error(`Invalid OP_DATA length: ${dataLen}`);
          }
          if (written + dataLen > expected.size) {
            throw new Error(`OP_DATA exceeds expected target file size for ${relPath}`);
          }
          const data = await reader.readExact(dataLen);
          fileHasher.update(data);
          await writeFullBuffer(currentWriteFh, data, dataLen);
          written += dataLen;
        } else {
          throw new Error(`Unexpected delta body opcode 0x${bodyOp.toString(16)} in ${relPath}`);
        }
      }

      await currentWriteFh.close();
      currentWriteFh = null;

      if (written !== expected.size) {
        throw new Error(`Rebuilt file size mismatch for ${relPath}: expected ${expected.size}, got ${written}`);
      }
      const actualSha = fileHasher.digest('hex');
      if (actualSha !== expected.sha256) {
        throw new Error(`Rebuilt file SHA-256 mismatch for ${relPath}`);
      }
    }

    const endOp = await reader.readUInt8();
    if (endOp !== OP_END) {
      throw new Error(`Expected OP_END, got 0x${endOp.toString(16)}`);
    }
    await reader.assertEof();
  } catch (err) {
    if (currentWriteFh) {
      await currentWriteFh.close().catch(() => {});
    }
    gunzip.destroy();
    rawStream.destroy();
    await handleCache.closeAll();
    await cleanDirectoryContents(emptyStage);
    throw err;
  }

  await handleCache.closeAll();

  // 5. Final full directory verification on emptyStage
  const rebuiltInv = await inventory(emptyStage);
  if (rebuiltInv.length !== manifest.files.length || buildId(rebuiltInv) !== manifest.buildId) {
    await cleanDirectoryContents(emptyStage);
    throw new Error('Final staging directory verification failed');
  }

  return {
    version: manifest.version,
    buildId: manifest.buildId,
    files: rebuiltInv,
  };
}

module.exports = {
  BLOCK_SIZE,
  inventory,
  buildId,
  makeDelta,
  rebuild,
  verifyManifest,
  validateManifest,
  assertSafeRelPath,
};
