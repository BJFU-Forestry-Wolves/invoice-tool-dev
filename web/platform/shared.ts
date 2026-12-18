import {requestWithAuth} from './http';
import {
  DEFAULT_ID,
  defaultLibrary,
  defaultPreference,
  exportTheme,
  findTheme,
  importTheme,
  listThemes,
  putTheme,
  readLibrary,
  readSettings,
  removeTheme,
  themeTokens,
  validateTheme,
  type Library,
  type Mode as ThemeMode,
  type Preference,
  type State as ThemeState,
  type Theme as ThemeDefinition,
} from './theme-engine';
import type {
  AuthAdapter,
  BenchmarkAdapter,
  BenchmarkSession,
  OcrAdapter,
  OcrGpuInfo,
  OcrModelsStatus,
  ThemeAdapter,
  UploadEntry,
} from './types';

const THEME_STORAGE_KEY = 'invoice-workbench-theme';

interface EntryFile extends FileSystemEntry {
  file(success: (file: File) => void, error?: (err: unknown) => void): void;
}

interface EntryDirectoryReader {
  readEntries(success: (entries: FileSystemEntry[]) => void, error?: (err: unknown) => void): void;
}

interface EntryDirectory extends FileSystemEntry {
  createReader(): EntryDirectoryReader;
}

interface BenchmarkSamples {
  frames: number[];
  interactions: number[];
  reset: () => void;
}

interface WindowWithBenchmark extends Window {
  benchmark?: BenchmarkSamples;
}

export function saveBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function toUploadReadError(error: unknown, fallback: string): Error {
  if (error instanceof Error) return error;
  if (error && typeof error === 'object' && 'message' in error && typeof (error as {message?: unknown}).message === 'string') {
    const message = (error as {message: string}).message;
    if (message) return new Error(message);
  }
  if (typeof error === 'string' && error) return new Error(error);
  return new Error(fallback);
}

function readAllDirectoryEntries(reader: EntryDirectoryReader, name: string): Promise<FileSystemEntry[]> {
  return new Promise((resolve, reject) => {
    const collected: FileSystemEntry[] = [];
    const next = () => {
      reader.readEntries(
        batch => {
          if (!batch.length) {
            resolve(collected);
            return;
          }
          collected.push(...batch);
          next();
        },
        error => reject(toUploadReadError(error, `读取拖放目录失败：${name}`)),
      );
    };
    next();
  });
}

async function readEntry(entry: FileSystemEntry, prefix: string): Promise<UploadEntry[]> {
  if (entry.isFile) {
    const fileEntry = entry as EntryFile;
    return new Promise((resolve, reject) => {
      fileEntry.file(
        file => resolve([{file, relativePath: prefix ? `${prefix}/${file.name}` : file.name}]),
        error => reject(toUploadReadError(error, `读取拖放文件失败：${fileEntry.name}`)),
      );
    });
  }
  if (entry.isDirectory) {
    const dirEntry = entry as EntryDirectory;
    const nextPrefix = prefix ? `${prefix}/${entry.name}` : entry.name;
    const children = await readAllDirectoryEntries(dirEntry.createReader(), entry.name);
    const nested = await Promise.all(children.map(child => readEntry(child, nextPrefix)));
    return nested.flat();
  }
  return [];
}

function isFileList(input: FileList | DataTransfer): input is FileList {
  return 'length' in input && !('items' in input);
}

export async function collectUploadFiles(input: FileList | DataTransfer | null): Promise<UploadEntry[]> {
  if (!input) return [];
  if (isFileList(input)) {
    return Array.from(input).map(file => ({
      file,
      relativePath: file.webkitRelativePath ? file.webkitRelativePath.split('/').slice(1).join('/') || file.name : file.name,
    }));
  }
  const items = Array.from(input.items ?? []);
  const fileItems = items.filter(item => item.kind === undefined || item.kind === 'file');
  const entries = fileItems
    .map(item => (typeof item.webkitGetAsEntry === 'function' ? item.webkitGetAsEntry() : null))
    .filter((entry): entry is FileSystemEntry => entry !== null);
  if (entries.length) {
    if (entries.length < fileItems.length) {
      throw new Error('部分拖放文件或目录无法读取');
    }
    const singleRootDir = entries.length === 1 && entries[0].isDirectory;
    if (singleRootDir) {
      const children = await readAllDirectoryEntries((entries[0] as EntryDirectory).createReader(), entries[0].name);
      const nested = await Promise.all(children.map(child => readEntry(child, '')));
      return nested.flat();
    }
    const collected = await Promise.all(entries.map(entry => readEntry(entry, '')));
    return collected.flat();
  }
  return Array.from(input.files ?? []).map(file => ({file, relativePath: file.name}));
}

export function subscribeBroadcast<T>(channelName: string, listener: (payload: T) => void): () => void {
  if (typeof BroadcastChannel === 'undefined') return () => {};
  const channel = new BroadcastChannel(channelName);
  channel.onmessage = event => listener(event.data as T);
  return () => channel.close();
}

export function postBroadcast<T>(channelName: string, payload: T): void {
  if (typeof BroadcastChannel === 'undefined') return;
  const channel = new BroadcastChannel(channelName);
  channel.postMessage(payload);
  channel.close();
}

export function createBenchmarkAdapter(): BenchmarkAdapter {
  return {
    startSession(): BenchmarkSession {
      let frameId = 0;
      let last = 0;
      const samples: BenchmarkSamples = {
        frames: [],
        interactions: [],
        reset() {
          this.frames.length = 0;
          this.interactions.length = 0;
          last = 0;
        },
      };
      (window as WindowWithBenchmark).benchmark = samples;
      const tick = (now: number) => {
        if (last && samples.frames.length < 20000) samples.frames.push(now - last);
        last = now;
        frameId = requestAnimationFrame(tick);
      };
      frameId = requestAnimationFrame(tick);
      return {
        recordInteraction(durationMs: number) {
          samples.interactions.push(durationMs);
        },
        dispose() {
          cancelAnimationFrame(frameId);
        },
      };
    },
  };
}

export function createOcrAdapter(
  auth: AuthAdapter,
  options: {supportsGpuDiagnostics: boolean; supportsDevicePreference?: boolean},
): OcrAdapter {
  return {
    supportsGpuDiagnostics: options.supportsGpuDiagnostics,
    supportsDevicePreference: options.supportsDevicePreference ?? true,
    getModels: () => requestWithAuth<OcrModelsStatus>(auth, '/api/v1/models'),
    installModels: (source, requestKey = crypto.randomUUID()) =>
      requestWithAuth(auth, '/api/v1/models/install', {
        method: 'POST',
        body: JSON.stringify({source, request_key: requestKey}),
      }),
    onModelsFocus(listener) {
      const onFocus = () => listener();
      window.addEventListener('focus', onFocus);
      return () => window.removeEventListener('focus', onFocus);
    },
    controlPausedGpuTask: (taskId, action) =>
      requestWithAuth(auth, `/api/v1/tasks/${encodeURIComponent(taskId)}/gpu/${action}`, {
        method: 'POST',
      }),
    getGpuDevices: () => {
      if (!options.supportsGpuDiagnostics) {
        return Promise.reject(new Error('浏览器模式不支持桌面 OCR 设备诊断'));
      }
      return requestWithAuth<OcrGpuInfo>(auth, '/api/v1/ocr/devices');
    },
    benchmarkGpu: () => {
      if (!options.supportsGpuDiagnostics) {
        return Promise.reject(new Error('浏览器模式不支持桌面 OCR 设备诊断'));
      }
      return requestWithAuth<OcrGpuInfo>(auth, '/api/v1/ocr/benchmark', {method: 'POST'});
    },
  };
}

export function createWebThemeAdapter(): ThemeAdapter {
  const system = matchMedia('(prefers-color-scheme: dark)');
  const listeners = new Set<(state: ThemeState) => void>();
  let library: Library = defaultLibrary();
  let preference: Preference = defaultPreference();
  let preview: {theme: ThemeDefinition; choice: ThemeMode} | undefined;

  function read() {
    try {
      const source = localStorage.getItem(THEME_STORAGE_KEY);
      if (!source || source.length > 2 * 1024 * 1024) return;
      const stored = ['light', 'dark', 'system'].includes(source) ? source : JSON.parse(source);
      const nextLibrary = stored?.library ? readLibrary(stored.library) : defaultLibrary();
      ({library, preference} = readSettings(stored?.preference ?? stored, nextLibrary));
    } catch {
      /* A damaged browser profile is left in storage for recovery. */
    }
  }

  function resolve(): ThemeState {
    const choice = preview?.choice ?? preference.choice;
    const resolved = choice === 'system' ? (system.matches ? 'dark' : 'light') : choice;
    const theme = preview?.theme ?? findTheme(library, preference.activeId)!;
    return {
      choice,
      resolved,
      activeId: preference.activeId,
      theme,
      tokens: themeTokens(theme, resolved),
      previewing: Boolean(preview),
    };
  }

  read();
  let currentState = resolve();

  function emit(next: ThemeState): ThemeState {
    currentState = next;
    listeners.forEach(listener => listener(next));
    return next;
  }

  function persist(): ThemeState {
    const next = emit(resolve());
    try {
      localStorage.setItem(THEME_STORAGE_KEY, JSON.stringify({library, preference}));
    } catch {
      /* The selection still works for the current tab. */
    }
    return next;
  }

  system.addEventListener('change', () => {
    if (currentState.choice === 'system') emit(resolve());
  });

  window.addEventListener('storage', event => {
    if (event.key !== THEME_STORAGE_KEY && event.key !== null) return;
    library = defaultLibrary();
    preference = defaultPreference();
    preview = undefined;
    read();
    emit(resolve());
  });

  return {
    getInitialState: () => currentState,
    async getTheme() {
      return currentState;
    },
    async setTheme(choice) {
      preference = {...preference, choice};
      preview = undefined;
      return persist();
    },
    async listThemes() {
      return listThemes(library);
    },
    async validateTheme(theme) {
      return validateTheme(theme);
    },
    async previewTheme(theme, choice) {
      const checked = validateTheme(theme).theme;
      if (!checked) throw new Error('请先修正主题校验问题');
      preview = {theme: checked, choice};
      return emit(resolve());
    },
    async cancelThemePreview() {
      preview = undefined;
      return emit(resolve());
    },
    async saveTheme(theme, id) {
      if (id && !Object.hasOwn(library.themes, id)) throw new Error('请选择可编辑的主题');
      const nextId = id ?? 'user-' + crypto.randomUUID();
      library = putTheme(library, nextId, theme);
      persist();
      return nextId;
    },
    async applyTheme(activeId, choice) {
      if (!findTheme(library, activeId)) throw new Error('主题不存在');
      preference = {...preference, activeId, choice};
      preview = undefined;
      return persist();
    },
    async deleteTheme(id) {
      library = removeTheme(library, id);
      if (preference.activeId === id) preference = {...preference, activeId: DEFAULT_ID};
      preview = undefined;
      return persist();
    },
    async importTheme(source) {
      return importTheme(source);
    },
    async exportTheme(theme) {
      return exportTheme(theme);
    },
    onThemeChange(listener) {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
  };
}
