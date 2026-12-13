// Local WebView2 bridge. Only file objects selected by the user cross into the native host.
(() => {
  const host = window.chrome.webview;
  const waiting = new Map();
  let seq = 0,
    progress = () => {},
    cancelled = false,
    working = false;
  const request = (method, payload = {}, files = []) =>
    new Promise((resolve, reject) => {
      const id = ++seq;
      waiting.set(id, { resolve, reject });
      try {
        if (files.length) host.postMessageWithAdditionalObjects({ id, method, payload }, files);
        else host.postMessage({ id, method, payload });
      } catch (e) {
        waiting.delete(id);
        reject(e);
      }
    });
  host.addEventListener('message', (event) => {
    const m = event.data;
    if (m.progress) {
      progress({ ...current, ...m.progress });
      return;
    }
    const w = waiting.get(m.id);
    if (!w) return;
    waiting.delete(m.id);
    if (m.error) w.reject(new Error(m.error));
    else w.resolve(m.result);
  });
  let current = {};
  async function batch(fn) {
    if (working) throw Error('已有任务正在进行');
    working = true;
    cancelled = false;
    await request('busy', { value: true });
    try {
      return await fn();
    } finally {
      working = false;
      current = {};
      progress(null);
      await request('busy', { value: false });
    }
  }
  async function importList(pick) {
    return batch(async () => {
      const picked = await pick();
      if (!picked) return null;
      const { files, errors: rejected } = picked,
        added = [],
        existing = [];
      if (!files.length && !rejected.length) throw Error('请选择 PDF、图片或含发票的文件夹');
      for (const [index, f] of files.entries()) {
        if (cancelled) break;
        progress({ stage: '正在导入', index: index + 1, total: files.length, name: f.name });
        try {
          const result = await request('add', { ticket: f.ticket });
          (result.duplicate ? existing : added).push(result.id);
        } catch (e) {
          rejected.push(f.name + ' · ' + e.message);
        }
      }
      return { added, existing, rejected, stopped: cancelled };
    });
  }
  async function read(ids, force = false) {
    return batch(async () => {
      const result = { ready: 0, review: 0, failed: 0, errors: [] };
      for (const [i, id] of [...new Set(ids)].entries()) {
        if (cancelled) break;
        current = { index: i + 1, total: ids.length, id, stage: '本地识别中' };
        progress(current);
        try {
          const row = await request('recognition.run', { id, force });
          result[row.state]++;
          progress({ ...current, row });
        } catch (e) {
          result.failed++;
          result.errors.push(e.message);
        }
      }
      return { ...result, stopped: cancelled };
    });
  }
  const api = {
    onProgress: (fn) => {
      progress = fn;
    },
    read,
    stop: () => {
      cancelled = true;
    },
    choose: (folder) => importList(() => request('choose', { folder })),
    drop: (files) => importList(() => request('drop', {}, files)),
    detail: (id) => request('review.detail', { id }),
    review: (op, payload) => request('review.'+op, payload),
    appearance: (choice,effective,save) => request('appearance',{choice,effective,save}),
    readyToClose: () => request('readyToClose'),
    preview: (id, page) => request('preview', { id, page }),
    save: (id, fields) => request('save', { id, fields }),
    archive: (ids, archive) => request('archive', { ids, archive }),
    destination: (reset) => request('destination', { reset }),
    reveal: (id, book) => request('reveal', { id, book }),
    export: (ids, options) =>
      batch(() => {
        progress({ stage: '生成报销表', index: 1, total: 1 });
        return request('export', { ids, ...options });
      }),
  };
  for (const op of ['list', 'history', 'info', 'minimize', 'maximize', 'close']) api[op] = () => request(op);
  window.studio = Object.freeze(api);
})();
