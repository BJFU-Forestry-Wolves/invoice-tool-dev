import {
  collectUploadFiles,
  createBenchmarkAdapter,
  createOcrAdapter,
  createWebThemeAdapter,
  saveBlob,
} from './shared';
import type {AuthAdapter, PlatformAdapter} from './types';

export function createWebAdapter(): PlatformAdapter {
  const auth: AuthAdapter = {
    async getConnection() {
      return null;
    },
  };

  return {
    kind: 'web',
    capabilities: {
      localInputDirectory: false,
      localOutputDirectory: false,
      localSourceActions: false,
      directoryDropUpload: true,
      nativePreviewWindow: false,
      nativeReviewWindow: false,
      windowControlsOverlay: false,
      asyncThemeBootstrap: false,
      ocrGpuDiagnostics: false,
      localTokenAuth: false,
      sessionAuth: true,
      vlm: false,
      updates: false,
      benchmark: true,
    },
    auth,
    files: {
      async chooseInput() {
        return null;
      },
      async chooseOutput() {
        return null;
      },
      async chooseFile() {
        return null;
      },
      async openResult() {
        throw new Error('浏览器模式不支持打开本地结果目录');
      },
      async sourceAction() {
        /* Desktop-only local file action is hidden in Web mode. */
      },
      saveBlob,
      collectFiles: collectUploadFiles,
    },
    windows: {
      async openPreview() {
        /* Web mode uses the in-page Preview modal instead of a native child window. */
      },
      async openReview() {
        /* Web mode uses the in-page ReviewPanel modal instead of a native child window. */
      },
      setReviewWorking() {
        /* No native review window close guard in Web mode. */
      },
      closeWindow() {
        window.close();
        setTimeout(() => {
          if (!window.closed && location.search) {
            location.assign(location.pathname);
          }
        }, 120);
      },
      onWorkspaceSync() {
        return () => {};
      },
      publishWorkspaceSync() {
        /* In-page modal updates the parent workbench directly. */
      },
      onReviewPreferenceSync() {
        return () => {};
      },
      publishReviewPreferenceSync() {
        /* Single-tab review modal in Web mode. */
      },
    },
    theme: createWebThemeAdapter(),
    ocr: createOcrAdapter(auth, {
      supportsGpuDiagnostics: false,
      supportsDevicePreference: true,
    }),
    vlm: null,
    updates: null,
    benchmark: createBenchmarkAdapter(),
  };
}
