# 核心 API v1 与移植指南

从仓库根目录执行。Python 3.11 或 3.12。使用合成数据验证后再接入业务库。此版的公共入口按职责划分，底层实现仍在同一仓库，分发时须一起收集依赖模块和规则资源。

## 先验证最小宿主

已有工作台环境可直接运行以下命令。新环境执行 `python -m pip install -r requirements-ci.txt` 后可以运行合成测试，无需桌面壳、模型和数据库。

```sh
python -m invoice_cli capabilities
python validation/portable-smoke.py
python -m pytest -q tests/test_portable_contracts.py tests/test_portable_cli.py tests/test_invoice_core_api.py tests/test_core_hosts.py
```

使用实际识别环境时，在同一个项目根目录分别调用安装了相应依赖的 Python。RapidOCR 使用票笺构建环境。ONNX 使用工作台推理环境及含 conversion.json 的已转换模型目录。legacy 使用已验证的本地 Paddle 模型。以下目录名为示例。

```sh
python -m invoice_cli run --input samples --engine rapid --output out-rapid --task-id demo-a
python -m invoice_cli capabilities --models converted
python -m invoice_cli run --input samples --engine onnx --device cpu --models converted --output out-onnx
python -m invoice_cli run --input samples --engine legacy --models paddle-models --output out-legacy
python -m invoice_cli run --input samples --engine rapid --edits edits.json --output out-reviewed
```

- 输入是单层目录。支持 PDF、PNG、JPEG、BMP、TIFF、WebP。输出目录必须是输入目录外的新位置。演示命令只做逐文件发票复核，不负责将订单与付款凭证自动归为报销组。
- `edits.json` 是 UTF-8 文件，例如 `{"sample.png":{"purpose":"办公耗材","number":""}}`。省略字段沿用识别值，空字符串代表人工清空。跨 CLI 进程再次识别时需再次提供修改文件。输出的 `result.json` 包含 fields、overrides、issues、revision、引擎与来源摘要，`report.xlsx` 供复核。含疑点的记录仍会写入，不能直接视作已审批的报销记录。
- 相同任务 ID、输入摘要、参数和输出位置可直接重用已有结果，核对工作簿摘要。参数冲突返回 CONFLICT。更换模型或代码版本时使用新的输出目录和 ID。输入变化、失败或取消时不发布半成品。退出码 0 成功，2 为参数、来源或业务错误，130 为中断，1 为未预期错误。
- fixture 仅用于测试。在 PNG 旁放置同名 JSON，例如 `{"pages":[["电子发票（普通发票）","发票号码：12345678"]]}`。不自动切换到模拟引擎。实际运行使用 `--force-ocr` 可忽略原生 PDF 文字层。

## 依赖方向

```text
Web / Electron / future desktop -> web/platform -> authenticated HTTP -> platform_app
WebView2 -> C# host -> private JSON stdio -> studio.worker
CLI / scripts -> invoice_core.batch
                 |        |        |
                 v        v        v
     shared contracts / review / extraction / matching / reports
                 |
        engine and storage implementations
```

核心模块禁止导入宿主、GUI 和 Web 框架。纯契约模块不需要第三方包。现有 Workspace、Document 和 OCRPage 类型沿用原实现，详见[模块索引](README.md)。模型、目录权限、会话和密钥由宿主负责。不可将整个输入目录、原始 OCR 或认证信息写入诊断日志。

| 入口 | 调用和返回 |
| --- | --- |
| `devices.capabilities(models)` | 探测模块和模型目录，返回 EngineCapabilities 列表。实际加载时仍需校验权重。 |
| `devices.create_engine(name, models, device)` | 返回支持 capabilities、recognize、close 的引擎。不存在时抛出 ENGINE_UNAVAILABLE。 |
| `engine.recognize(request, context)` | 输入 RecognitionRequest(path, digest, force_ocr)，返回字段、候选、问题、页数、来源、设备和 OCRPage 序列。 |
| `review.apply_patch(record, patch)` | ReviewPatch(expected_revision, changes) 生成新记录，保留 detected 与证据。过期版本返回 CONFLICT。 |
| `matching` | suggestions 返回候选。人工确认与拆分使用 create_group 和 unlink_groups。auto_link 会修改工作区，仅在用户授权操作时调用。 |
| `batch.run_batch(source, destination, engine, context, store=...)` | 返回与 result.json 一致的字典。默认 MemoryStore。注入同一存储时可在重扫后保留人工值，文件名相同但摘要变化则拒绝覆盖。 |

```python
from pathlib import Path
from invoice_core.batch import run_batch
from invoice_core.devices import create_engine
from invoice_core.tasks import TaskContext

engine = create_engine("rapid", device="cpu")
try:
    result = run_batch(Path("samples"), Path("review-output"), engine,
                       TaskContext(on_progress=lambda p: print(p.stage, p.current, p.total)))
finally:
    engine.close()
```

### 替换 OCR 和存储

1. 新引擎实现 `contracts.OCREngine`，或继承 `engines.PageEngine` 并提供 id、capabilities 和 read_page(ref, index)。逐页回调返回 (OCRPage, 总页数)。页索引从 0 开始，保留原有文字、置信度、坐标系、尺寸和旋转。批量适配器可以按文件缓存推理结果。混合 PDF 只合并缺字页，批量引擎可能在内部推理整份文件。
2. 在工厂及能力列表登记新实现。只在首次使用时加载原生库，close 释放资源。宿主自行选定引擎。设备自动回退需报告实际选择。新增模型后在不安装该模型的环境中验证其他引擎能独立运行。
3. 新存储实现 `storage.RecordStore` 的 get、save、transaction。缺记录返回 NOT_FOUND，首写预期修订号 0，后续每次加 1，异常回滚。MemoryStore 仅用于单写入者。持久化宿主还需自行处理跨数据库与文件系统提交的崩溃恢复。票笺和工作台沿用各自原有事务和任务记录，不迁移两边的库。
4. TaskContext 的 cancelled 回调返回布尔值，checkpoint 和 report 检查取消。原生整批推理要等调用返回才能停止。CoreError 暴露 code、error、retryable，自动重试前确认请求可重放。

### 移植桌面壳

实现 TypeScript PlatformAdapter，为新宿主补充 PlatformKind，在 web/platform 的 providers 列表注册可信探测和创建函数。首个匹配者生效，没有匹配者使用 Web。创建失败向上报告，避免切换身份。复用 React 组件和现有 HTTP 业务端，能力缺失时隐藏原生功能。Tauri 打包时独立携带后端、模型和规则，限制原生命令、路径授权和来源，在无相邻 Electron 目录和无系统 Python 的机器验证。现有版本没有新增 Tauri 运行依赖。

## 接入协议和兼容性

| 能力 | 票笺本机 stdio | 工作台 HTTP，前缀 /api/v1 |
| --- | --- | --- |
| 能力发现 | system.capabilities | GET /capabilities，需要原有身份 |
| 导入 | document.import 或 add | POST /workspaces/{wid}/files |
| 识别、复核 | recognition.run、review.detail、review.save | POST /workspaces/{wid}/tasks 的 recognition.run、review.save，详情走 GET /workspaces/{wid}/documents/{fid} |
| 定位 | preview.render 或 preview | GET /workspaces/{wid}/documents/{fid}/preview |
| 匹配 | 按发现结果判断 | GET /workspaces/{wid} 中的 suggestions |
| 导出 | export.execute 或 export | tasks 的 export.plan、export.execute |
| 进度和取消 | task.status、task.cancel | GET /tasks/{jid} 及 events。只沿用已有 GPU 控制接口 |

HTTP 的别名沿用 scan、edit、plan、execute_plan 的原参数及权限。请求保留 revision、request_key 和 args，同一用户下重复操作沿用任务 ID。浏览器不接收本地路径。不同传输共享业务含义，各自处理鉴权和消息格式。

票笺通过 UTF-8 单行 JSON 传输。先读 ready 和 versions，旧客户端可继续使用无版本请求。新请求示例：

```json
{"v":1,"seq":1,"task_id":"demo-1","method":"recognition.run","payload":{"id":1,"engine":"rapid"}}
```

返回进度和一次 result 或 error。seq 对应本次请求，task_id 标识操作。相同方法和载荷重放时复用会话缓存的最后 16 个终态之一，同时更新 seq。不同载荷或并发重复请求返回 CONFLICT。控制请求用独立 task_id 和 payload.target。取消只针对正在执行的任务，排队中、已完成或找不到时 accepted=false。跨进程重启不保留此缓存。C# 保管本地选择器及文件权限，不得把私有 stdio 直接暴露给网页。

v1 扩展采用可选字段和能力发现。破坏性变更新增协议版本，旧方法通过适配器过渡。版本不支持返回 VERSION。每次更改需跑契约测试和两款应用各自的打包回归。
