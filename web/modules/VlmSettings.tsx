import {useRef, useState} from 'react';
import {platform} from '../platform';
import {vlmMessage, type SettingsView} from '../vlm';

export function VlmSettings() {
  const bridge = platform.capabilities.vlm ? platform.vlm : null;
  const dialog = useRef<HTMLDialogElement>(null);
  const [settings, setSettings] = useState<SettingsView>();
  const [key, setKey] = useState('');
  const [remove, setRemove] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState('');
  const [message, setMessage] = useState('');

  if (!bridge) return null;
  function accept(value: SettingsView) {
    setSettings(value);
    setKey('');
    setRemove(false);
    setDirty(false);
  }

  async function open() {
    setSettings(undefined);
    setKey('');
    setRemove(false);
    setDirty(false);
    setMessage('');
    dialog.current?.showModal();
    try {
      const result = await bridge!.settings();
      if ('error' in result) setMessage(vlmMessage(result.error));
      else accept(result);
    } catch { setMessage(vlmMessage('network')); }
  }

  async function action(operation: 'save' | 'test' | 'clear') {
    if (!settings || busy) return;
    setBusy(operation);
    setMessage('');
    try {
      if (operation === 'test') {
        const result = await bridge!.test();
        setMessage('error' in result ? vlmMessage(result.error) : '合成图连接测试通过。');
        return;
      }
      const {enabled, address, model, timeout} = settings;
      const result = operation === 'clear' ? await bridge!.clear() :
        await bridge!.save({enabled, address, model, timeout, key: remove ? null : key || undefined});
      if ('error' in result) setMessage(vlmMessage(result.error));
      else {
        accept(result);
        setMessage(operation === 'clear' ? '已清除视觉服务配置。' : '已保存视觉服务配置。');
      }
    } catch { setMessage(vlmMessage('network')); }
    finally { setBusy(''); }
  }

  return <>
    <button type="button" onClick={() => void open()}>VLM 设置</button>
    <dialog ref={dialog} className="appearance-editor vlm-settings" aria-label="VLM 设置"
      data-dirty={dirty || Boolean(key || remove) ? 'true' : undefined}
      onCancel={e => { if (busy) e.preventDefault(); }} onClose={() => { setKey(''); setRemove(false); setDirty(false); }}>
      <h2>VLM 设置</h2>
      {settings && <form onSubmit={e => { e.preventDefault(); void action('save'); }}>
        <fieldset disabled={Boolean(busy)}>
          <label><input type="checkbox" checked={settings.enabled}
            onChange={e => { setSettings({...settings, enabled: e.target.checked}); setDirty(true); }}/>启用订单辅助核验</label>
          <label>Chat Completions 地址<input value={settings.address} maxLength={512} spellCheck={false}
            placeholder="http://127.0.0.1:8000/v1/chat/completions"
            onChange={e => {setSettings({...settings, address: e.target.value}); setKey(''); setRemove(false); setDirty(true);}}/></label>
          <small>支持回环 HTTP 和 HTTPS。测试使用已保存的配置和一张合成图。</small>
          <label>模型<input value={settings.model} maxLength={128} onChange={e => { setSettings({...settings, model: e.target.value}); setDirty(true); }}/></label>
          <label>密钥（可选）<input type="password" autoComplete="off" value={key} maxLength={2048} disabled={remove}
            onChange={e => setKey(e.target.value)} placeholder={settings.hasKey ? '已保存密钥' : '无密钥'}/></label>
          {settings.sessionKey && <small>系统加密不可用，已保存的密钥仅在本次应用运行期间有效。</small>}
          {settings.hasKey && <label><input type="checkbox" checked={remove} onChange={e => {setRemove(e.target.checked); setKey('');}}/>移除已保存的密钥</label>}
          <label>超时（秒）<input type="number" min="2" max="120" required value={settings.timeout || ''}
            onChange={e => { setSettings({...settings, timeout: Number(e.target.value)}); setDirty(true); }}/></label>
          <div className="row">
            <button type="submit" className="primary">保存设置</button>
            <button type="button" onClick={() => void action('test')}>合成图测试连接</button>
            <button type="button" onClick={() => {
              if (window.confirm('清除视觉服务地址、模型和密钥并关闭辅助核验？')) void action('clear');
            }}>清除配置</button>
          </div>
        </fieldset>
      </form>}
      {busy === 'test' && <button type="button" onClick={() => void bridge.cancel('test')}>取消测试</button>}
      {message && <p role="status">{message}</p>}
      <button type="button" disabled={Boolean(busy)} onClick={() => dialog.current?.close()}>关闭</button>
    </dialog>
  </>;
}
