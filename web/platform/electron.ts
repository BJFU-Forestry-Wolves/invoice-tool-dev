import type {
  Entry as ThemeEntry,
  Issue as ThemeIssue,
  Mode as ThemeMode,
  State as ThemeState,
  Theme as ThemeDefinition,
} from './theme-engine';
import {
  collectUploadFiles,
  createBenchmarkAdapter,
  createOcrAdapter,
  createWebThemeAdapter,
  postBroadcast,
  saveBlob,
  subscribeBroadcast,
} from './shared';
import type {
  AuthAdapter,
  LocalConnection,
  PlatformAdapter,
  ReviewPreferenceMessage,
  ThemeAdapter,
  UpdateAdapter,
  VlmAdapter,
} from './types';

interface DesktopBridge {
  vlm?: VlmAdapter;
  updates?: UpdateAdapter;
  chooseInput: () => Promise<string | null>;
  openPreview: (wid: string, fid: string) => Promise<void>;
  openReview: (wid: string, fid: string) => Promise<void>;
  setReviewWorking: (working: boolean) => void;
  chooseOutput: () => Promise<string | null>;
  openResult: (wid: string, name: string, output: string, action?: string) => Promise<string>;
  chooseFile: () => Promise<string | null>;
  connection: () => Promise<LocalConnection | null>;
  sourceAction: (wid: string, fid: string, action: string) => Promise<void>;
  getTheme: () => Promise<ThemeState>;
  setTheme: (choice: ThemeMode) => Promise<ThemeState>;
  listThemes: () => Promise<ThemeEntry[]>;
  validateTheme: (theme: unknown) => Promise<{theme?: ThemeDefinition; issues: ThemeIssue[]}>;
  previewTheme: (theme: ThemeDefinition, choice: ThemeMode) => Promise<ThemeState>;
  cancelThemePreview: () => Promise<ThemeState>;
  saveTheme: (theme: ThemeDefinition, id?: string) => Promise<string>;
  applyTheme: (id: string, choice: ThemeMode) => Promise<ThemeState>;
  deleteTheme: (id: string) => Promise<ThemeState>;
  importTheme: (source: string) => Promise<ThemeDefinition>;
  exportTheme: (theme: ThemeDefinition) => Promise<string>;
  onThemeChange: (listener: (state: ThemeState) => void) => () => void;
}

type WindowWithDesktop = Window & {desktop?: Partial<DesktopBridge>};

const hasFn = (value: unknown): value is (...args: any[]) => any => typeof value === 'function';

const getDesktopBridge = (): Partial<DesktopBridge> | undefined => {
  const desktop = (window as WindowWithDesktop).desktop;
  return desktop && typeof desktop === 'object' && hasFn(desktop.connection) ? desktop : undefined;
};

export const hasElectronBridge = (): boolean => Boolean(getDesktopBridge());

function isValidConnection(value: unknown): value is LocalConnection {
  if (!value || typeof value !== 'object') return false;
  const candidate = value as Partial<LocalConnection>;
  return typeof candidate.base === 'string' && typeof candidate.token === 'string' && candidate.token.length > 0;
}

const THEME_METHODS: Array<keyof DesktopBridge> = [
  'getTheme',
  'setTheme',
  'listThemes',
  'validateTheme',
  'previewTheme',
  'cancelThemePreview',
  'saveTheme',
  'applyTheme',
  'deleteTheme',
  'importTheme',
  'exportTheme',
  'onThemeChange',
];

function hasThemeMethods(desktop: Partial<DesktopBridge>): desktop is Partial<DesktopBridge> & Pick<DesktopBridge,
  'getTheme' | 'setTheme' | 'listThemes' | 'validateTheme' | 'previewTheme' | 'cancelThemePreview' |
  'saveTheme' | 'applyTheme' | 'deleteTheme' | 'importTheme' | 'exportTheme' | 'onThemeChange'
> {
  return THEME_METHODS.every(method => hasFn(desktop[method]));
}

function hasVlmMethods(value: unknown): value is VlmAdapter {
  if (!value || typeof value !== 'object') return false;
  const vlm = value as Partial<VlmAdapter>;
  return (
    hasFn(vlm.settings) &&
    hasFn(vlm.save) &&
    hasFn(vlm.clear) &&
    hasFn(vlm.test) &&
    hasFn(vlm.status) &&
    hasFn(vlm.review) &&
    hasFn(vlm.cancel) &&
    hasFn(vlm.onChange)
  );
}

const UPDATE_METHODS: Array<keyof UpdateAdapter> = [
  'getState',
  'check',
  'setPolicy',
  'skipVersion',
  'clearSkippedVersion',
  'download',
  'cancel',
  'install',
  'dismiss',
  'openRelease',
  'ready',
  'onChange',
];

function hasUpdateMethods(value: unknown): value is UpdateAdapter {
  if (!value || typeof value !== 'object') return false;
  const updates = value as Partial<UpdateAdapter>;
  return UPDATE_METHODS.every(method => hasFn(updates[method]));
}

function createElectronUpdateAdapter(updates: UpdateAdapter): UpdateAdapter {
  return {
    getState: () => cleanIpcError(updates.getState()),
    check: () => cleanIpcError(updates.check()),
    setPolicy: policy => cleanIpcError(updates.setPolicy(policy)),
    skipVersion: version => cleanIpcError(updates.skipVersion(version)),
    clearSkippedVersion: () => cleanIpcError(updates.clearSkippedVersion()),
    download: () => cleanIpcError(updates.download()),
    cancel: () => cleanIpcError(updates.cancel()),
    install: () => cleanIpcError(updates.install()),
    dismiss: () => cleanIpcError(updates.dismiss()),
    openRelease: () => cleanIpcError(updates.openRelease()),
    ready: () => cleanIpcError(updates.ready()),
    onChange: listener => updates.onChange(listener),
  };
}

function cleanIpcError<T>(promise: Promise<T>): Promise<T> {
  return promise.catch((error: unknown) => {
    const message = error instanceof Error ? error.message : String(error);
    throw new Error(message.replace(/^Error invoking remote method '[^']+': Error: /, ''));
  });
}

function createElectronThemeAdapter(
  desktop: Pick<DesktopBridge,
    'getTheme' | 'setTheme' | 'listThemes' | 'validateTheme' | 'previewTheme' | 'cancelThemePreview' |
    'saveTheme' | 'applyTheme' | 'deleteTheme' | 'importTheme' | 'exportTheme' | 'onThemeChange'
  >,
): ThemeAdapter {
  return {
    getInitialState: () => undefined,
    getTheme: () => cleanIpcError(desktop.getTheme()),
    setTheme: choice => cleanIpcError(desktop.setTheme(choice)),
    listThemes: () => cleanIpcError(desktop.listThemes()),
    validateTheme: theme => cleanIpcError(desktop.validateTheme(theme)),
    previewTheme: (theme, choice) => cleanIpcError(desktop.previewTheme(theme, choice)),
    cancelThemePreview: () => cleanIpcError(desktop.cancelThemePreview()),
    saveTheme: (theme, id) => cleanIpcError(desktop.saveTheme(theme, id)),
    applyTheme: (id, choice) => cleanIpcError(desktop.applyTheme(id, choice)),
    deleteTheme: id => cleanIpcError(desktop.deleteTheme(id)),
    importTheme: source => cleanIpcError(desktop.importTheme(source)),
    exportTheme: theme => cleanIpcError(desktop.exportTheme(theme)),
    onThemeChange: listener => desktop.onThemeChange(listener),
  };
}

export function createElectronAdapter(): PlatformAdapter {
  const desktop = getDesktopBridge();
  if (!desktop) throw new Error('Electron desktop bridge is unavailable');

  let cachedConnection: LocalConnection | undefined;
  let pendingConnection: Promise<LocalConnection | null> | undefined;

  const auth: AuthAdapter = {
    getConnection() {
      if (cachedConnection) return Promise.resolve(cachedConnection);
      if (!pendingConnection) {
        let raw: Promise<LocalConnection | null>;
        try {
          raw = Promise.resolve(desktop.connection!());
        } catch (error) {
          return Promise.reject(error);
        }
        const current = raw
          .then(conn => {
            if (isValidConnection(conn)) {
              cachedConnection = conn;
              return conn;
            }
            return null;
          })
          .finally(() => {
            if (pendingConnection === current) {
              pendingConnection = undefined;
            }
          });
        pendingConnection = current;
      }
      return pendingConnection;
    },
  };

  const themeSupported = hasThemeMethods(desktop);
  const vlm = hasVlmMethods(desktop.vlm) ? desktop.vlm : null;
  const updates = hasUpdateMethods(desktop.updates) ? createElectronUpdateAdapter(desktop.updates) : null;

  return {
    kind: 'electron',
    capabilities: {
      localInputDirectory: hasFn(desktop.chooseInput),
      localOutputDirectory: hasFn(desktop.chooseOutput) && hasFn(desktop.openResult),
      localSourceActions: hasFn(desktop.sourceAction) && hasFn(desktop.chooseFile),
      directoryDropUpload: true,
      nativePreviewWindow: hasFn(desktop.openPreview),
      nativeReviewWindow: hasFn(desktop.openReview),
      windowControlsOverlay: true,
      asyncThemeBootstrap: themeSupported,
      ocrGpuDiagnostics: true,
      localTokenAuth: true,
      sessionAuth: false,
      vlm: Boolean(vlm),
      updates: Boolean(updates),
      benchmark: true,
    },
    auth,
    files: {
      chooseInput: () => (hasFn(desktop.chooseInput) ? desktop.chooseInput() : Promise.resolve(null)),
      chooseOutput: () => (hasFn(desktop.chooseOutput) ? desktop.chooseOutput() : Promise.resolve(null)),
      chooseFile: () => (hasFn(desktop.chooseFile) ? desktop.chooseFile() : Promise.resolve(null)),
      openResult: (wid, name, output, action) =>
        hasFn(desktop.openResult)
          ? desktop.openResult(wid, name, output, action)
          : Promise.reject(new Error('当前桌面桥接不支持打开本地结果目录')),
      sourceAction: (wid, fid, action) =>
        hasFn(desktop.sourceAction) ? desktop.sourceAction(wid, fid, action) : Promise.resolve(),
      saveBlob,
      collectFiles: collectUploadFiles,
    },
    windows: {
      openPreview: (wid, fid) => (hasFn(desktop.openPreview) ? desktop.openPreview(wid, fid) : Promise.resolve()),
      openReview: (wid, fid) => (hasFn(desktop.openReview) ? desktop.openReview(wid, fid) : Promise.resolve()),
      setReviewWorking: working => {
        if (hasFn(desktop.setReviewWorking)) desktop.setReviewWorking(working);
      },
      closeWindow: () => window.close(),
      onWorkspaceSync: (wid, listener) => subscribeBroadcast('invoice-review-' + wid, listener),
      publishWorkspaceSync: wid => postBroadcast('invoice-review-' + wid, null),
      onReviewPreferenceSync: listener =>
        subscribeBroadcast<ReviewPreferenceMessage>('invoice-review-preferences', listener),
      publishReviewPreferenceSync: value => postBroadcast('invoice-review-preferences', value),
    },
    theme: themeSupported ? createElectronThemeAdapter(desktop) : createWebThemeAdapter(),
    ocr: createOcrAdapter(auth, {
      supportsGpuDiagnostics: true,
      supportsDevicePreference: true,
    }),
    vlm,
    updates,
    benchmark: createBenchmarkAdapter(),
  };
}
