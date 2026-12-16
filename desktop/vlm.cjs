const {dialog, BrowserWindow, ipcMain, nativeImage, safeStorage} = require('electron');
const fs = require('node:fs/promises');
const path = require('node:path');
const {randomUUID} = require('node:crypto');
const {VlmError, endpoint, complete, verifyOrders, readJson} = require('./vlm-adapter.cjs');

const defaults = {enabled: false, address: '', model: '', timeout: 30};
const validId = value => typeof value === 'string' && /^[a-zA-Z0-9_-]{1,128}$/.test(value);
const validKey = value => typeof value === 'string' && /^[\x21-\x7e]{1,2048}$/.test(value);
const canEncrypt = () => safeStorage.isEncryptionAvailable() &&
  (process.platform !== 'linux' || safeStorage.getSelectedStorageBackend() !== 'basic_text');

function settings(input) {
  if (!input || typeof input.enabled !== 'boolean' || typeof input.address !== 'string' ||
      typeof input.model !== 'string' || !Number.isInteger(input.timeout) || input.timeout < 2 || input.timeout > 120) {
    throw new VlmError('settings');
  }
  const address = input.address ? endpoint(input.address.trim()).url : '';
  const model = input.model.trim();
  if (model.length > 128 || /[\x00-\x1f\x7f]/.test(model) || (input.enabled && (!address || !model))) {
    throw new VlmError('settings');
  }
  return {enabled: input.enabled, address, model, timeout: input.timeout};
}

function syntheticImage() {
  const size = 64;
  const pixels = Buffer.alloc(size * size * 4, 255);
  for (let y = 12; y < size - 12; y++) {
    for (let x = 12; x < size - 12; x++) {
      const offset = (y * size + x) * 4;
      pixels.fill(y < size / 2 ? 35 : 110, offset, offset + 3);
    }
  }
  return nativeImage.createFromBitmap(pixels, {width: size, height: size}).toDataURL();
}

async function askRemote(sender, address, detail, signal) {
  const window = BrowserWindow.fromWebContents(sender);
  if (!window || window.isDestroyed() || signal.aborted) throw new VlmError('canceled');
  const choice = await dialog.showMessageBox(window, {
    type: 'warning', title: '发送 VLM 图像', message: '允许将以下图像发送到视觉服务？',
    detail: '目标：' + address + '\n' + detail,
    buttons: ['取消', '发送'], defaultId: 0, cancelId: 0, noLink: true, signal,
  });
  if (choice.response !== 1 || signal.aborted) throw new VlmError('canceled');
}

async function setupVlm({folder, isMain, reviewScope, getConnection}) {
  const file = path.join(folder, 'vlm.json');
  let config = defaults;
  let key = '', encrypted = '', generation = 0, active;
  let queue = Promise.resolve();
  try {
    const handle = await fs.open(file, 'r');
    let stored;
    try {
      const buffer = Buffer.alloc(16385);
      const {bytesRead} = await handle.read(buffer);
      if (bytesRead > 16384) throw new VlmError('settings');
      stored = JSON.parse(buffer.toString('utf8', 0, bytesRead));
    } finally { await handle.close(); }
    if (stored.version === 1) {
      config = settings(stored);
      if (stored.secret && canEncrypt()) {
        const decoded = JSON.parse(safeStorage.decryptString(Buffer.from(stored.secret, 'base64')));
        if (decoded.address === config.address && validKey(decoded.key)) {
          key = decoded.key;
          encrypted = stored.secret;
        }
      }
    }
  } catch {
    // The connection can still be configured when the local file or key store is unavailable.
  }

  const status = () => ({enabled: config.enabled, generation});
  const view = () => ({...config, hasKey: Boolean(key), sessionKey: Boolean(key && !encrypted)});
  const publish = () => {
    generation++;
    active?.controller.abort();
    for (const window of BrowserWindow.getAllWindows()) {
      if (!window.webContents.isDestroyed()) window.webContents.send('vlm:changed', status());
    }
  };
  const requireMain = event => {
    if (!isMain(event)) throw new VlmError('source');
  };

  async function persist(next, nextKey, nextEncrypted) {
    const temp = file + '.' + randomUUID() + '.tmp';
    try {
      await fs.mkdir(folder, {recursive: true});
      await fs.writeFile(temp, JSON.stringify({version: 1, ...next, secret: nextEncrypted}), {flag: 'wx', mode: 0o600});
      await fs.rename(temp, file);
    } catch {
      throw new VlmError('save');
    } finally {
      await fs.rm(temp, {force: true}).catch(() => {});
    }
    config = next;
    key = nextKey;
    encrypted = nextEncrypted;
    publish();
    return view();
  }

  async function run(sender, id, operation) {
    if (active) return {error: 'busy'};
    const controller = new AbortController();
    const closed = () => controller.abort();
    const navigation = details => { if (details.isMainFrame && !details.isSameDocument) closed(); };
    const rendererGone = () => closed();
    const current = {sender, id, controller, config, key};
    active = current;
    sender.once('destroyed', closed);
    sender.once('render-process-gone', rendererGone);
    sender.on('did-start-navigation', navigation);
    try {
      return await operation(current);
    } catch (error) {
      return {error: controller.signal.aborted ? 'canceled' : error instanceof VlmError ? error.code : 'network'};
    } finally {
      active = undefined;
      sender.removeListener('destroyed', closed);
      sender.removeListener('render-process-gone', rendererGone);
      sender.removeListener('did-start-navigation', navigation);
    }
  }

  const handle = (name, fn) => ipcMain.handle('vlm:' + name, async (event, ...args) => {
    try { return await fn(event, ...args); }
    catch (e) { return {error: e instanceof VlmError ? e.code : 'network'}; }
  });

  function update(operation) {
    const pending = queue.then(operation);
    queue = pending.catch(() => {});
    return pending;
  }
  handle('settings', event => { requireMain(event); return view(); });
  handle('save', (event, input) => {
    requireMain(event);
    const next = settings(input);
    const replacement = input.key;
    if (replacement !== undefined && replacement !== null && !validKey(replacement)) throw new VlmError('settings');
    if (replacement && !next.address) throw new VlmError('settings');
    return update(async () => {
      const nextKey = next.address === config.address && replacement === undefined ? key : replacement || '';
      let secret = nextKey && replacement === undefined ? encrypted : '';
      if (replacement && canEncrypt()) {
        try { secret = safeStorage.encryptString(JSON.stringify({address: next.address, key: nextKey})).toString('base64'); }
        catch { secret = ''; }
      }
      return persist(next, nextKey, secret);
    });
  });
  handle('clear', event => {
    requireMain(event);
    return update(() => persist(defaults, '', ''));
  });

  handle('status', event => {
    if (!reviewScope(event)) throw new VlmError('source');
    return status();
  });
  handle('test', event => {
    requireMain(event);
    if (!config.address || !config.model) throw new VlmError('settings');
    return run(event.sender, 'test', async request => {
      const {config, key, controller} = request;
      if (endpoint(config.address).remote) {
        await askRemote(event.sender, config.address, '范围：一张内置合成图。', controller.signal);
      }
      const deadline = AbortSignal.timeout(config.timeout * 1000);
      try {
        await complete(config, key, syntheticImage(), AbortSignal.any([deadline, controller.signal]));
        return {ok: true};
      } catch (error) {
        if (deadline.aborted) throw new VlmError('timeout');
        throw error;
      }
    });
  });

  handle('review', (event, input) => {
    const scope = reviewScope(event);
    if (!scope || !input || !validId(input.id) || !validId(scope.wid) || !validId(scope.fid) ||
        !Number.isInteger(input.page) || input.page < 0 || input.page > 199 ||
        !Number.isSafeInteger(input.revision) || input.revision < 0) throw new VlmError('source');
    if (!config.enabled) throw new VlmError('disabled');
    const connection = getConnection();
    if (!connection) throw new VlmError('source');

    return run(event.sender, input.id, async request => {
      const {config, key, controller} = request;
      if (endpoint(config.address).remote) {
        await askRemote(event.sender, config.address, '范围：当前附件第 ' + (input.page + 1) + ' 页的整页图像。', controller.signal);
      }
      const deadline = AbortSignal.timeout(config.timeout * 1000);
      const signal = AbortSignal.any([deadline, controller.signal]);
      const url = new URL('/api/v1/workspaces/' + scope.wid + '/documents/' + scope.fid + '/desktop-vlm-page', connection.base);
      url.searchParams.set('revision', String(input.revision));
      url.searchParams.set('page', String(input.page));
      const localOptions = {signal, redirect: 'error', headers: {Authorization: 'Bearer ' + connection.token}};
      try {
        const page = await fetch(url, localOptions);
        if (!page.ok) {
          await page.body?.cancel().catch(() => {});
          throw new VlmError(page.status === 409 ? 'stale' : 'page');
        }
        const {image, groups} = await readJson(page, 4 * 1024 * 1024);
        if (!image || !groups?.length) return {orders: []};
        const choices = await complete(config, key, 'data:image/jpeg;base64,' + image, signal);
        const orders = verifyOrders(choices, groups);
        url.searchParams.set('check', 'true');
        const fresh = await fetch(url, localOptions);
        if (fresh.status !== 204) {
          await fresh.body?.cancel().catch(() => {});
          throw new VlmError('stale');
        }
        signal.throwIfAborted();
        return {orders};
      } catch (error) {
        if (deadline.aborted) throw new VlmError('timeout');
        throw error;
      }
    });
  });
  handle('cancel', (event, id) => {
    if (active?.sender === event.sender && active.id === id && event.senderFrame === event.sender.mainFrame) {
      active.controller.abort();
    }
    return {ok: true};
  });
}

module.exports = {setupVlm};
