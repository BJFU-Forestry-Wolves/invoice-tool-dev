# Electron 平台迁移验证

基线：`c6ab732`；开发分支：`codex/electron-server-spike`。实验使用独立克隆，新旧入口并存。

## 0.2.3 修复版（2026-11-19）

当前仍为**移植未验收**，不以历史合成测试宣称完整成功。新版按旧版两页签布局拆分模块，功能和人工待验收项以 [功能对照表](PLATFORM_FEATURE_PARITY.md) 为准，本轮实际结果见 [验证记录](PLATFORM_VALIDATION.md)。服务器扩展暂停。

本机最终候选入口为 `dist/electron-0.2.3-final/InvoicePlatformSpike-win32-x64/InvoicePlatformSpike.exe`。先退出此前 Electron 实例，再启动新入口，避免单实例机制只激活旧窗口；原 `dist/electron-release` 是先前版本，不作为本轮交付入口。

首次启动无需预放模型，在共享模型区域选择来源并获取即可，完成校验后刷新状态。旧工作区更改文档类型前需要扫描建立独立 OCR 缓存；缺失缓存及其他校验失败会显示明确原因和诊断编号。首次整理/导出会要求选择结果目录，后端实际在该目录新建工作子目录，解决默认内部路径较长的问题；不会覆盖既有结果。

## 运行

Windows 开发环境：Python 3.11、Node 22.12+。

```powershell
python -m venv .platform-venv
.\.platform-venv\Scripts\python.exe -m pip install -r requirements-platform-windows.lock.txt
npm ci
node node_modules/electron/install.js
.\start-electron.ps1 -Build
```

若官方 Electron 二进制主机无法访问，可在当前终端设置 `ELECTRON_MIRROR=https://npmmirror.com/mirrors/electron/` 后执行安装；仍验证 Electron npm 包携带的校验值，不关闭 TLS 验证。

原 `start.ps1`、Tkinter 界面及 CLI 继续保留。新入口默认使用独立的 `InvoicePlatformSpike` 用户目录；可通过 `INVOICE_DATA_ROOT` 指定一个代码仓库之外的新目录。桌面强制使用该目录中的平台数据库，避免继承其他服务的数据库连接。

新环境独立安装 CPU OCR 依赖。模型放在新数据目录的 `models` 下，必须通过现有模型清单哈希验证。支持管理员通过界面安装模型；也可在本机复制已验证的模型权重，之后独立保存，不共享可写缓存。未安装模型时仍可导入工作区、核对和导出已有结果。

## 分层

- `desktop`：窗口、受限 preload、本机 API 生命周期；渲染进程关闭 Node 权限，启用上下文隔离和沙箱。
- `web`：React 业务界面与独立性能场景；使用 HTTP API、SSE 进度，分页查询与虚拟列表。浏览器业务代码不调用 Node API。
- `platform_app`：FastAPI、账号/会话、所有者校验、工作区 revision、存储、任务与备份适配。
- 现有 Python 模块继续实现业务规则。桌面后台用独立进程执行持久化任务；服务器使用 Redis/RQ，默认一个 worker。

平台元数据在桌面使用 SQLite，在服务器使用 PostgreSQL/Alembic。旧 OCR 缓存保持原格式，按工作区隔离。对旧工作区只导入副本：先导入原件副本，再按内容哈希重新定位。便携工作区导出使用相对路径，不改动旧文件。

## 接口约定

所有接口位于 `/api/v1`，文档在本地模式 `/api/docs`。

- 工作区创建/列表/详情/删除、文件上传、本地目录导入、旧工作区导入与便携导出。
- 附件分页查询、字段与问题证据、PDF/图片预览及可靠区域高亮。
- `POST /workspaces/{id}/tasks` 接收 `revision`、`operation`、`args`、`request_key`；返回持久化任务 ID。同一幂等键的重试返回原任务，不重复执行。
- `GET /tasks/{id}` 返回任务状态；`GET /tasks/{id}/events` 提供 SSE 当前快照及变化，客户端自动重连。
- 同一工作区有任务时禁止修改或导入；过期 revision 返回 409。每用户最多两个未完成任务。
- 导出使用工作区归属检查后的下载接口，原件和结果目录不公开。

桌面服务仅监听回环地址、随机端口，并要求随机会话令牌。公网模式使用服务端会话 Cookie、CSRF、账号所有权和 HTTPS；不开放注册，管理员通过 CLI 管理账号。

## 功能验收表

| 功能 | 当前实现与验证 | 待验收 |
| --- | --- | --- |
| 窗口与列表 | 合成 0/1,000/10,000 条性能场景、虚拟列表、分栏及最大化/还原自动测试 | 人工拖动、跨屏 DPI、真实 OCR 并发体验 |
| 工作区 | 独立副本、导入旧 JSON、哈希定位、保存恢复、冲突及所有者检查 | 历史真实工作区批量验收 |
| 独立识别 | 原有扫描、提取和保守关联函数接入任务；合成发票 CPU 推理通过 | 真实样本与旧版全字段对照 |
| 人工核对 | 字段/类型修正、确认、确认全部、排除、规范名称、商品区域重试、报销元数据 | 高级交互和人工处理保护逐项验收 |
| 原件核对 | 可靠坐标高亮、PDF 翻页、整页/区域、大图、缩放、拖动平移、问题证据；桌面打开/定位/复制路径及哈希重定位界面 | 不同文件类型、跨屏 DPI、缺失原件和手势的人工验收 |
| 分组与关联 | 手工分组、建议确认/拒绝、解除、自动关联、备份重建、业务组摘要及建议成员选择联动 | 复杂业务组和快捷键等价性的逐项人工验收 |
| 报表与复制 | 原有报销表、详细报告、布局设置、整理预览、附件包下载；合成报表和金额列验证 | 原有列选择/排序体验、跨机报告超链接及真实样本序号验收 |
| CSV 页面 | 原整理/下单日期/支付信息工作流适配；目录上传、自定义命名模板；合成预演及复制验证 | 完整三任务真实样本验收 |
| 模型/缓存/词典 | 独立模型目录、设备选项、模型安装、工作区缓存清理、按用户词典；冻结包 CPU OCR 合成验收通过 | GPU、新机器模型初始化及真实样本验收 |
| 服务器 | Linux CPU 镜像、22 项 API/PostgreSQL/RQ/备份恢复集成测试、禁网 CPU OCR 合成验证通过；Compose、账号和上传边界已实现 | 公网 HTTPS、多用户浏览器、worker 崩溃恢复、生产负载与实际数据恢复待验收 |

这是一份可运行的迁移验证版本，不是已经完成全部功能等价和公网验收的正式替代版本。

## 测试与分发

```powershell
npm run build
npm run test:desktop
node validation/electron-business.mjs
.\.platform-venv\Scripts\python.exe -m pytest -q
.\build-electron.ps1
```

性能场景、截图和测试原件均为合成数据。原始测量写入被排除的 `validation-local`，结论见 `PLATFORM_VALIDATION.md`。Windows 分发通过白名单暂存目录组装，包含 Electron 与独立 PyInstaller 后端，不包含源工作区、维护文件、虚拟环境或模型权重。

CI 增加 Windows 桌面与 Linux PostgreSQL/Redis 集成任务；新增配置尚未推送执行，不能据本机测试声明远程 CI 通过。

回退直接使用原目录、原入口与原工作区。任何版本间交接均导出新副本，完成真实验收前不合并 `main`。
