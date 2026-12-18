import type {AuthAdapter} from './types';

let csrf = '';

export function setCSRF(value: string): void {
  csrf = value;
}

export function isSameOriginBusinessPath(path: string): boolean {
  if (typeof window === 'undefined' || !window.location?.href) return false;
  let base: URL;
  let target: URL;
  try {
    base = new URL(window.location.href);
    target = new URL(path, base);
  } catch {
    return false;
  }
  if (base.origin === 'null') return false;
  if (target.protocol !== 'http:' && target.protocol !== 'https:') return false;
  if (target.origin !== base.origin) return false;
  if (target.username || target.password) return false;
  return target.pathname.startsWith('/api/');
}

export async function requestWithAuth<T = any>(
  auth: AuthAdapter,
  path: string,
  options: RequestInit = {},
): Promise<T> {
  const trusted = isSameOriginBusinessPath(path);
  const headers = new Headers(options.headers);
  if (trusted) {
    const local = await auth.getConnection();
    if (local?.token) headers.set('Authorization', 'Bearer ' + local.token);
    if (csrf) headers.set('X-CSRF-Token', csrf);
  } else {
    headers.delete('Authorization');
    headers.delete('X-CSRF-Token');
  }
  if (options.body && !(options.body instanceof FormData) && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json');
  }
  const response = await fetch(path, {
    ...options,
    headers,
    credentials: trusted ? 'same-origin' : 'omit',
  });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    const detail = body.detail;
    throw new Error(
      response.status === 401
        ? '请登录'
        : typeof detail === 'object'
          ? `${detail.message || '输入无效'}${detail.diagnostic_id ? '（诊断 ' + detail.diagnostic_id + '）' : ''}`
          : detail || `请求失败 (${response.status})`,
    );
  }
  if (response.headers.get('Content-Type')?.includes('application/json')) return response.json();
  return response as T;
}
