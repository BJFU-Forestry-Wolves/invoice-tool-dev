import type {
  Entry as ThemeEntry,
  Issue as ThemeIssue,
  Mode as ThemeMode,
  State as ThemeState,
  Theme as ThemeDefinition,
} from './theme-engine';

export type PlatformKind = 'electron' | 'web';

export interface PlatformCapabilities {
  localInputDirectory: boolean;
  localOutputDirectory: boolean;
  localSourceActions: boolean;
  directoryDropUpload: boolean;
  nativePreviewWindow: boolean;
  nativeReviewWindow: boolean;
  windowControlsOverlay: boolean;
  asyncThemeBootstrap: boolean;
  ocrGpuDiagnostics: boolean;
  localTokenAuth: boolean;
  sessionAuth: boolean;
  vlm: boolean;
  updates: boolean;
  benchmark: boolean;
}

export interface LocalConnection {
  base: string;
  token: string;
}

export interface AuthAdapter {
  getConnection(): Promise<LocalConnection | null>;
}

export interface UploadEntry {
  file: File;
  relativePath: string;
}

export interface FilesAdapter {
  chooseInput(): Promise<string | null>;
  chooseOutput(): Promise<string | null>;
  chooseFile(): Promise<string | null>;
  openResult(wid: string, name: string, output: string, action?: string): Promise<string>;
  sourceAction(wid: string, fid: string, action: string): Promise<void>;
  saveBlob(blob: Blob, filename: string): void;
  collectFiles(input: FileList | DataTransfer | null): Promise<UploadEntry[]>;
}

export interface ReviewPreferenceMessage {
  full_source_check: boolean;
}

export interface WindowsAdapter {
  openPreview(wid: string, fid: string): Promise<void>;
  openReview(wid: string, fid: string): Promise<void>;
  setReviewWorking(working: boolean): void;
  closeWindow(): void;
  onWorkspaceSync(wid: string, listener: () => void): () => void;
  publishWorkspaceSync(wid: string): void;
  onReviewPreferenceSync(listener: (value: ReviewPreferenceMessage) => void): () => void;
  publishReviewPreferenceSync(value: ReviewPreferenceMessage): void;
}

export interface ThemeAdapter {
  getInitialState(): ThemeState | undefined;
  getTheme(): Promise<ThemeState>;
  setTheme(choice: ThemeMode): Promise<ThemeState>;
  listThemes(): Promise<ThemeEntry[]>;
  validateTheme(theme: unknown): Promise<{theme?: ThemeDefinition; issues: ThemeIssue[]}>;
  previewTheme(theme: ThemeDefinition, choice: ThemeMode): Promise<ThemeState>;
  cancelThemePreview(): Promise<ThemeState>;
  saveTheme(theme: ThemeDefinition, id?: string): Promise<string>;
  applyTheme(id: string, choice: ThemeMode): Promise<ThemeState>;
  deleteTheme(id: string): Promise<ThemeState>;
  importTheme(source: string): Promise<ThemeDefinition>;
  exportTheme(theme: ThemeDefinition): Promise<string>;
  onThemeChange(listener: (state: ThemeState) => void): () => void;
}

export interface OcrGpuDevice {
  id: string;
  name: string;
  directx12: boolean;
}

export interface OcrGpuInfo {
  devices: OcrGpuDevice[];
  selected: string | null;
  seconds: Record<string, number>;
  diagnostics: Record<string, string>;
  actual: string | null;
  provider: string | null;
}

export interface OcrModelsDevice {
  id: string;
  label: string;
  available: boolean;
}

export interface OcrModelsStatus {
  ready: boolean;
  embedded?: boolean;
  installing?: boolean;
  can_install?: boolean;
  message?: string;
  directory?: string;
  version?: string;
  validation_message?: string;
  task?: any;
  devices?: OcrModelsDevice[];
  [key: string]: any;
}

export interface OcrAdapter {
  readonly supportsGpuDiagnostics: boolean;
  readonly supportsDevicePreference: boolean;
  getModels(): Promise<OcrModelsStatus>;
  installModels(source: string, requestKey?: string): Promise<any>;
  onModelsFocus(listener: () => void): () => void;
  controlPausedGpuTask(taskId: string, action: 'retry' | 'cancel'): Promise<any>;
  getGpuDevices(): Promise<OcrGpuInfo>;
  benchmarkGpu(): Promise<OcrGpuInfo>;
}

export type VlmSettings = {enabled: boolean; address: string; model: string; timeout: number};
export type VlmSettingsView = VlmSettings & {hasKey: boolean; sessionKey: boolean};
export type VlmStatus = {enabled: boolean; generation: number};
export type VlmField = 'number' | 'amount' | 'purchase' | 'payment';
export type VlmSuggestion = {value: string; evidence: string; page: number; bbox: number[] | null};
export type VlmSuggestedOrder = Record<VlmField, VlmSuggestion | null>;
export type VlmError = {error: string};
export type VlmResult<T> = Promise<T | VlmError>;

export interface VlmAdapter {
  settings(): VlmResult<VlmSettingsView>;
  save(value: VlmSettings & {key?: string | null}): VlmResult<VlmSettingsView>;
  clear(): VlmResult<VlmSettingsView>;
  test(): VlmResult<{ok: true}>;
  status(): VlmResult<VlmStatus>;
  review(scope: {id: string; page: number; revision: number}): VlmResult<{orders: VlmSuggestedOrder[]}>;
  cancel(id: string): Promise<unknown>;
  onChange(callback: (status: VlmStatus) => void): () => void;
}

export type UpdatePolicy = 'undecided' | 'automatic' | 'never';

export type UpdatePhase =
  | 'idle'
  | 'checking'
  | 'available'
  | 'downloading'
  | 'paused'
  | 'ready'
  | 'error'
  | 'latest'
  | 'installing';

export type UpdatePrompt = 'consent' | 'update' | null;

export interface UpdateState {
  current: string;
  policy: UpdatePolicy;
  skippedVersion: string | null;
  lastCheckedAt: string | null;
  phase: UpdatePhase;
  prompt: UpdatePrompt;
  version?: string;
  notes?: string;
  size?: number;
  fullSize?: number;
  received?: number;
  speed?: number;
  error?: string;
  installed: boolean;
}

export interface UpdateAdapter {
  getState(): Promise<UpdateState>;
  check(): Promise<UpdateState>;
  setPolicy(policy: UpdatePolicy): Promise<UpdateState>;
  skipVersion(version?: string): Promise<UpdateState>;
  clearSkippedVersion(): Promise<UpdateState>;
  download(): Promise<UpdateState>;
  cancel(): Promise<UpdateState>;
  install(): Promise<UpdateState>;
  dismiss(): Promise<UpdateState>;
  openRelease(): Promise<UpdateState>;
  ready(): Promise<UpdateState>;
  onChange(listener: (state: UpdateState) => void): () => void;
}

export interface BenchmarkSession {
  recordInteraction(durationMs: number): void;
  dispose(): void;
}

export interface BenchmarkAdapter {
  startSession(): BenchmarkSession;
}

export interface PlatformAdapter {
  readonly kind: PlatformKind;
  readonly capabilities: PlatformCapabilities;
  readonly auth: AuthAdapter;
  readonly files: FilesAdapter;
  readonly windows: WindowsAdapter;
  readonly theme: ThemeAdapter;
  readonly ocr: OcrAdapter;
  readonly vlm: VlmAdapter | null;
  readonly updates: UpdateAdapter | null;
  readonly benchmark: BenchmarkAdapter;
}
