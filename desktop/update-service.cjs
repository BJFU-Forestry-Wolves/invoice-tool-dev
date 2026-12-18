const fs = require('node:fs');
const fsp = require('node:fs/promises');
const path = require('node:path');
const {createHash, randomUUID} = require('node:crypto');

const REPO_PATH = '/BJFU-Forestry-Wolves/invoice-tool-dev';
const RELEASES_API_URL = `https://api.github.com/repos${REPO_PATH}/releases?per_page=100`;
const RELEASE_DOWNLOAD_BASE = `https://github.com${REPO_PATH}/releases/download/`;
const ALLOWED_ASSET_HOSTS = new Set([
  'github.com',
  'objects.githubusercontent.com',
  'release-assets.githubusercontent.com',
  'github-releases.githubusercontent.com',
]);
const USER_AGENT = 'InvoicePlatform-Updater';
const POLICIES = new Set(['undecided', 'automatic', 'never']);
const REDIRECT_STATUSES = new Set([301, 302, 303, 307, 308]);

const MAX_STATE_BYTES = 16 * 1024;
const MAX_RELEASES_BYTES = 4 * 1024 * 1024;
const MAX_MANIFEST_BYTES = 1024 * 1024;
const MAX_SIG_BYTES = 4 * 1024;
const MAX_DELTA_BYTES = 1024 * 1024 * 1024;
const MAX_REDIRECTS = 5;
const PROGRESS_INTERVAL_MS = 200;
const SPEED_WINDOW_MS = 2000;

const STRICT_VERSION_RE = /^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$/;
const CURRENT_VERSION_RE = /^(?:electron-v|v)?(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-([0-9A-Za-z.-]+))?$/;
const RELEASE_TAG_RE = /^electron-v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$/;
const DELTA_NAME_RE = /^delta-(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-[0-9A-Za-z.-]+)?-to-(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)\.bin$/;
const SHA256_HEX_RE = /^[0-9a-f]{64}$/i;

function parseVersion(value) {
  if (typeof value !== 'string') return null;
  const match = CURRENT_VERSION_RE.exec(value.trim());
  if (!match) return null;
  const pre = match[4] ? match[4].split('.') : null;
  if (pre && pre.some(part => part.length === 0)) return null;
  return {
    major: Number(match[1]),
    minor: Number(match[2]),
    patch: Number(match[3]),
    pre,
  };
}

function comparePreIdentifiers(a, b) {
  const aNum = /^\d+$/.test(a);
  const bNum = /^\d+$/.test(b);
  if (aNum && bNum) {
    const diff = Number(a) - Number(b);
    return diff === 0 ? 0 : diff > 0 ? 1 : -1;
  }
  if (aNum) return -1;
  if (bNum) return 1;
  return a === b ? 0 : a > b ? 1 : -1;
}

function compareVersions(aStr, bStr) {
  const a = parseVersion(aStr);
  const b = parseVersion(bStr);
  if (!a || !b) throw new Error('Invalid version');
  if (a.major !== b.major) return a.major > b.major ? 1 : -1;
  if (a.minor !== b.minor) return a.minor > b.minor ? 1 : -1;
  if (a.patch !== b.patch) return a.patch > b.patch ? 1 : -1;
  if (!a.pre && !b.pre) return 0;
  if (!a.pre) return 1;
  if (!b.pre) return -1;
  const len = Math.max(a.pre.length, b.pre.length);
  for (let i = 0; i < len; i++) {
    if (i >= a.pre.length) return -1;
    if (i >= b.pre.length) return 1;
    const cmp = comparePreIdentifiers(a.pre[i], b.pre[i]);
    if (cmp !== 0) return cmp;
  }
  return 0;
}

function getHeader(headers, name) {
  if (!headers) return null;
  if (typeof headers.get === 'function') return headers.get(name);
  const lower = name.toLowerCase();
  for (const key of Object.keys(headers)) {
    if (key.toLowerCase() === lower) return headers[key];
  }
  return null;
}

function assertSafeHttpsUrl(rawUrl, kind) {
  let url;
  try {
    url = new URL(rawUrl);
  } catch {
    throw new Error('Invalid update URL');
  }
  if (url.protocol !== 'https:' || url.username || url.password) {
    throw new Error('Disallowed update URL protocol or credentials');
  }
  if (url.port && url.port !== '443') {
    throw new Error('Disallowed update URL port');
  }
  const host = url.hostname.toLowerCase();
  if (kind === 'api') {
    if (host !== 'api.github.com' || !url.pathname.startsWith(`/repos${REPO_PATH}/releases`)) {
      throw new Error('Disallowed GitHub API redirect');
    }
    return url.toString();
  }
  if (!ALLOWED_ASSET_HOSTS.has(host)) {
    throw new Error('Disallowed release asset host');
  }
  if (host === 'github.com' && !url.pathname.startsWith(`${REPO_PATH}/releases/`)) {
    throw new Error('Disallowed GitHub release path');
  }
  return url.toString();
}

async function fetchWithRedirects(fetchImpl, initialUrl, {kind, headers, signal}) {
  let currentUrl = assertSafeHttpsUrl(initialUrl, kind);
  for (let hop = 0; hop <= MAX_REDIRECTS; hop++) {
    const response = await fetchImpl(currentUrl, {
      method: 'GET',
      headers,
      redirect: 'manual',
      signal,
    });
    if (!response) throw new Error('Empty response');
    if (response.type === 'opaqueredirect') {
      throw new Error('Opaque redirect rejected');
    }
    if (REDIRECT_STATUSES.has(response.status)) {
      const location = getHeader(response.headers, 'location');
      await response.body?.cancel?.().catch(() => {});
      if (!location || hop === MAX_REDIRECTS) {
        throw new Error('Invalid or excessive redirects');
      }
      currentUrl = assertSafeHttpsUrl(new URL(location, currentUrl).toString(), kind);
      continue;
    }
    return response;
  }
  throw new Error('Too many redirects');
}

async function readResponseBufferWithLimit(response, maxBytes) {
  const clHeader = getHeader(response.headers, 'content-length');
  if (clHeader !== null && clHeader !== '') {
    const declared = Number(clHeader);
    if (!Number.isFinite(declared) || declared < 0 || declared > maxBytes) {
      await response.body?.cancel?.().catch(() => {});
      throw new Error('Response exceeds allowed size');
    }
  }
  if (response.body && typeof response.body.getReader === 'function') {
    const reader = response.body.getReader();
    const chunks = [];
    let total = 0;
    try {
      while (true) {
        const {done, value} = await reader.read();
        if (done) break;
        const buf = Buffer.isBuffer(value) ? value : Buffer.from(value);
        total += buf.length;
        if (total > maxBytes) {
          await reader.cancel().catch(() => {});
          throw new Error('Response exceeds allowed size');
        }
        chunks.push(buf);
      }
    } finally {
      reader.releaseLock?.();
    }
    return Buffer.concat(chunks, total);
  }
  const ab = await response.arrayBuffer();
  const buf = Buffer.from(ab);
  if (buf.length > maxBytes) {
    throw new Error('Response exceeds allowed size');
  }
  return buf;
}

function defaultPersisted() {
  return {
    schemaVersion: 1,
    policy: 'undecided',
    skippedVersion: null,
    lastCheckedAt: null,
  };
}

function isValidStoredState(value) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return false;
  if (value.schemaVersion !== 1) return false;
  if (!POLICIES.has(value.policy)) return false;
  if (value.skippedVersion !== null) {
    if (typeof value.skippedVersion !== 'string' || !STRICT_VERSION_RE.test(value.skippedVersion)) {
      return false;
    }
  }
  if (value.lastCheckedAt !== null) {
    if (typeof value.lastCheckedAt !== 'string' || Number.isNaN(Date.parse(value.lastCheckedAt))) {
      return false;
    }
  }
  return true;
}

async function readPersistedState(stateFile) {
  let handle;
  try {
    handle = await fsp.open(stateFile, 'r');
    const buffer = Buffer.alloc(MAX_STATE_BYTES + 1);
    let total = 0;
    while (total < buffer.length) {
      const {bytesRead} = await handle.read(buffer, total, buffer.length - total, total);
      if (!bytesRead) break;
      total += bytesRead;
    }
    if (total > MAX_STATE_BYTES) return {corrupted: true, data: defaultPersisted()};
    const text = new TextDecoder('utf-8', {fatal: true}).decode(buffer.subarray(0, total));
    const parsed = JSON.parse(text);
    if (!isValidStoredState(parsed)) return {corrupted: true, data: defaultPersisted()};
    return {
      corrupted: false,
      data: {
        schemaVersion: 1,
        policy: parsed.policy,
        skippedVersion: parsed.skippedVersion,
        lastCheckedAt: parsed.lastCheckedAt,
      },
    };
  } catch (err) {
    if (err && err.code === 'ENOENT') {
      return {corrupted: false, data: defaultPersisted()};
    }
    return {corrupted: true, data: defaultPersisted()};
  } finally {
    await handle?.close().catch(() => {});
  }
}

async function writeJsonAtomic(dir, targetFile, data) {
  await fsp.mkdir(dir, {recursive: true});
  const tempFile = path.join(dir, `${path.basename(targetFile)}.${randomUUID()}.tmp`);
  try {
    await fsp.writeFile(tempFile, JSON.stringify(data), {encoding: 'utf8', flag: 'wx', mode: 0o600});
    await fsp.rename(tempFile, targetFile);
  } finally {
    await fsp.rm(tempFile, {force: true}).catch(() => {});
  }
}

async function verifyFileSha256AndSize(filePath, expectedSize, expectedSha256, signal) {
  const stat = await fsp.stat(filePath);
  if (!stat.isFile() || stat.size !== expectedSize) return false;
  return new Promise((resolve, reject) => {
    const hash = createHash('sha256');
    const stream = fs.createReadStream(filePath);
    const onAbort = () => {
      stream.destroy(new Error('Aborted'));
    };
    if (signal) {
      if (signal.aborted) {
        stream.destroy();
        reject(new Error('Aborted'));
        return;
      }
      signal.addEventListener('abort', onAbort, {once: true});
    }
    stream.on('data', chunk => hash.update(chunk));
    stream.on('error', err => {
      signal?.removeEventListener('abort', onAbort);
      reject(err);
    });
    stream.on('end', () => {
      signal?.removeEventListener('abort', onAbort);
      const digest = hash.digest('hex');
      resolve(digest.toLowerCase() === expectedSha256.toLowerCase());
    });
  });
}

function selectHighestRelease(releases, currentVersion) {
  if (!Array.isArray(releases)) throw new Error('Invalid releases payload');
  let best = null;
  for (const item of releases) {
    if (!item || typeof item !== 'object') continue;
    if (item.draft !== false || item.prerelease !== false) continue;
    if (typeof item.tag_name !== 'string') continue;
    const match = RELEASE_TAG_RE.exec(item.tag_name);
    if (!match) continue;
    const version = `${match[1]}.${match[2]}.${match[3]}`;
    if (!best || compareVersions(version, best.version) > 0) {
      best = {version, tag: item.tag_name};
    }
  }
  if (!best) return null;
  if (compareVersions(best.version, currentVersion) <= 0) return null;
  return best;
}

function selectValidDelta(manifest, expectedVersion, currentVersion) {
  if (!manifest || typeof manifest !== 'object') return null;
  if (manifest.schemaVersion !== 1) return null;
  if (manifest.version !== expectedVersion) return null;
  if (manifest.platform !== 'win32-x64') return null;
  if (typeof manifest.buildId !== 'string' || !manifest.buildId) return null;
  if (!Number.isSafeInteger(manifest.fullSize) || manifest.fullSize <= 0) return null;
  if (!Array.isArray(manifest.deltas)) return null;

  const delta = manifest.deltas.find(d => d && typeof d === 'object' && d.fromVersion === currentVersion);
  if (!delta) return null;
  if (typeof delta.fromBuild !== 'string' || !delta.fromBuild) return null;
  if (typeof delta.sha256 !== 'string' || !SHA256_HEX_RE.test(delta.sha256)) return null;
  if (!Number.isSafeInteger(delta.size) || delta.size <= 0 || delta.size > MAX_DELTA_BYTES) return null;
  if (typeof delta.name !== 'string' || !DELTA_NAME_RE.test(delta.name)) return null;
  if (delta.name.includes('..') || delta.name.includes('/') || delta.name.includes('\\')) return null;
  if (delta.size > manifest.fullSize * 0.7) return null;
  return delta;
}

function parseContentRange(headerValue) {
  if (typeof headerValue !== 'string') return null;
  const match = /^bytes\s+(\d+)-(\d+)\/(\d+)$/i.exec(headerValue.trim());
  if (!match) return null;
  const start = Number(match[1]);
  const end = Number(match[2]);
  const total = Number(match[3]);
  if (!Number.isSafeInteger(start) || !Number.isSafeInteger(end) || !Number.isSafeInteger(total)) {
    return null;
  }
  if (start < 0 || end < start || end >= total) return null;
  return {start, end, total};
}

function createUpdateService({
  current,
  installed,
  dir,
  publicKey,
  buildId,
  fetchImpl = globalThis.fetch,
  notify,
  install,
  openRelease,
  delayMs = 5000,
  timeoutMs = 8000,
}) {
  if (typeof current !== 'string' || !parseVersion(current)) {
    throw new Error('Invalid current version');
  }
  if (typeof dir !== 'string' || !path.isAbsolute(dir)) {
    throw new Error('dir must be an absolute path');
  }
  if (typeof fetchImpl !== 'function') {
    throw new Error('fetchImpl must be a function');
  }

  const stateFile = path.join(dir, 'update-state.json');
  const installedFlag = Boolean(installed);

  let persisted = defaultPersisted();
  let phase = 'idle';
  let prompt = null;
  let version;
  let notes;
  let size;
  let fullSize;
  let received;
  let speed;
  let error;

  let disposed = false;
  let readyCalled = false;
  let consentPrompted = false;
  let autoCheckStarted = false;
  let autoCheckTimer = null;
  let checkSeq = 0;
  let activeCheck = null;
  let downloadSeq = 0;
  let activeDownload = null;
  let selectedUpdate = null;
  let downloadedFile = null;
  let persistQueue = Promise.resolve();
  let lastSnapshot = '';

  const initPromise = readPersistedState(stateFile).then(result => {
    persisted = result.data;
  });

  function getPublicState() {
    const out = {
      current,
      policy: persisted.policy,
      skippedVersion: persisted.skippedVersion,
      lastCheckedAt: persisted.lastCheckedAt,
      phase,
      prompt,
      installed: installedFlag,
    };
    if (version !== undefined) out.version = version;
    if (notes !== undefined) out.notes = notes;
    if (size !== undefined) out.size = size;
    if (fullSize !== undefined) out.fullSize = fullSize;
    if (received !== undefined) out.received = received;
    if (speed !== undefined) out.speed = speed;
    if (error !== undefined) out.error = error;
    return out;
  }

  function emit(force = false) {
    if (disposed || typeof notify !== 'function') return;
    const snapshotObj = getPublicState();
    const serialized = JSON.stringify(snapshotObj);
    if (!force && serialized === lastSnapshot) return;
    lastSnapshot = serialized;
    notify(snapshotObj);
  }

  function enqueuePersist() {
    const snapshot = {
      schemaVersion: 1,
      policy: persisted.policy,
      skippedVersion: persisted.skippedVersion,
      lastCheckedAt: persisted.lastCheckedAt,
    };
    persistQueue = persistQueue
      .catch(() => {})
      .then(() => writeJsonAtomic(dir, stateFile, snapshot));
    return persistQueue;
  }

  function clearUpdateDetails() {
    version = undefined;
    notes = undefined;
    size = undefined;
    fullSize = undefined;
    received = undefined;
    speed = undefined;
    error = undefined;
    selectedUpdate = null;
    downloadedFile = null;
  }

  function clearAutoCheckTimer() {
    if (autoCheckTimer !== null) {
      clearTimeout(autoCheckTimer);
      autoCheckTimer = null;
    }
  }

  async function abortActiveCheck() {
    clearAutoCheckTimer();
    checkSeq++;
    const currentCheck = activeCheck;
    if (currentCheck) {
      currentCheck.controller.abort();
      activeCheck = null;
      await currentCheck.promise.catch(() => {});
    }
  }

  async function abortActiveDownload() {
    downloadSeq++;
    const currentDownload = activeDownload;
    if (currentDownload) {
      currentDownload.controller.abort();
      activeDownload = null;
      await currentDownload.promise.catch(() => {});
    }
  }

  async function runCheck({manual}) {
    if (disposed) return getPublicState();
    if (!manual && persisted.policy !== 'automatic') return getPublicState();
    if (phase === 'downloading' || phase === 'installing') return getPublicState();
    if (activeCheck) {
      if (!manual || activeCheck.manual) return getPublicState();
      await abortActiveCheck();
    }

    const mySeq = ++checkSeq;
    const controller = new AbortController();
    const timeoutHandle = setTimeout(() => {
      controller.abort(new Error('Update check timed out'));
    }, Math.max(1, Number(timeoutMs) || 8000));

    const prevState = {
      phase,
      prompt,
      version,
      notes,
      size,
      fullSize,
      received,
      speed,
      error,
      selectedUpdate,
      downloadedFile,
    };

    phase = 'checking';
    error = undefined;
    if (manual) prompt = null;
    emit();

    const checkPromise = (async () => {
      try {
        const apiHeaders = {
          Accept: 'application/vnd.github+json',
          'User-Agent': USER_AGENT,
        };
        const releasesRes = await fetchWithRedirects(fetchImpl, RELEASES_API_URL, {
          kind: 'api',
          headers: apiHeaders,
          signal: controller.signal,
        });
        if (!releasesRes.ok) {
          await releasesRes.body?.cancel?.().catch(() => {});
          throw new Error(`GitHub releases request failed (${releasesRes.status})`);
        }
        const releasesBuf = await readResponseBufferWithLimit(releasesRes, MAX_RELEASES_BYTES);
        if (disposed || mySeq !== checkSeq || controller.signal.aborted) return;

        const releases = JSON.parse(new TextDecoder('utf-8', {fatal: true}).decode(releasesBuf));
        const candidate = selectHighestRelease(releases, current);

        if (!candidate) {
          persisted.lastCheckedAt = new Date().toISOString();
          await enqueuePersist();
          if (disposed || mySeq !== checkSeq) return;
          clearUpdateDetails();
          phase = 'latest';
          prompt = null;
          emit();
          return;
        }

        if (!manual && persisted.skippedVersion && compareVersions(candidate.version, persisted.skippedVersion) <= 0) {
          persisted.lastCheckedAt = new Date().toISOString();
          await enqueuePersist();
          if (disposed || mySeq !== checkSeq) return;
          clearUpdateDetails();
          phase = 'idle';
          prompt = null;
          emit();
          return;
        }

        const baseAssetUrl = `${RELEASE_DOWNLOAD_BASE}${candidate.tag}/`;
        const assetHeaders = {'User-Agent': USER_AGENT};

        let verifiedManifest = null;
        let rawManifest = null;
        let signatureBuf = null;
        let matchedDelta = null;

        try {
          const [manifestRes, sigRes] = await Promise.all([
            fetchWithRedirects(fetchImpl, `${baseAssetUrl}update-manifest.json`, {
              kind: 'asset',
              headers: assetHeaders,
              signal: controller.signal,
            }),
            fetchWithRedirects(fetchImpl, `${baseAssetUrl}update-manifest.sig`, {
              kind: 'asset',
              headers: assetHeaders,
              signal: controller.signal,
            }),
          ]);
          if (manifestRes.ok && sigRes.ok) {
            [rawManifest, signatureBuf] = await Promise.all([
              readResponseBufferWithLimit(manifestRes, MAX_MANIFEST_BYTES),
              readResponseBufferWithLimit(sigRes, MAX_SIG_BYTES),
            ]);
            if (disposed || mySeq !== checkSeq || controller.signal.aborted) return;
            const {verifyManifest} = require('./update-delta.cjs');
            const verified = verifyManifest(rawManifest, signatureBuf, publicKey);
            if (
              verified &&
              typeof verified === 'object' &&
              verified.schemaVersion === 1 &&
              verified.version === candidate.version &&
              verified.platform === 'win32-x64' &&
              typeof verified.buildId === 'string' &&
              verified.buildId.length > 0 &&
              Number.isSafeInteger(verified.fullSize) &&
              verified.fullSize > 0
            ) {
              verifiedManifest = verified;
              matchedDelta = selectValidDelta(verified, candidate.version, current);
            }
          } else {
            await manifestRes.body?.cancel?.().catch(() => {});
            await sigRes.body?.cancel?.().catch(() => {});
          }
        } catch (err) {
          if (controller.signal.aborted || err?.name === 'AbortError') throw err;
          verifiedManifest = null;
          matchedDelta = null;
        }

        if (disposed || mySeq !== checkSeq || controller.signal.aborted) return;

        persisted.lastCheckedAt = new Date().toISOString();
        await enqueuePersist();
        if (disposed || mySeq !== checkSeq) return;

        // Preserve existing ready/paused progress if this exact same verified delta is still current.
        const sameDeltaReadyOrPaused =
          (prevState.phase === 'ready' || prevState.phase === 'paused') &&
          prevState.selectedUpdate?.delta &&
          matchedDelta &&
          prevState.selectedUpdate.manifest.version === verifiedManifest.version &&
          prevState.selectedUpdate.delta.sha256.toLowerCase() === matchedDelta.sha256.toLowerCase() &&
          prevState.selectedUpdate.delta.size === matchedDelta.size &&
          prevState.selectedUpdate.delta.fromBuild === matchedDelta.fromBuild;

        if (sameDeltaReadyOrPaused) {
          selectedUpdate = {
            tag: candidate.tag,
            manifest: verifiedManifest,
            delta: matchedDelta,
            raw: rawManifest,
            signature: signatureBuf,
          };
          downloadedFile = prevState.downloadedFile;
          phase = prevState.phase;
          version = verifiedManifest.version;
          notes = typeof verifiedManifest.notes === 'string' ? verifiedManifest.notes : '';
          size = matchedDelta.size;
          fullSize = verifiedManifest.fullSize;
          received = prevState.received;
          speed = prevState.phase === 'paused' ? 0 : undefined;
          error = undefined;
          prompt = manual ? 'update' : prevState.prompt;
          emit();
          return;
        }

        downloadedFile = null;
        version = candidate.version;
        notes = verifiedManifest && typeof verifiedManifest.notes === 'string' ? verifiedManifest.notes : undefined;
        fullSize = verifiedManifest ? verifiedManifest.fullSize : undefined;
        size = matchedDelta ? matchedDelta.size : undefined;
        received = undefined;
        speed = undefined;
        error = undefined;
        selectedUpdate = verifiedManifest
          ? {
              tag: candidate.tag,
              manifest: verifiedManifest,
              delta: matchedDelta,
              raw: rawManifest,
              signature: signatureBuf,
            }
          : null;
        phase = 'available';
        prompt = 'update';
        emit();
      } catch (err) {
        if (disposed || mySeq !== checkSeq) return;
        if (!manual) {
          phase = prevState.phase === 'checking' ? 'idle' : prevState.phase;
          prompt = prevState.prompt;
          error = prevState.error;
          emit();
          return;
        }
        phase = 'error';
        prompt = null;
        error =
          controller.signal.aborted || err?.name === 'AbortError'
            ? '检查更新超时，请稍后重试'
            : err && err.message
              ? err.message
              : '检查更新失败';
        emit();
      } finally {
        clearTimeout(timeoutHandle);
        if (activeCheck && activeCheck.seq === mySeq) {
          activeCheck = null;
        }
      }
    })();

    activeCheck = {seq: mySeq, manual, controller, promise: checkPromise};
    await checkPromise;
    return getPublicState();
  }

  function scheduleStartupAutoCheck() {
    if (disposed || autoCheckStarted || autoCheckTimer !== null || persisted.policy !== 'automatic') return;
    const waitMs = Math.max(0, Number(delayMs) || 0);
    autoCheckTimer = setTimeout(() => {
      autoCheckTimer = null;
      if (disposed || autoCheckStarted || persisted.policy !== 'automatic') return;
      autoCheckStarted = true;
      void runCheck({manual: false});
    }, waitMs);
  }

  async function readPartMeta(metaFile) {
    try {
      const raw = await fsp.readFile(metaFile, 'utf8');
      const parsed = JSON.parse(raw);
      if (!parsed || typeof parsed !== 'object') return null;
      return parsed;
    } catch {
      return null;
    }
  }

  async function runDownloadBackground(mySeq, controller, updateCtx) {
    const {tag, manifest, delta} = updateCtx;
    const finalFile = path.join(dir, delta.name);
    const partFile = path.join(dir, `${delta.name}.part`);
    const metaFile = path.join(dir, `${delta.name}.part.json`);
    const downloadUrl = `${RELEASE_DOWNLOAD_BASE}${tag}/${delta.name}`;

    let handle = null;
    let lastProgressAt = 0;
    const speedSamples = [];

    const recordSpeed = (now, bytes) => {
      speedSamples.push({t: now, bytes});
      const cutoff = now - SPEED_WINDOW_MS;
      while (speedSamples.length > 2 && speedSamples[0].t < cutoff) {
        speedSamples.shift();
      }
      if (speedSamples.length < 2) return 0;
      const first = speedSamples[0];
      const last = speedSamples[speedSamples.length - 1];
      const dt = (last.t - first.t) / 1000;
      if (dt <= 0.05) return 0;
      return Math.max(0, Math.round((last.bytes - first.bytes) / dt));
    };

    try {
      await fsp.mkdir(dir, {recursive: true});

      // Check existing .part resume eligibility.
      let offset = 0;
      const meta = await readPartMeta(metaFile);
      if (
        meta &&
        meta.version === manifest.version &&
        meta.fromBuild === delta.fromBuild &&
        typeof meta.sha256 === 'string' &&
        meta.sha256.toLowerCase() === delta.sha256.toLowerCase() &&
        meta.size === delta.size
      ) {
        try {
          const st = await fsp.stat(partFile);
          if (st.isFile() && st.size > 0 && st.size <= delta.size) {
            offset = st.size;
          }
        } catch {
          offset = 0;
        }
      }
      if (offset === 0) {
        await fsp.rm(partFile, {force: true}).catch(() => {});
        await writeJsonAtomic(dir, metaFile, {
          version: manifest.version,
          fromBuild: delta.fromBuild,
          sha256: delta.sha256,
          size: delta.size,
        });
      }

      if (disposed || mySeq !== downloadSeq || controller.signal.aborted) return;

      received = offset;
      speed = 0;
      recordSpeed(Date.now(), offset);
      emit();

      if (offset < delta.size) {
        let retryWithoutRange = false;
        while (true) {
          const headers = {'User-Agent': USER_AGENT};
          if (offset > 0 && !retryWithoutRange) {
            headers.Range = `bytes=${offset}-`;
          }
          const res = await fetchWithRedirects(fetchImpl, downloadUrl, {
            kind: 'asset',
            headers,
            signal: controller.signal,
          });
          if (disposed || mySeq !== downloadSeq || controller.signal.aborted) {
            await res.body?.cancel?.().catch(() => {});
            return;
          }

          if (res.status === 416 && offset > 0 && !retryWithoutRange) {
            await res.body?.cancel?.().catch(() => {});
            offset = 0;
            retryWithoutRange = true;
            await fsp.rm(partFile, {force: true}).catch(() => {});
            continue;
          }

          let writeOffset = 0;
          if (res.status === 206 && offset > 0 && !retryWithoutRange) {
            const range = parseContentRange(getHeader(res.headers, 'content-range'));
            const clHeader = getHeader(res.headers, 'content-length');
            const expectedChunkBytes = range ? range.end - range.start + 1 : -1;
            if (
              !range ||
              range.start !== offset ||
              range.end !== delta.size - 1 ||
              range.total !== delta.size ||
              (clHeader !== null && clHeader !== '' && Number(clHeader) !== expectedChunkBytes)
            ) {
              await res.body?.cancel?.().catch(() => {});
              offset = 0;
              retryWithoutRange = true;
              await fsp.rm(partFile, {force: true}).catch(() => {});
              continue;
            }
            writeOffset = offset;
          } else if (res.status === 200) {
            const clHeader = getHeader(res.headers, 'content-length');
            if (clHeader !== null && clHeader !== '' && Number(clHeader) !== delta.size) {
              await res.body?.cancel?.().catch(() => {});
              throw new Error('Download size mismatch');
            }
            offset = 0;
            writeOffset = 0;
          } else {
            await res.body?.cancel?.().catch(() => {});
            throw new Error(`Download failed (${res.status})`);
          }

          handle = await fsp.open(partFile, writeOffset > 0 ? 'r+' : 'w', 0o600);
          let cursor = writeOffset;
          if (writeOffset === 0) {
            received = 0;
            speedSamples.length = 0;
            recordSpeed(Date.now(), 0);
          }

          if (res.body && typeof res.body.getReader === 'function') {
            const reader = res.body.getReader();
            try {
              while (true) {
                if (disposed || mySeq !== downloadSeq || controller.signal.aborted) {
                  await reader.cancel().catch(() => {});
                  return;
                }
                const {done, value} = await reader.read();
                if (done) break;
                const chunk = Buffer.isBuffer(value) ? value : Buffer.from(value);
                if (cursor + chunk.length > delta.size) {
                  await reader.cancel().catch(() => {});
                  throw new Error('Downloaded bytes exceeded expected size');
                }
                await handle.write(chunk, 0, chunk.length, cursor);
                cursor += chunk.length;
                if (disposed || mySeq !== downloadSeq || controller.signal.aborted) return;
                const now = Date.now();
                received = cursor;
                speed = recordSpeed(now, cursor);
                if (now - lastProgressAt >= PROGRESS_INTERVAL_MS) {
                  lastProgressAt = now;
                  emit();
                }
              }
            } finally {
              reader.releaseLock?.();
            }
          } else {
            const chunk = Buffer.from(await res.arrayBuffer());
            if (cursor + chunk.length > delta.size) {
              throw new Error('Downloaded bytes exceeded expected size');
            }
            await handle.write(chunk, 0, chunk.length, cursor);
            cursor += chunk.length;
            received = cursor;
            speed = recordSpeed(Date.now(), cursor);
          }

          await handle.close();
          handle = null;
          if (cursor < delta.size) {
            throw new Error('Download ended before completion');
          }
          break;
        }
      }

      if (disposed || mySeq !== downloadSeq || controller.signal.aborted) return;

      const valid = await verifyFileSha256AndSize(partFile, delta.size, delta.sha256, controller.signal);
      if (disposed || mySeq !== downloadSeq || controller.signal.aborted) return;

      if (!valid) {
        await fsp.rm(partFile, {force: true}).catch(() => {});
        await fsp.rm(metaFile, {force: true}).catch(() => {});
        phase = 'error';
        received = 0;
        speed = 0;
        error = '更新包大小或哈希校验失败，请重新下载。';
        emit();
        return;
      }

      await fsp.rename(partFile, finalFile);
      await fsp.rm(metaFile, {force: true}).catch(() => {});
      if (disposed || mySeq !== downloadSeq) return;

      downloadedFile = finalFile;
      phase = 'ready';
      received = delta.size;
      speed = 0;
      error = undefined;
      emit();
    } catch (err) {
      if (disposed || mySeq !== downloadSeq || controller.signal.aborted || err?.name === 'AbortError') {
        return;
      }
      phase = 'error';
      speed = 0;
      error = err && err.message ? err.message : '更新包下载失败';
      emit();
    } finally {
      await handle?.close().catch(() => {});
      if (activeDownload && activeDownload.seq === mySeq) {
        activeDownload = null;
      }
    }
  }

  async function startDownload() {
    if (disposed) return getPublicState();
    if (phase === 'checking' || phase === 'downloading' || phase === 'installing') return getPublicState();
    if (!selectedUpdate || !selectedUpdate.delta) return getPublicState();

    const updateCtx = selectedUpdate;
    const {delta} = updateCtx;
    const finalFile = path.join(dir, delta.name);

    if (phase === 'ready' && downloadedFile === finalFile) {
      try {
        if (await verifyFileSha256AndSize(finalFile, delta.size, delta.sha256)) {
          return getPublicState();
        }
      } catch {
        // Re-download if the cached file is missing or corrupted.
      }
      downloadedFile = null;
    }

    const mySeq = ++downloadSeq;
    const controller = new AbortController();
    phase = 'downloading';
    error = undefined;
    speed = 0;
    if (received === undefined) received = 0;

    let resolveSetup;
    const setupDone = new Promise(resolve => {
      resolveSetup = resolve;
    });

    const downloadPromise = (async () => {
      let setupReleased = false;
      const releaseSetup = () => {
        if (!setupReleased) {
          setupReleased = true;
          resolveSetup();
        }
      };

      try {
        if (typeof buildId !== 'function') {
          throw new Error('Missing buildId verifier');
        }
        const localBuildId = await buildId();
        if (disposed || mySeq !== downloadSeq || controller.signal.aborted) {
          releaseSetup();
          return;
        }
        if (typeof localBuildId !== 'string' || localBuildId !== delta.fromBuild) {
          selectedUpdate = {
            ...updateCtx,
            delta: null,
          };
          downloadedFile = null;
          phase = 'available';
          prompt = 'update';
          size = undefined;
          received = undefined;
          speed = undefined;
          error = '本地程序目录与增量更新基线不匹配，请从官方发布页下载完整包。';
          emit();
          releaseSetup();
          return;
        }

        // Fast-path if verified final file is already on disk.
        try {
          if (await verifyFileSha256AndSize(finalFile, delta.size, delta.sha256, controller.signal)) {
            if (disposed || mySeq !== downloadSeq || controller.signal.aborted) {
              releaseSetup();
              return;
            }
            downloadedFile = finalFile;
            phase = 'ready';
            received = delta.size;
            speed = 0;
            error = undefined;
            emit();
            releaseSetup();
            return;
          }
        } catch {
          // Proceed with download if file is absent or unreadable.
        }

        if (disposed || mySeq !== downloadSeq || controller.signal.aborted) {
          releaseSetup();
          return;
        }

        emit();
        releaseSetup();
        await runDownloadBackground(mySeq, controller, updateCtx);
      } catch (err) {
        if (!disposed && mySeq === downloadSeq && !controller.signal.aborted) {
          phase = 'error';
          speed = 0;
          error = err && err.message ? err.message : '无法验证本地安装目录';
          emit();
        }
        releaseSetup();
      } finally {
        if (activeDownload && activeDownload.seq === mySeq) {
          activeDownload = null;
        }
      }
    })();

    activeDownload = {seq: mySeq, controller, promise: downloadPromise};
    await setupDone;
    return getPublicState();
  }

  async function action(name, arg) {
    await initPromise;
    if (disposed) return getPublicState();

    switch (name) {
      case 'getState':
        return getPublicState();

      case 'ready': {
        readyCalled = true;
        if (persisted.policy === 'undecided' && !consentPrompted) {
          consentPrompted = true;
          prompt = 'consent';
          emit();
        } else if (persisted.policy === 'automatic' && !autoCheckStarted) {
          scheduleStartupAutoCheck();
        }
        return getPublicState();
      }

      case 'setPolicy': {
        if (!POLICIES.has(arg)) {
          throw new Error('Invalid update policy');
        }
        persisted.policy = arg;
        if (prompt === 'consent') prompt = null;
        if (arg !== 'automatic') {
          prompt = null;
          clearAutoCheckTimer();
          if (activeCheck && !activeCheck.manual) {
            await abortActiveCheck();
            if (phase === 'checking') phase = 'idle';
          }
        }
        await enqueuePersist();
        emit();
        if (arg === 'automatic' && readyCalled && !autoCheckStarted) {
          scheduleStartupAutoCheck();
        }
        return getPublicState();
      }

      case 'check':
        if (autoCheckTimer !== null) {
          clearAutoCheckTimer();
          autoCheckStarted = true;
        }
        return runCheck({manual: true});

      case 'skipVersion': {
        if (phase === 'installing') return getPublicState();
        const target = version && (arg === undefined || arg === version) ? version : null;
        if (!target) return getPublicState();
        await abortActiveDownload();
        persisted.skippedVersion = target;
        prompt = null;
        clearUpdateDetails();
        phase = 'idle';
        await enqueuePersist();
        emit();
        return getPublicState();
      }

      case 'clearSkippedVersion': {
        persisted.skippedVersion = null;
        await enqueuePersist();
        emit();
        return getPublicState();
      }

      case 'download':
        return startDownload();

      case 'cancel': {
        if (phase === 'downloading') {
          await abortActiveDownload();
          if (phase === 'downloading') {
            phase = 'paused';
            speed = 0;
            error = undefined;
            emit();
          }
        } else if (phase === 'checking') {
          await abortActiveCheck();
          if (phase === 'checking') {
            phase = 'idle';
            error = undefined;
            emit();
          }
        }
        return getPublicState();
      }

      case 'install': {
        if (phase === 'installing') return getPublicState();
        if (phase !== 'ready' || !selectedUpdate || !selectedUpdate.delta || !downloadedFile) {
          return getPublicState();
        }
        const {manifest, delta, raw, signature} = selectedUpdate;
        const file = downloadedFile;
        try {
          const valid = await verifyFileSha256AndSize(file, delta.size, delta.sha256);
          if (!valid) {
            await fsp.rm(file, {force: true}).catch(() => {});
            downloadedFile = null;
            phase = 'error';
            received = 0;
            speed = 0;
            error = '更新包校验失败，请重新下载。';
            emit();
            return getPublicState();
          }
        } catch {
          downloadedFile = null;
          phase = 'error';
          received = 0;
          speed = 0;
          error = '更新包读取失败，请重新下载。';
          emit();
          return getPublicState();
        }

        phase = 'installing';
        prompt = null;
        error = undefined;
        emit();

        try {
          if (typeof install !== 'function') {
            throw new Error('Install handler unavailable');
          }
          await install({manifest, delta, raw, signature, file});
        } catch (err) {
          if (!disposed) {
            phase = 'error';
            error = err && err.message ? err.message : '安装更新失败';
            emit();
          }
        }
        return getPublicState();
      }

      case 'dismiss': {
        if (prompt !== null) {
          prompt = null;
          emit();
        }
        return getPublicState();
      }

      case 'openRelease': {
        const target =
          typeof arg === 'string' && STRICT_VERSION_RE.test(arg.trim())
            ? arg.trim()
            : version || null;
        if (typeof openRelease === 'function') {
          await openRelease(target);
        }
        return getPublicState();
      }

      default:
        throw new Error(`Unknown update action: ${String(name)}`);
    }
  }

  function dispose() {
    if (disposed) return;
    disposed = true;
    clearAutoCheckTimer();
    checkSeq++;
    downloadSeq++;
    activeCheck?.controller.abort();
    activeDownload?.controller.abort();
    activeCheck = null;
    activeDownload = null;
  }

  return {action, dispose};
}

module.exports = {createUpdateService};
