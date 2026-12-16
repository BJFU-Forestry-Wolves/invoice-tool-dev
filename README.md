# 智能发票整理工具

## Electron 工作台 0.2.8 预发布版 · Windows x64

[下载标准版 ZIP（约 464 MiB）](https://github.com/BJFU-Forestry-Wolves/invoice-tool-dev/releases/download/electron-v0.2.8/InvoicePlatformSpike-0.2.8-standard-windows-x64.zip) · [下载安装程序](https://github.com/BJFU-Forestry-Wolves/invoice-tool-dev/releases/download/electron-v0.2.8/InvoicePlatformSpike-0.2.8-standard-windows-x64-Setup.exe) · [发布说明与 SHA-256](https://github.com/BJFU-Forestry-Wolves/invoice-tool-dev/releases/tag/electron-v0.2.8)

- **免安装使用**只需下载 ZIP。完整解压后，双击 `InvoicePlatformSpike.exe`。
- **安装使用**请把安装程序和原名 ZIP 放在同一个目录，再双击 `*-Setup.exe`。安装程序会校验 ZIP。程序尚未做 Windows 代码签名。
- **离线识别**已内置 CPU 引擎和中文 OCR 模型，首次识别无需联网，也无需自行安装 Python。可在「识别与加速」查看显卡、驱动和实际推理设备。公开标准包内置 CPU 推理。这次预发布的 GPU 验收使用独立的本机签名通道，公开包省去该测试信任根、NVIDIA 组件及完整 GPU 离线包。
- **外观与主题**支持编辑日夜配色、字体、切角、纹理与动效，内置 Classic 和两套 Endfield 主题。可通过 JSON 导入和分享主题。
- **VLM 辅助核验**默认关闭。配置兼容的视觉模型后，可在订单核验时按需提交当前页、逐项采纳建议。使用远程服务会把所选页面发送给服务提供方，请先确认数据允许外发。

[0.2.8 验收结果](docs/ELECTRON_0.2.8_VALIDATION.md) · [识别与加速说明](docs/ELECTRON_OCR_ACCELERATION.md) · [主题制作指南](THEME_DEVELOPMENT.md) · [隐私说明](PRIVACY.md) · [第三方声明](THIRD_PARTY_NOTICES.md)

## 稳定版 · 票笺 0.5.0 与 Electron 工作台 0.2.5

[下载统一正式版 v0.5.0](https://github.com/BJFU-Forestry-Wolves/invoice-tool-dev/releases/tag/v0.5.0)。两款应用独立运行，业务库分别维护。

| Windows 10/11 x64 | 产品定位 | 使用与数据位置 |
| --- | --- | --- |
| 票笺安装版 (`Piaojian-*-Setup.exe`) | 本地发票整理（内置离线中文 OCR） | 可选安装路径，支持开始菜单和系统卸载；票夹位于本地应用数据目录，升级和卸载保留 |
| 票笺便携版 (`Piaojian-*-Portable.zip`) | 免安装即用（内置离线中文 OCR） | 完整解压到可写目录后打开 `Piaojian.exe`；票夹位于程序旁的 `PiaojianData` |
| Electron 工作台 0.2.5 (`InvoicePlatformSpike-*-windows-x64.zip`) | 关联订单截图、业务分组、多工作区管理 | 解压后运行 `InvoicePlatformSpike.exe`，首次使用 OCR 在应用内获取模型（对应 `models-v1`） |

[票笺使用与构建说明](studio/README.md) · [票笺 0.5.0 说明](docs/RELEASE_PIAOJIAN_0.5.0.md) · [Electron 0.2.5 验收说明](docs/ELECTRON_0.2.5_VALIDATION.md)

### 票笺快速上手

1. 打开票笺，拖入 PDF 或图片，也可以多选文件或导入整个文件夹。
2. 点击「一键识别」，在本地票夹核对和编辑。可随时关闭应用，稍后继续。
3. 勾选要报销的发票，点击「导出所选」。默认保存到「下载」。目录不可写时会提示备用位置，也可以另选目录。支持七列报销顺序表、重命名附件副本和 CSV 清单。

票笺两版均内置中文 OCR 模型，识别无需联网或登录；需要 .NET Framework 4.8 和 WebView2，安装版可联网补装缺少的 WebView2。所有发布程序均未签名，请从本仓库 Release 下载并核对 `.sha256` 校验值。

![票笺深色石墨主题，展示使用虚构发票的界面](https://github.com/BJFU-Forestry-Wolves/invoice-tool-dev/releases/download/v0.5.0/graphite.png)

如需查看历史稳定基线，也可继续参考 [票笺 v0.4.0](https://github.com/BJFU-Forestry-Wolves/invoice-tool-dev/releases/tag/piaojian-v0.4.0) 与 [Electron v0.2.4](https://github.com/BJFU-Forestry-Wolves/invoice-tool-dev/releases/tag/v0.2.4)。

## 经典版 · 发票与订单附件整理

一款面向 Windows 的本地发票与订单附件整理工具。它可以批量匹配附件、统一文件名，并通过 OCR 提取订单日期和发票销售方，最后生成便于人工复核的 Excel 报告。

以下说明适用于经典版。业务文件默认在本机处理，首次使用 OCR 需在应用内下载模型。

### 经典版主要功能

新增：[OCR 缓存清理与重新关联说明](docs/CACHE_ASSOCIATION.md)。扫描完成后自动补充关联，保留人工处理；“全部重新关联”会先备份再重建关联。

- 按业务编号匹配发票和订单截图
- 批量复制、分类并统一附件文件名
- 从图片和 PDF 中识别订单下单日期
- 识别发票销售方，按单日限额汇总
- 缓存已经完成的 OCR 结果，避免重复识别
- 输出识别明细、汇总结果和待人工复核项
- 在应用内检查、下载和校验 OCR 模型

支持 JPG、JPEG、PNG、BMP 和 PDF 附件。

## 经典版下载与使用

### 下载 Windows 版本

1. 打开 [经典版 v0.1.0 发行页](https://github.com/BJFU-Forestry-Wolves/invoice-tool-dev/releases/tag/v0.1.0)。
2. 下载该版本中的 `invoice_attachment_tool-windows-x64.zip`。
3. 解压到一个独立目录，不要直接在压缩包内运行。
4. 双击 `invoice_attachment_tool.exe`。
5. 第一次使用 OCR 时，在程序中点击 **一键获取模型**。

程序支持 Windows 10/11 x64。OCR 模型单独发布，因此升级应用时通常不需要重新下载模型。

### 从源码运行

需要 Python 3.11：

```powershell
git clone https://github.com/BJFU-Forestry-Wolves/invoice-tool-dev.git
cd invoice-tool-dev
python -m venv .ocr-venv
.\.ocr-venv\Scripts\python.exe -m pip install -r requirements-runtime.txt
.\.ocr-venv\Scripts\python.exe invoice_attachment_gui.py
```

## 基本使用流程

1. 准备数据表、发票目录和订单截图目录。
2. 打开程序，选择数据表、附件根目录和输出目录。
3. 选择需要执行的任务，并先进行预演检查。
4. 确认匹配结果无误后，再执行正式整理。
5. 打开输出目录，检查 Excel 报告中的待复核项目。

推荐的附件目录结构：

```text
附件根目录/
├─ 发票/
└─ 订单截图/
```

附件名中需要包含可用于匹配的业务编号，例如 `BX0001.pdf`、`BX0001(1).png`。数据表至少需要提供编号、上传人、用途、金额以及附件数量等信息。

> OCR 结果只用于辅助整理，不能替代人工财务审核。正式归档前请检查待复核项目和汇总金额。

## 经典版 OCR 模型

程序包不内置约 146 MB 的 OCR 模型。首次使用时可以直接在界面中选择下载来源：

- **自动**：先尝试 GitHub Release，失败后尝试已配置的镜像
- **GitHub**：只从本项目的模型 Release 下载
- **镜像**：只从维护者配置的镜像下载

模型会安装到 `%LOCALAPPDATA%\InvoiceAttachmentTool\models`。下载和安装过程会校验 SHA-256；安装失败不会覆盖原有的可用模型。

也可以通过命令行管理模型：

```powershell
python model_manager_cli.py status
python model_manager_cli.py download --source auto
python model_manager_cli.py verify
```

模型发布和镜像配置说明见 [docs/model-distribution.md](docs/model-distribution.md)。

## 文件名模板

默认模板为：

```text
{编号}_{上传人}_{用途}_{金额}_{附件标记}
```

还可以使用 `{下单日期}`、`{附件类型}`、`{序号}` 和 `{总数}`。建议始终保留 `{编号}` 与 `{附件标记}`，避免不同附件生成相同文件名。

## 命令行工具

普通用户建议使用图形界面。以下入口适合批处理和二次开发：

```powershell
# 匹配和整理附件
python rename_invoices_orders.py --csv <数据.csv> --attach-root <附件目录> --output-dir <输出目录> --dry-run

# 识别订单日期并生成报告
python order_date_report_cli.py --csv <数据.csv> --attach-root <附件目录> --output-dir <输出目录>

# 识别发票销售方并设置单日限额
python invoice_issuer_cli.py --manifest <分类清单.json> --attach-root <附件目录> --output-dir <输出目录> --daily-limit 1000

# 生成通用分类计划
python classify_attachments.py --workbook <数据.xlsx> --attach-root <附件目录> --rules-json <规则结果.json> --manual-labels <人工标注.xlsx> --reference-dir <参考附件目录> --output-dir <分类目录> --invoice-only-threshold 200 --dry-run
```

正式执行前建议保留 `--dry-run`，先检查计划结果。

## 数据安全与隐私

- CSV、Excel、PDF、图片、OCR 结果和缓存文件默认不会进入 Git
- 输出目录和真实业务数据应放在源码仓库之外
- 项目提供提交前隐私扫描，检查身份证号、手机号、银行卡号、密钥、本机用户路径等内容
- 如发现安全问题，请不要公开提交 Issue，处理方式见 [SECURITY.md](SECURITY.md)

隐私扫描命令：

```powershell
python scripts/privacy_check.py --scope all
python scripts/privacy_check.py --scope history
```

## 已知限制

- OCR 准确率会受到截图清晰度、平台版式和图片分辨率影响
- 模糊、裁切不完整或包含多个日期的附件可能需要人工确认
- 为兼容部分 Paddle 推理组件，模型安装路径应尽量避免中文字符
- 当前发布流程主要面向 Windows 10/11 x64

## 开发与构建

```powershell
python -m pip install -r requirements-dev.txt
python -m pytest -q
.\build.ps1
```

推送 `v*`（或 `piaojian-v*`）标签或在 GitHub Actions 手动运行 `Unified Windows Release` 工作流，会同步构建并发布**票笺**（安装版 EXE 与便携版 ZIP）和 **Electron 工作台**（Windows x64 ZIP）到同一条 GitHub Release；票笺构建和验证步骤见 [studio/README.md](studio/README.md)。经典版模型通过 `models-v1` 单独分发。

参与开发前请阅读 [CONTRIBUTING.md](CONTRIBUTING.md)。版本变化见 [CHANGELOG.md](CHANGELOG.md)。

## 许可证

项目代码采用 [MIT License](LICENSE)。PaddleOCR 等第三方组件和模型遵循各自许可证，详情见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

## 支付信息识别

新版主时间字段为“交易参考时间”，区分付款与订购；商品名称支持词典、PDF 文本层/OCR 对照及已确认订单核验，详见 [交易时间与商品核验](docs/TRANSACTION_ITEM_VALIDATION.md)。

源码界面现支持“表格关联整理”和“独立识别整理（无需 CSV）”两个分页。独立模式支持混合目录自动分类、人工核对及匹配确认、分类复制和报告导出，详见 [独立识别整理说明](docs/STANDALONE_RECOGNITION.md)。

支付信息识别：从订单截图提取支付时间，从发票提取价税合计及商品/服务名称，输出独立 Excel/JSON。界面选择“识别支付信息并生成 Excel”，或使用 `payment_info_cli.py`；详见 [支付信息识别说明](docs/PAYMENT_RECOGNITION.md)。

## Local migration

原件核对支持左右预览、大图快捷键、逐条确认及 Excel 原件索引，使用方法见 [原件快捷访问](docs/SOURCE_PREVIEW.md)。旧工作区没有可靠坐标时显示整页，已有报告不会被覆盖。

See [architecture](docs/ARCHITECTURE.md) and [local migration](docs/LOCAL_MIGRATION.md).
Use `start.ps1` as the local entry point.

RTX 4060 GPU OCR：执行 `setup-gpu.ps1` 安装独立 GPU 环境，仍用 `start.ps1` 启动，在共享 OCR 区选择「自动／独显／CPU」。详情见 [GPU 使用与验收](docs/GPU_OCR.md)。

两个分页共用任务进度区，附件可按类型分开或混合、按年月/日期分目录或平铺导出，见 [进度与导出布局](docs/PROGRESS_LAYOUT.md)。

自动关联、一键复制与七列简洁报销表：见 [简洁报销表使用说明](docs/BUSINESS_EXPORT.md)。可选择列、调整顺序、填写上传人及用途，处理说明保留在软件和独立详细报告中。

独立模式支持按交易参考时间生成正式顺序清单与编号附件，核对面板显示具体问题、原因和处理状态，详见 [顺序导出与问题状态](docs/SEQUENCE_EXPORT.md)。
