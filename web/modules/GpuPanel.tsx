import { useEffect, useState } from "react";
import { request } from "../api";

type Dev = { id: string; name: string; directx12: boolean };
type Info = {
  devices: Dev[]; selected: string | null; seconds: Record<string, number>;
  diagnostics: Record<string, string>; actual: string | null; provider: string | null;
};

export function GpuPanel() {
  const [data, setData] = useState<Info | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const run = async (path: string, post = false) => {
    setBusy(true);
    setErr("");
    try {
      const res = await (post ? request(path, { method: "POST" }) : request(path));
      setData((prev) => (prev ? { ...prev, ...res } : res));
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };
  useEffect(() => { void run("/api/v1/ocr/devices"); }, []);
  const list = data?.devices ?? [];
  const devs = data ? (list.some((d) => d.id === "cpu") ? list : [{ id: "cpu", name: "CPU", directx12: false }, ...list]) : [];
  const diags = Object.entries(data?.diagnostics ?? {});
  return (
    <fieldset className="model-panel" aria-busy={busy}>
      <legend>ONNX Runtime · 识别与加速</legend>
      <div className="row">
        <button type="button" disabled={busy} onClick={() => void run("/api/v1/ocr/devices")}>重新检测</button>
        <button type="button" disabled={busy} onClick={() => void run("/api/v1/ocr/benchmark", true)}>性能测试</button>
        <span role="status">{busy ? "执行中..." : `最近推理 ${data?.actual ?? "尚未运行"}${data?.provider ? ` (${data.provider})` : ""}`}</span>
      </div>
      {err && <p role="alert">{err}</p>}
      <p>自动选择建议 · {list.find(d=>d.id===data?.selected)?.name ?? "首次识别时测试"}</p>
      <small>自检使用内置合成样本。算子统计仅反映自检时的执行情况。</small>
      <ul aria-label="设备可用性与性能">
        {devs.map((d) => {
          const sec = data?.seconds?.[d.id];
          const avail = d.id === "cpu" ? "可用" : d.directx12 ? "DirectX 12 可用" : "DirectX 12 不可用";
          return <li key={d.id}>{d.name} ({d.id})：{avail}，耗时 {typeof sec === "number" ? `${sec.toFixed(2)}s` : "未测试"}</li>;
        })}
      </ul>
      <details>
        <summary>查看诊断</summary>
        {diags.length ? <ul>{diags.map(([k, v]) => <li key={k}>{k}: {v}</li>)}</ul> : <p>暂无诊断信息</p>}
      </details>
    </fieldset>
  );
}
