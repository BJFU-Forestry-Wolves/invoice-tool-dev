const fs = require('node:fs/promises');
const {createReadStream, createWriteStream} = require('node:fs');
const {createHash, verify} = require('node:crypto');
const path = require('node:path');
const {Readable, Transform} = require('node:stream');
const {pipeline} = require('node:stream/promises');

const LIMIT = 12 * 1024 ** 3;
const SHA = /^[a-f0-9]{64}$/;
const PART = /^gpu-[a-z0-9-]+\.part[0-9]{3}$/;
const VERSION = /^paddle-[0-9.]+-cu126-v[1-9][0-9]*$/;
const failure = code => Object.assign(new Error(code), {code});
const size = value => Number.isSafeInteger(value) && value > 0 && value <= LIMIT;

function signedManifest(source, key) {
  if (!key || Buffer.byteLength(source) > 65536) throw failure('GPU_SIGNATURE');
  const envelope = JSON.parse(source);
  const payload = Buffer.from(envelope.payload, 'base64');
  if (!verify(null, payload, key, Buffer.from(envelope.signature, 'base64'))) throw failure('GPU_SIGNATURE');
  const value = JSON.parse(payload);
  if (value.schema !== 1 || value.arch !== 'win32-x64' || value.protocol !== 1 ||
      !VERSION.test(value.version) || value.cuda !== 12060 || !Number.isInteger(value.minimumCapability) ||
      !size(value.minimumMemory) || !size(value.archiveBytes) || !size(value.installedBytes) ||
      !SHA.test(value.sha256) || !SHA.test(value.indexSha256) ||
      !Array.isArray(value.parts) || !value.parts.length || value.parts.length > 40 ||
      value.parts.some(part => !PART.test(part.name) || !size(part.bytes) || !SHA.test(part.sha256)) ||
      new Set(value.parts.map(part => part.name)).size !== value.parts.length ||
      value.parts.reduce((total, part) => total + part.bytes, 0) !== value.archiveBytes) throw failure('GPU_MANIFEST');
  return value;
}

async function digest(file) {
  const hash = createHash('sha256');
  for await (const chunk of createReadStream(file)) hash.update(chunk);
  return hash.digest('hex');
}

const official = 'https://github.com/BJFU-Forestry-Wolves/invoice-tool-dev/releases/download/gpu-runtime-v1/';
const githubAssetHosts = new Set(['release-assets.githubusercontent.com', 'objects.githubusercontent.com']);

function trustedMirrors(candidates) {
  if (!Array.isArray(candidates) || candidates.length > 8) throw failure('GPU_SOURCE');
  const sources = candidates.map(raw => {
    if (typeof raw !== 'string' || raw.length > 512 ||
        !/^https:\/\/[a-z0-9.-]+(?:\/[a-zA-Z0-9._~/-]*)?$/i.test(raw) ||
        /(?:^|\/)\.{1,2}(?:\/|$)/.test(raw)) throw failure('GPU_SOURCE');
    const url = new URL(raw);
    const host = url.hostname;
    if (!/^(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z](?:[a-z0-9-]*[a-z0-9])?$/.test(host) ||
        host.endsWith('.localhost') || url.pathname.startsWith('//')) throw failure('GPU_SOURCE');
    return url.href.endsWith('/') ? url.href : url.href + '/';
  });
  return [...new Set(sources)].filter(url => url !== official);
}

function permitted(url, initial) {
  if (url.origin === initial.origin && url.pathname.startsWith(initial.pathname) &&
      !url.username && !url.password && !url.hash && !/%(?:2e|2f|5c)/i.test(url.pathname)) return true;
  return initial.href === official && url.protocol === 'https:' && !url.port &&
    !url.username && !url.password && githubAssetHosts.has(url.hostname);
}

async function remote(source, filename, request) {
  const initial = new URL(source);
  let url = new URL(filename, initial);
  for (let count = 0; count < 5; count++) {
    if (!permitted(url, initial)) throw failure('GPU_SOURCE');
    let response;
    try {
      response = await fetch(url, {...request, redirect: 'manual'});
    } catch (error) {
      if (request.signal.aborted && request.signal.reason?.name !== 'TimeoutError') throw error;
      throw failure('GPU_DOWNLOAD');
    }
    if (![301, 302, 303, 307, 308].includes(response.status)) return response;
    await response.body?.cancel();
    const destination = response.headers.get('location');
    if (!destination) break;
    url = new URL(destination, url);
  }
  throw failure('GPU_SOURCE');
}

async function remoteManifest(source, signal) {
  const response = await remote(source, 'gpu-manifest.json', {signal:AbortSignal.any([signal,AbortSignal.timeout(30000)])});
  if (!response.ok || !response.body) throw failure('GPU_DOWNLOAD');
  const chunks = [];
  let total = 0;
  for await (const chunk of Readable.fromWeb(response.body)) {
    total += chunk.length;
    if (total > 65536) throw failure('GPU_MANIFEST');
    chunks.push(chunk);
  }
  return Buffer.concat(chunks).toString('utf8');
}

async function useSources(sources, signal, operation) {
  for (const [index, source] of sources.entries()) {
    signal.throwIfAborted();
    try {
      return await operation(source);
    } catch (error) {
      if (error.code !== 'GPU_DOWNLOAD' || index === sources.length - 1) throw error;
    }
  }
  throw failure('GPU_SOURCE');
}

async function remoteRelease(sources, key, signal) {
  return useSources(sources, signal, async source => {
    const envelope = await remoteManifest(source, signal);
    return {envelope, manifest:signedManifest(envelope, key), source};
  });
}

function downloadReleasePart(sources, part, target, signal, update) {
  return useSources(sources, signal, source => downloadPart(source, part, target, signal, update));
}

async function downloadPart(source, part, target, signal, update) {
  let existing = (await fs.stat(target).catch(() => null))?.size ?? 0;
  if (existing === part.bytes) {
    if (await digest(target) === part.sha256) { update(existing); return; }
    existing = 0;
  }
  if (existing > part.bytes) existing = 0;
  const headers = existing ? {Range: 'bytes=' + existing + '-'} : {};
  const response = await remote(source, part.name, {headers, signal:AbortSignal.any([signal,AbortSignal.timeout(1800000)])});
  if (!response.ok || !response.body) throw failure('GPU_DOWNLOAD');
  if (response.status === 206) {
    const match = /^bytes (\d+)-(\d+)\/(\d+)$/.exec(response.headers.get('content-range') ?? '');
    if (!match || +match[1] !== existing || +match[2] !== part.bytes - 1 || +match[3] !== part.bytes) {
      await response.body.cancel();
      throw failure('GPU_RANGE');
    }
  } else if (response.status === 200) existing = 0;
  else { await response.body.cancel(); throw failure('GPU_DOWNLOAD'); }
  let bytes = existing;
  const throttle = new Transform({transform(chunk, _, done) {
    bytes += chunk.length;
    if (bytes > part.bytes) return done(failure('GPU_ARCHIVE_SIZE'));
    update(bytes);
    done(null, chunk);
  }});
  await pipeline(Readable.fromWeb(response.body), throttle, createWriteStream(target, {flags: existing ? 'a' : 'w'}), {signal});
  if (bytes !== part.bytes) throw failure('GPU_DOWNLOAD');
  if (await digest(target) !== part.sha256) {
    await fs.rm(target, {force: true});
    throw failure('GPU_DIGEST');
  }
}

async function assemble(manifest, directory, target, signal) {
  async function* contents() {
    for (const part of manifest.parts) {
      signal.throwIfAborted();
      const file = path.join(directory, part.name);
      if ((await fs.stat(file)).size !== part.bytes || await digest(file) !== part.sha256) throw failure('GPU_DIGEST');
      yield* createReadStream(file);
    }
  }
  await pipeline(Readable.from(contents()), createWriteStream(target, {flags: 'wx'}), {signal});
  if (await digest(target) !== manifest.sha256) throw failure('GPU_DIGEST');
}

module.exports = {signedManifest, remoteRelease, downloadPart, downloadReleasePart, assemble, digest, official, trustedMirrors, failure};
