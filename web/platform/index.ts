import {createElectronAdapter, hasElectronBridge} from './electron';
import type {PlatformAdapter} from './types';
import {createWebAdapter} from './web';

export * from './types';

export interface PlatformProvider {
  available(): boolean;
  create(): PlatformAdapter;
}

// Trusted boot code decides the host. A broken native bridge must not silently
// change authentication, storage, or file access by switching to Web.
export function selectPlatform(providers: readonly PlatformProvider[]): PlatformAdapter {
  for (const provider of providers) {
    if (provider.available()) return provider.create();
  }
  return createWebAdapter();
}

const providers: readonly PlatformProvider[] = [
  {available: hasElectronBridge, create: createElectronAdapter},
];

export const platform = selectPlatform(providers);
