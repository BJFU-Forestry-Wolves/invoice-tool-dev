export type Settings = {enabled: boolean; address: string; model: string; timeout: number};
export type SettingsView = Settings & {hasKey: boolean; sessionKey: boolean};
export type VlmStatus = {enabled: boolean; generation: number};
export type VlmField = 'number' | 'amount' | 'purchase' | 'payment';
export type Suggestion = {value: string; evidence: string; page: number; bbox: number[] | null};
export type SuggestedOrder = Record<VlmField, Suggestion | null>;
export type VlmError = {error: string};
type Result<T> = Promise<T | VlmError>;
export type VlmBridge = {
  settings: () => Result<SettingsView>;
  save: (value: Settings & {key?: string | null}) => Result<SettingsView>;
  clear: () => Result<SettingsView>;
  test: () => Result<{ok: true}>;
  status: () => Result<VlmStatus>;
  review: (scope: {id: string; page: number; revision: number}) => Result<{orders: SuggestedOrder[]}>;
  cancel: (id: string) => Promise<unknown>;
  onChange: (callback: (status: VlmStatus) => void) => () => void;
};

const messages: Record<string, string> = {
  auth: '视觉服务拒绝了身份验证。请检查密钥。',
  busy: '已有一个 VLM 请求正在处理。',
  canceled: '已取消视觉请求。',
  disabled: 'VLM 辅助核验已关闭。',
  evidence: '建议无法与本页订单证据一一对应。',
  network: '无法连接视觉服务。',
  page: '当前页无法用于辅助核验。',
  rate: '视觉服务暂时限流，请稍后重试。',
  redirect: '服务返回重定向。请直接填写最终 Chat Completions 地址。',
  response: '视觉服务返回了无法读取的结果。',
  save: '无法保存视觉服务设置。',
  service: '视觉服务返回错误。',
  settings: '请检查接口地址、模型、密钥和超时设置。',
  size: '图像或视觉响应超过大小限制。',
  source: '此窗口或附件无法发起视觉请求。',
  stale: '工作区已更新，请重新加载附件。',
  timeout: '视觉请求超时，可以继续人工核验。',
};

export const vlmMessage = (code: string) => messages[code] ?? messages.network;
