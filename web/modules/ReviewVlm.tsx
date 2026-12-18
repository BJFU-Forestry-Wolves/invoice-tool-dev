import {useEffect, useRef, useState} from 'react';
import {platform} from '../platform';
import {vlmMessage, type SuggestedOrder, type Suggestion, type VlmField} from '../vlm';
import type {Draft} from './FieldEditor';

const labels: Record<VlmField, string> = {
  number: '订单号', amount: '实付款', purchase: '下单时间', payment: '付款时间',
};
const fields = Object.keys(labels) as VlmField[];

export function useReviewVlm(native: boolean) {
  const bridge = native && platform.capabilities.vlm && platform.vlm ? platform.vlm : undefined;
  const [enabled, setEnabled] = useState(false);
  const [orders, setOrders] = useState<SuggestedOrder[]>([]);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const active = useRef<string | null>(null);

  function cancel() {
    if (active.current) void bridge?.cancel(active.current).catch(() => {});
    active.current = null;
  }
  function reset() {
    cancel();
    setOrders([]);
    setBusy(false);
    setMessage('');
  }

  useEffect(() => {
    if (!bridge) return;
    let live = true, received = false;
    const off = bridge.onChange(status => {
      received = true;
      setEnabled(status.enabled);
      reset();
    });
    bridge.status().then(status => {
      if (live && !received && !('error' in status)) setEnabled(status.enabled);
    }).catch(() => {});
    return () => { live = false; off(); cancel(); };
  }, [bridge]);

  async function run(page: number, revision: number) {
    if (!bridge || !enabled || active.current) return;
    const id = crypto.randomUUID();
    active.current = id;
    setOrders([]);
    setBusy(true);
    setMessage('');
    try {
      const result = await bridge.review({id, page, revision});
      if (id !== active.current) return;
      if ('error' in result) setMessage(vlmMessage(result.error));
      else if (result.orders.length) setOrders(result.orders);
      else setMessage('本页没有得到可用本地证据支持的建议。');
    } catch {
      if (id === active.current) setMessage(vlmMessage('network'));
    } finally {
      if (id === active.current) {
        active.current = null;
        setBusy(false);
      }
    }
  }

  return {enabled, orders, busy, message, reset, run};
}

export function draftWithSuggestion(draft: Draft, field: VlmField, value: string): Draft {
  if (field === 'number') {
    const numbers = draft.order_numbers.split('\n').map(number => number.trim()).filter(Boolean);
    return {...draft, order_numbers: [...new Set([...numbers, value])].join('\n')};
  }
  if (field === 'amount') return {...draft, order_paid_amount: value};
  return {...draft, transaction_reference_time: value, transaction_time_type: field, restore_reference: ''};
}

function allowScalar(number: string | undefined, knownNumbers: Set<string>, groupCount: number) {
  return groupCount === 1 && knownNumbers.size <= 1 &&
    (knownNumbers.size === 0 || Boolean(number && knownNumbers.has(number)));
}

export function ReviewVlm({vlm, page, revision, draft, setDraft, detected, overrides, disabled}: {
  vlm: ReturnType<typeof useReviewVlm>; page: number; revision: number; draft: Draft;
  setDraft: (draft: Draft) => void; detected: Record<string, unknown>; overrides: Record<string, unknown>;
  disabled: boolean;
}) {
  if (!vlm.enabled) return null;
  const knownNumbers = new Set([
    ...(Array.isArray(detected.order_numbers) ? detected.order_numbers.filter(n => typeof n === 'string') : []),
    ...draft.order_numbers.split('\n').map(number => number.trim()).filter(Boolean),
  ]);
  function current(field: VlmField) {
    if (field === 'number') return draft.order_numbers.replaceAll('\n', '、');
    if (field === 'amount') return draft.order_paid_amount;
    if (draft.transaction_time_type === field) return draft.transaction_reference_time;
    return String(detected[field === 'purchase' ? 'purchase_time' : 'payment_time'] ?? '');
  }

  function adopt(field: VlmField, suggestion: Suggestion) {
    const next = draftWithSuggestion(draft, field, suggestion.value);
    const key = field === 'number' ? 'order_numbers' : field === 'amount' ? 'order_paid_amount' : 'transaction_reference_time';
    const time = field === 'purchase' || field === 'payment';
    const manual = Object.hasOwn(overrides, key) || time && Object.hasOwn(overrides, 'payment_time');
    if ((manual || draft[key]) && !window.confirm(
      (manual ? '这会修改已有人工值的草稿。' : '这会修改当前草稿值。') + '采纳' + labels[field] + '？'
    )) return;
    setDraft(next);
  }

  return <section className="review-vlm" aria-label="VLM 辅助核验">
    <h3>VLM 辅助核验</h3>
    <div className="row">
      <button type="button" disabled={disabled || vlm.busy} onClick={() => void vlm.run(page, revision)}>核验当前第 {page + 1} 页</button>
      {vlm.busy && <button type="button" onClick={vlm.reset}>取消视觉请求</button>}
    </div>
    {(vlm.message || vlm.busy) && <p role="status">{vlm.busy ? '正在等待视觉核验结果…' : vlm.message}</p>}
    {vlm.orders.map((order, index) => {
      const scalar = allowScalar(order.number?.value, knownNumbers, vlm.orders.length);
      return <div className="review-vlm-order" key={order.number?.value ?? index}>
        <h4>{order.number?.value ?? '订单号缺失'}</h4>
        {!scalar && <p>此附件涉及多个或无法匹配的订单。金额和时间建议仅供逐单核对。</p>}
        <dl>{fields.map(field => {
          const suggestion = order[field];
          const next = suggestion && draftWithSuggestion(draft, field, suggestion.value);
          const unchanged = next && Object.keys(next).every(key => next[key] === draft[key]);
          const canAdopt = suggestion && (field === 'number' || scalar);
          return <div key={field}>
            <dt>{labels[field]}</dt>
            <dd>当前值 {current(field) || '空'}，建议 {suggestion?.value || '缺失'}</dd>
            {suggestion && <dd>第 {suggestion.page + 1} 页 · {suggestion.evidence}</dd>}
            {canAdopt && <dd><button type="button" disabled={disabled || Boolean(unchanged)}
              onClick={() => adopt(field, suggestion)}>采纳{labels[field]}</button></dd>}
          </div>;
        })}</dl>
      </div>;
    })}
  </section>;
}
