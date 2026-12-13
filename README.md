# 智能发票整理工具

## 票笺 0.4.0 · Windows 本地发票助手

| Windows 10/11 x64 | 使用方式 | 票夹位置 |
| --- | --- | --- |
| [下载安装版 EXE](https://github.com/BJFU-Forestry-Wolves/invoice-tool-dev/releases/download/piaojian-v0.4.0/Piaojian-0.4.0-Windows-x64-Setup.exe) | 双击安装，可选路径和桌面快捷方式。支持开始菜单和系统卸载 | 当前用户的本地应用数据目录，升级和卸载保留 |
| [下载便携版 ZIP](https://github.com/BJFU-Forestry-Wolves/invoice-tool-dev/releases/download/piaojian-v0.4.0/Piaojian-0.4.0-Windows-x64-Portable.zip) | 完整解压到可写目录，打开 `Piaojian.exe` | 程序旁的 `PiaojianData`，与安装版分开 |

[发布说明与 SHA-256](https://github.com/BJFU-Forestry-Wolves/invoice-tool-dev/releases/tag/piaojian-v0.4.0) · [使用与构建说明](studio/README.md)

1. 打开票笺，拖入 PDF 或图片，也可以多选文件或导入整个文件夹。
2. 点击「一键识别」，在本地票夹核对和编辑。可随时关闭应用，稍后继续。
3. 勾选要报销的发票，点击「导出所选」。默认保存到「下载」。目录不可写时会提示备用位置，也可以另选目录。支持七列报销顺序表、重命名附件副本和 CSV 清单。

两版均内置中文 OCR 模型，识别无需联网或登录。需要 .NET Framework 4.8 和 WebView2。安装版可联网补装缺少的 WebView2。发布程序未签名，请从本仓库下载并核对 SHA-256。建议下载到系统「下载」目录，避免在低完整性工作区中运行。

![票笺主界面，展示使用虚构数据选取两张发票并汇总金额](https://github.com/BJFU-Forestry-Wolves/invoice-tool-dev/releases/download/piaojian-v0.4.0/Piaojian-Preview.png)

需要关联订单截图、批量匹配业务编号或管理原有工作区，可继续使用 [Electron 工作台 v0.2.4](https://github.com/BJFU-Forestry-Wolves/invoice-tool-dev/releases/tag/v0.2.4)。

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

票笺使用 `piaojian-v*` 标签，构建和验证步骤见 [studio/README.md](studio/README.md)。推送 `v*` 标签会触发 Electron 工作台的 ZIP 构建流程。经典版模型通过 `models-v1` 单独分发。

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
