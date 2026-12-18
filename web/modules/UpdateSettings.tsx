import {useEffect, useRef, useState} from 'react';
import {taskIsActive} from '../api';
import {platform, type UpdatePolicy, type UpdateState} from '../platform';
import type {Workbench} from './useWorkbench';

export function formatVersion(version?: string | null): string {
  if (!version) return '—';
  return /^[vV]/.test(version) ? version : `v${version}`;
}

export function formatBytes(bytes?: number): string {
  if (typeof bytes !== 'number' || !Number.isFinite(bytes) || bytes < 0) return '—';
  if (bytes < 1024) return `${Math.round(bytes)} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

export function formatDuration(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) return '计算中…';
  const total = Math.ceil(seconds);
  if (total < 60) return `${total} 秒`;
  const minutes = Math.floor(total / 60);
  const remSeconds = total % 60;
  if (minutes < 60) return remSeconds ? `${minutes} 分 ${remSeconds} 秒` : `${minutes} 分钟`;
  const hours = Math.floor(minutes / 60);
  const remMinutes = minutes % 60;
  return remMinutes ? `${hours} 小时 ${remMinutes} 分` : `${hours} 小时`;
}

export function formatCheckedTime(iso: string | null): string {
  if (!iso) return '尚未检查';
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? iso : date.toLocaleString();
}

export function getSavings(size?: number, fullSize?: number): {saved: number; percent: number} | null {
  if (typeof size !== 'number' || size <= 0 || typeof fullSize !== 'number' || fullSize <= size) {
    return null;
  }
  const saved = fullSize - size;
  return {saved, percent: Math.round((saved / fullSize) * 100)};
}

function getProgressMetrics(state: UpdateState) {
  const hasSize = typeof state.size === 'number' && state.size > 0;
  const total = hasSize
    ? state.size!
    : typeof state.fullSize === 'number' && state.fullSize > 0
      ? state.fullSize
      : undefined;
  const received = typeof state.received === 'number' && state.received >= 0 ? state.received : 0;
  const percent = total ? Math.min(100, Math.round((received / total) * 100)) : undefined;
  const speedText = typeof state.speed === 'number' && state.speed > 0 ? `${formatBytes(state.speed)}/s` : '测速中…';
  const etaText =
    total && typeof state.speed === 'number' && state.speed > 0 && total >= received
      ? `预计剩余 ${formatDuration((total - received) / state.speed)}`
      : '剩余时间计算中…';
  return {hasSize, total, received, percent, speedText, etaText};
}

export function collectRestartBlockers(c: Workbench): string[] {
  const reasons: string[] = [];
  if (c.busy || (c.job && taskIsActive(c.job.status))) {
    reasons.push('当前有正在运行的票据处理任务，请先等待完成或取消');
  }
  if (c.modelBusy) {
    reasons.push('当前正在下载或校验 OCR 模型，请等待完成');
  }
  if (c.prefPending) {
    reasons.push('工作台设置尚未完成保存，请稍候再试');
  }
  if (typeof document !== 'undefined' && document.querySelector('[data-dirty="true"]')) {
    reasons.push('存在未保存的表单修改，请先保存或放弃修改');
  }
  if (c.review) {
    reasons.push('OCR 核验窗口尚未关闭');
  }
  if (c.large) {
    reasons.push('原件大图预览窗口尚未关闭');
  }
  if (c.dialog) {
    reasons.push('当前有未关闭的工作区弹窗');
  }
  if (typeof document !== 'undefined') {
    if (document.querySelector('dialog[open]:not(.update-panel)')) {
      reasons.push('当前有未关闭的设置弹窗');
    } else if (!c.review && !c.large && !c.dialog && document.querySelector('.modal-backdrop')) {
      reasons.push('当前有未关闭的弹窗');
    }
  }
  return reasons;
}

function sameStringArray(a: string[], b: string[]): boolean {
  return a.length === b.length && a.every((item, index) => item === b[index]);
}

function isInsideUpdateUi(node: Node | null): boolean {
  if (!node) return false;
  const element = node instanceof Element ? node : node.parentElement;
  return Boolean(element?.closest('.update-banner, .update-panel'));
}

function nodeMayAffectBlockers(node: Node): boolean {
  if (!(node instanceof Element)) return false;
  if (node.matches('.update-banner, .update-panel')) return false;
  if (node.matches('.modal-backdrop, dialog:not(.update-panel), [data-dirty]')) return true;
  return Boolean(node.querySelector('.modal-backdrop, dialog:not(.update-panel), [data-dirty]'));
}

function hasRelevantBlockerMutation(records: MutationRecord[]): boolean {
  for (const record of records) {
    if (isInsideUpdateUi(record.target)) continue;
    if (record.type === 'attributes') {
      if (record.attributeName === 'open') {
        if (record.target instanceof Element && record.target.matches('dialog:not(.update-panel)')) {
          return true;
        }
        continue;
      }
      if (record.attributeName === 'data-dirty' || record.attributeName === 'class') {
        return true;
      }
      continue;
    }
    if (record.type === 'childList') {
      for (const node of record.addedNodes) {
        if (nodeMayAffectBlockers(node)) return true;
      }
      for (const node of record.removedNodes) {
        if (nodeMayAffectBlockers(node)) return true;
      }
    }
  }
  return false;
}

function useRestartBlockers(
  c: Workbench,
  active: boolean,
  blockMessage: string,
  setBlockMessage: (message: string) => void,
): string[] {
  const [blockers, setBlockers] = useState<string[]>([]);
  const latestWorkbench = useRef(c);
  latestWorkbench.current = c;
  const latestBlockMessage = useRef(blockMessage);
  latestBlockMessage.current = blockMessage;
  const setBlockMessageRef = useRef(setBlockMessage);
  setBlockMessageRef.current = setBlockMessage;

  const sync = () => {
    if (!active) {
      setBlockers(prev => (prev.length === 0 ? prev : []));
      return;
    }
    const next = collectRestartBlockers(latestWorkbench.current);
    setBlockers(prev => (sameStringArray(prev, next) ? prev : next));
    if (next.length === 0 && latestBlockMessage.current) {
      setBlockMessageRef.current('');
    }
  };

  useEffect(() => {
    sync();
  }, [active, c.busy, c.job?.status, c.modelBusy, c.prefPending, c.review, c.large, c.dialog]);

  useEffect(() => {
    if (!active || typeof document === 'undefined' || typeof MutationObserver === 'undefined') return;
    const root = document.body ?? document.documentElement;
    if (!root) return;
    const observer = new MutationObserver(records => {
      if (!hasRelevantBlockerMutation(records)) return;
      sync();
    });
    observer.observe(root, {
      childList: true,
      subtree: true,
      attributes: true,
      attributeFilter: ['open', 'data-dirty', 'class'],
    });
    return () => observer.disconnect();
  }, [active]);

  return blockers;
}

const POLICY_LABELS: Record<UpdatePolicy, string> = {
  undecided: '尚未决定（未启用自动检查）',
  automatic: '已开启（每次启动后检查一次，不上传票据）',
  never: '已设为永不自动检查',
};

const PHASE_LABELS: Record<UpdateState['phase'], string> = {
  idle: '就绪',
  checking: '正在检查更新…',
  available: '发现新版本',
  downloading: '正在下载更新…',
  paused: '下载已暂停（支持断点续传）',
  ready: '新版本已就绪，可重启安装',
  error: '更新过程出错',
  latest: '当前已是最新版本',
  installing: '正在重启并安装更新…',
};

function resolveBannerKey(state: UpdateState | null, wasShowingForVersion: string | null): string | null {
  if (!state || !state.prompt) return null;
  if (state.prompt === 'consent') return 'consent';
  const version = state.version ?? '';
  if (state.phase === 'available') return `available:${version}`;
  if (state.phase === 'ready') return `ready:${version}`;
  if (state.phase === 'downloading' && wasShowingForVersion === version) {
    return `downloading:${version}`;
  }
  return null;
}

export function useUpdates(enabled: boolean) {
  const bridge = enabled && platform.capabilities.updates ? platform.updates : null;
  const [state, setState] = useState<UpdateState | null>(null);
  const [panelOpen, setPanelOpen] = useState(false);
  const [suppressed, setSuppressed] = useState<Set<string>>(() => new Set());
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [actionError, setActionError] = useState('');
  const [confirmNever, setConfirmNever] = useState(false);
  const [blockMessage, setBlockMessage] = useState('');
  const readySent = useRef(false);
  const showingVersion = useRef<string | null>(null);
  const mounted = useRef(true);
  const actionSeq = useRef(0);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  useEffect(() => {
    if (!bridge) return;
    let active = true;
    const off = bridge.onChange(next => {
      if (active) setState(next);
    });
    const initial = readySent.current ? bridge.getState() : bridge.ready();
    readySent.current = true;
    void initial
      .then(next => {
        if (active) setState(next);
      })
      .catch(error => {
        if (active) setActionError(error instanceof Error ? error.message : String(error));
      });
    return () => {
      active = false;
      off();
    };
  }, [bridge]);

  const bannerKey = resolveBannerKey(state, showingVersion.current);
  const bannerVisible = Boolean(bannerKey && !suppressed.has(bannerKey) && !panelOpen);

  useEffect(() => {
    showingVersion.current =
      bannerVisible && state?.prompt === 'update' ? (state.version ?? '') : null;
  }, [bannerVisible, state?.prompt, state?.version]);

  function suppressCurrentPrompt(target: UpdateState | null) {
    if (!target) return;
    setSuppressed(prev => {
      const next = new Set(prev);
      if (target.prompt === 'consent') {
        next.add('consent');
      } else {
        const version = target.version ?? '';
        if (target.phase === 'ready') {
          next.add(`ready:${version}`);
        } else {
          next.add(`available:${version}`);
          next.add(`downloading:${version}`);
        }
      }
      return next;
    });
  }

  async function runAction(name: string, work: () => Promise<UpdateState>) {
    if (!bridge) return null;
    const seq = ++actionSeq.current;
    setBusyAction(name);
    setActionError('');
    setBlockMessage('');
    try {
      const next = await work();
      if (mounted.current && actionSeq.current === seq) {
        setState(next);
        if (name === 'setPolicy') setConfirmNever(false);
      }
      return next;
    } catch (error) {
      if (mounted.current && actionSeq.current === seq) {
        setActionError(error instanceof Error ? error.message : String(error));
      }
      return null;
    } finally {
      if (mounted.current && actionSeq.current === seq) {
        setBusyAction(null);
      }
    }
  }

  function dismissPrompt(notifyMain: boolean) {
    suppressCurrentPrompt(state);
    setConfirmNever(false);
    if (notifyMain && bridge) {
      void runAction('dismiss', () => bridge.dismiss());
    }
  }

  function tryInstall(c: Workbench) {
    if (!bridge || busyAction || state?.phase === 'installing') return;
    const blockers = collectRestartBlockers(c);
    if (blockers.length > 0) {
      setBlockMessage(`无法立即重启更新：${blockers.join('；')}`);
      return;
    }
    void runAction('install', () => bridge.install());
  }

  return {
    supported: Boolean(bridge),
    bridge,
    state,
    panelOpen,
    setPanelOpen,
    bannerVisible,
    busyAction,
    actionError, setActionError,
    confirmNever,
    setConfirmNever,
    blockMessage,
    setBlockMessage,
    runAction,
    dismissPrompt,
    tryInstall,
  };
}

export type UpdatesController = ReturnType<typeof useUpdates>;

function entryBadge(state: UpdateState | null): string {
  if (!state) return '';
  if (state.phase === 'ready') return ' · 可重启更新';
  if (state.phase === 'available') return ' · 有新版本';
  if (state.phase === 'downloading') {
    const {percent} = getProgressMetrics(state);
    return percent != null ? ` · ${percent}%` : ' · 下载中';
  }
  if (state.phase === 'paused') return ' · 已暂停';
  if (state.phase === 'checking') return ' · 检查中';
  if (state.phase === 'installing') return ' · 更新中';
  if (state.phase === 'error') return ' · 更新异常';
  return '';
}

function NeverConfirmation({
  disabled,
  onConfirm,
  onCancel,
}: {
  disabled: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  return (
    <div className="update-confirm" role="group" aria-label="确认永不自动检查">
      <span>确定设为“永不自动检查更新”吗？之后仍可在顶部版本入口重新开启。</span>
      <button type="button" className="primary" disabled={disabled} onClick={onConfirm}>
        确认永不检查
      </button>
      <button type="button" disabled={disabled} onClick={onCancel}>
        取消
      </button>
    </div>
  );
}

export function UpdateEntry({updates}: {updates: UpdatesController}) {
  if (!updates.supported) return null;
  const versionText = updates.state ? formatVersion(updates.state.current) : '版本';
  const badge = entryBadge(updates.state);
  return (
    <button
      type="button"
      className="update-entry"
      aria-expanded={updates.panelOpen}
      aria-label={`版本与更新（当前 ${versionText}${badge}）`}
      onClick={() => {
        updates.setActionError('');
        updates.setBlockMessage('');
        updates.setConfirmNever(false);
        updates.setPanelOpen(open => !open);
      }}>
      {versionText}
      {badge && <span className="update-badge">{badge}</span>}
    </button>
  );
}

export function UpdateBanner({c, updates}: {c: Workbench; updates: UpdatesController}) {
  const {state, bridge, bannerVisible, busyAction} = updates;
  const activeReady = Boolean(updates.supported && bridge && state && bannerVisible && state.phase === 'ready');
  const blockers = useRestartBlockers(c, activeReady, updates.blockMessage, updates.setBlockMessage);

  if (!updates.supported || !bridge || !state || !bannerVisible) return null;

  const busy = Boolean(busyAction);
  const cancelDisabled = Boolean(busyAction && busyAction !== 'download') || state.phase === 'installing';
  const {hasSize, total, received, percent, speedText, etaText} = getProgressMetrics(state);
  const savings = getSavings(state.size, state.fullSize);

  return (
    <section className="update-banner" role="region" aria-label="更新提醒">
      {state.prompt === 'consent' && (
        <>
          <span>
            是否允许启动后自动检查更新？每次启动后检查一次，仅获取版本信息，不会上传任何票据或业务数据。
          </span>
          <button
            type="button"
            className="primary"
            disabled={busy}
            onClick={() => {
              updates.setConfirmNever(false);
              void updates.runAction('setPolicy', () => bridge.setPolicy('automatic'));
            }}>
            允许自动检查
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => updates.setConfirmNever(true)}>
            永不自动检查
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => updates.dismissPrompt(true)}>
            关闭
          </button>
          {updates.confirmNever && (
            <NeverConfirmation
              disabled={busy}
              onConfirm={() => void updates.runAction('setPolicy', () => bridge.setPolicy('never'))}
              onCancel={() => updates.setConfirmNever(false)}
            />
          )}
        </>
      )}

      {state.prompt === 'update' && state.phase === 'available' && (
        <>
          <span>
            发现新版本 <strong>{formatVersion(state.version)}</strong>
            {hasSize
              ? `（${formatBytes(state.size)}${savings ? `，较完整包节省 ${formatBytes(savings.saved)} / ${savings.percent}%` : ''}）`
              : '（未提供增量包体积，可下载完整包）'}
          </span>
          {hasSize ? (
            <button
              type="button"
              className="primary"
              disabled={busy}
              onClick={() => void updates.runAction('download', () => bridge.download())}>
              下载更新
            </button>
          ) : (
            <button
              type="button"
              className="primary"
              disabled={busy}
              onClick={() => void updates.runAction('openRelease', () => bridge.openRelease())}>
              下载完整包
            </button>
          )}
          {state.version && state.skippedVersion !== state.version && (
            <button
              type="button"
              disabled={busy}
              onClick={() => void updates.runAction('skipVersion', () => bridge.skipVersion(state.version))}>
              跳过此版本
            </button>
          )}
          <button type="button" disabled={busy} onClick={() => updates.dismissPrompt(true)}>
            稍后提醒
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => void updates.runAction('openRelease', () => bridge.openRelease())}>
            查看更新记录
          </button>
          <button type="button" onClick={() => updates.setPanelOpen(true)}>
            详情
          </button>
        </>
      )}

      {state.prompt === 'update' && state.phase === 'downloading' && (
        <>
          <span>正在下载 {formatVersion(state.version)}</span>
          <progress max={total || undefined} value={total ? received : undefined} />
          <span className="numeric">
            {total ? `${formatBytes(received)} / ${formatBytes(total)} (${percent}%)` : formatBytes(received)}
          </span>
          <span className="numeric">{speedText}</span>
          <span>{etaText}</span>
          <button
            type="button"
            disabled={cancelDisabled}
            onClick={() => void updates.runAction('cancel', () => bridge.cancel())}>
            取消下载
          </button>
          <button type="button" onClick={() => updates.setPanelOpen(true)}>
            详情
          </button>
          <button type="button" onClick={() => updates.dismissPrompt(false)}>
            关闭
          </button>
        </>
      )}

      {state.prompt === 'update' && state.phase === 'ready' && (
        <>
          <span>
            新版本 <strong>{formatVersion(state.version)}</strong> 已下载就绪，重启后完成更新
          </span>
          <button
            type="button"
            className="primary"
            disabled={busy}
            onClick={() => updates.tryInstall(c)}>
            重启并更新
          </button>
          <button type="button" disabled={busy} onClick={() => updates.dismissPrompt(true)}>
            稍后安装
          </button>
          <button type="button" onClick={() => updates.setPanelOpen(true)}>
            详情
          </button>
          {(updates.blockMessage || blockers.length > 0) && (
            <p className="warning" role="alert">
              {updates.blockMessage || `暂无法重启更新：${blockers.join('；')}`}
            </p>
          )}
        </>
      )}

      {updates.actionError && (
        <p className="error" role="alert">
          {updates.actionError}
        </p>
      )}
    </section>
  );
}

export function UpdatePanel({c, updates}: {c: Workbench; updates: UpdatesController}) {
  const {state, bridge, panelOpen, busyAction} = updates;
  const activeReady = Boolean(updates.supported && bridge && panelOpen && state?.phase === 'ready');
  const blockers = useRestartBlockers(c, activeReady, updates.blockMessage, updates.setBlockMessage);

  useEffect(() => {
    if (!panelOpen) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.defaultPrevented) return;
      if (document.querySelector('dialog[open]:not(.update-panel), .modal-backdrop')) return;
      updates.setConfirmNever(false);
      updates.setPanelOpen(false);
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [panelOpen, updates.setConfirmNever, updates.setPanelOpen]);

  if (!updates.supported || !bridge || !panelOpen) return null;

  const current = state ?? {
    current: '—',
    policy: 'undecided' as const,
    skippedVersion: null,
    lastCheckedAt: null,
    phase: 'idle' as const,
    prompt: null,
    installed: true,
  };
  const busy = Boolean(busyAction) || current.phase === 'installing';
  const cancelDisabled = Boolean(busyAction && busyAction !== 'download') || current.phase === 'installing';
  const {hasSize, total, received, percent, speedText, etaText} = getProgressMetrics(current);
  const savings = getSavings(current.size, current.fullSize);
  const checkDisabled =
    busy || current.phase === 'checking' || current.phase === 'downloading' || current.phase === 'installing';
  const showPackageInfo =
    Boolean(current.version) &&
    ['available', 'downloading', 'paused', 'ready', 'error'].includes(current.phase);

  return (
    <aside className="update-panel" role="region" aria-label="版本与更新设置">
      <div className="row">
        <h2>版本与更新</h2>
        <span className="numeric">{formatVersion(current.current)}</span>
        <span className="spacer" />
        <button type="button" onClick={() => {
          updates.setConfirmNever(false);
          updates.setPanelOpen(false);
        }}>
          关闭
        </button>
      </div>

      {!current.installed && (
        <p className="notice">
          当前为未安装或便携运行形态，应用内自动安装不可用时可通过下方入口下载完整安装包。
        </p>
      )}

      <section className="update-section" aria-label="自动检查设置">
        <label className="row">
          <input
            type="checkbox"
            checked={current.policy === 'automatic'}
            disabled={busy}
            onChange={event => {
              if (event.target.checked) {
                updates.setConfirmNever(false);
                void updates.runAction('setPolicy', () => bridge.setPolicy('automatic'));
              } else {
                updates.setConfirmNever(true);
              }
            }}
          />
          <span>启动后自动检查更新（每次启动检查一次，不上传票据）</span>
        </label>
        <small>策略状态：{POLICY_LABELS[current.policy]}</small>
        {current.policy === 'undecided' && (
          <div className="row">
            <button
              type="button"
              className="primary"
              disabled={busy}
              onClick={() => {
                updates.setConfirmNever(false);
                void updates.runAction('setPolicy', () => bridge.setPolicy('automatic'));
              }}>
              允许自动检查
            </button>
            <button type="button" disabled={busy} onClick={() => updates.setConfirmNever(true)}>
              永不自动检查
            </button>
          </div>
        )}
        {current.policy === 'never' && (
          <div className="row">
            <button
              type="button"
              disabled={busy}
              onClick={() => {
                updates.setConfirmNever(false);
                void updates.runAction('setPolicy', () => bridge.setPolicy('automatic'));
              }}>
              开启自动检查
            </button>
          </div>
        )}
        {updates.confirmNever && current.policy !== 'never' && (
          <NeverConfirmation
            disabled={busy}
            onConfirm={() => void updates.runAction('setPolicy', () => bridge.setPolicy('never'))}
            onCancel={() => updates.setConfirmNever(false)}
          />
        )}
      </section>

      <section className="update-section" aria-label="检查与版本状态">
        <div className="update-meta">
          <span>当前状态：{PHASE_LABELS[current.phase]}</span>
          <span>上次检查：{formatCheckedTime(current.lastCheckedAt)}</span>
        </div>
        <div className="row">
          <button
            type="button"
            disabled={checkDisabled}
            onClick={() => void updates.runAction('check', () => bridge.check())}>
            立即检查更新
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => void updates.runAction('openRelease', () => bridge.openRelease())}>
            查看更新记录
          </button>
        </div>
        {current.skippedVersion && (
          <div className="row">
            <span>已跳过版本：{formatVersion(current.skippedVersion)}</span>
            <button
              type="button"
              disabled={busy}
              onClick={() => void updates.runAction('clearSkippedVersion', () => bridge.clearSkippedVersion())}>
              取消跳过
            </button>
          </div>
        )}
      </section>

      {current.phase === 'latest' && (
        <p className="success" role="status">
          当前已是最新版本（{formatVersion(current.current)}）。
        </p>
      )}

      {current.phase === 'error' && (
        <p className="error" role="alert">
          {current.error || '检查或下载更新失败'}
        </p>
      )}

      {showPackageInfo && (
        <section className="update-section" aria-label="新版本详情">
          <div className="update-meta">
            <span>目标版本：{formatVersion(current.version)}</span>
            {hasSize ? (
              <span>更新包体积：{formatBytes(current.size)}</span>
            ) : (
              <span>增量包体积：未提供</span>
            )}
            {typeof current.fullSize === 'number' && current.fullSize > 0 && (
              <span>完整包体积：{formatBytes(current.fullSize)}</span>
            )}
            {savings && (
              <span>
                节省体积：{formatBytes(savings.saved)}（约 {savings.percent}%）
              </span>
            )}
          </div>

          {!hasSize && (
            <div className="row">
              <small>未获取到增量更新体积信息，建议直接下载完整安装包。</small>
              <button
                type="button"
                className="primary"
                disabled={busy}
                onClick={() => void updates.runAction('openRelease', () => bridge.openRelease())}>
                下载完整安装包
              </button>
            </div>
          )}

          {(current.phase === 'downloading' ||
            current.phase === 'paused' ||
            (current.phase === 'error' && received > 0)) && (
            <div className="update-progress">
              <progress max={total || undefined} value={total ? received : undefined} />
              <div className="row numeric">
                <span>
                  {total
                    ? `${formatBytes(received)} / ${formatBytes(total)} (${percent}%)`
                    : `已下载 ${formatBytes(received)}`}
                </span>
                {current.phase === 'downloading' && (
                  <>
                    <span>{speedText}</span>
                    <span>{etaText}</span>
                  </>
                )}
                {current.phase === 'paused' && <span>已保留进度，可随时继续下载</span>}
                {current.phase === 'error' && received > 0 && <span>已保留已下载部分，可重试续传</span>}
              </div>
            </div>
          )}

          {current.notes && (
            <div className="update-notes">
              <strong>更新说明</strong>
              <pre>{current.notes}</pre>
            </div>
          )}

          <div className="row">
            {current.phase === 'available' && (
              <>
                {hasSize ? (
                  <button
                    type="button"
                    className="primary"
                    disabled={busy}
                    onClick={() => void updates.runAction('download', () => bridge.download())}>
                    下载更新
                  </button>
                ) : (
                  (current.installed || (typeof current.fullSize === 'number' && current.fullSize > 0)) && (
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => void updates.runAction('download', () => bridge.download())}>
                      尝试应用内下载
                    </button>
                  )
                )}
                {current.version && current.skippedVersion !== current.version && (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void updates.runAction('skipVersion', () => bridge.skipVersion(current.version))}>
                    跳过此版本
                  </button>
                )}
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => updates.dismissPrompt(true)}>
                  稍后提醒
                </button>
              </>
            )}

            {current.phase === 'downloading' && (
              <button
                type="button"
                disabled={cancelDisabled}
                onClick={() => void updates.runAction('cancel', () => bridge.cancel())}>
                取消下载
              </button>
            )}

            {current.phase === 'paused' && (
              <>
                <button
                  type="button"
                  className="primary"
                  disabled={busy}
                  onClick={() => void updates.runAction('download', () => bridge.download())}>
                  继续下载
                </button>
                {current.version && current.skippedVersion !== current.version && (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void updates.runAction('skipVersion', () => bridge.skipVersion(current.version))}>
                    跳过此版本
                  </button>
                )}
              </>
            )}

            {current.phase === 'ready' && (
              <>
                <button
                  type="button"
                  className="primary"
                  disabled={busy}
                  onClick={() => updates.tryInstall(c)}>
                  重启并更新
                </button>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => updates.dismissPrompt(true)}>
                  稍后安装
                </button>
              </>
            )}

            {current.phase === 'error' && (
              <>
                <button
                  type="button"
                  className="primary"
                  disabled={busy}
                  onClick={() => void updates.runAction('download', () => bridge.download())}>
                  {received > 0 ? '继续下载' : '重试下载'}
                </button>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void updates.runAction('check', () => bridge.check())}>
                  重新检查
                </button>
              </>
            )}
          </div>

          {current.phase === 'ready' && (updates.blockMessage || blockers.length > 0) && (
            <p className="warning" role="alert">
              {updates.blockMessage || `暂无法重启更新：${blockers.join('；')}`}
            </p>
          )}
        </section>
      )}

      {updates.actionError && (
        <p className="error" role="alert">
          {updates.actionError}
        </p>
      )}
    </aside>
  );
}
