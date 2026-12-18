import {createElectronAdapter, hasElectronBridge} from './electron';
import type {PlatformAdapter} from './types';
import {createWebAdapter} from './web';

export * from './types';

export const platform: PlatformAdapter = hasElectronBridge() ? createElectronAdapter() : createWebAdapter();
