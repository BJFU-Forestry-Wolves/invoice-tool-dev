# 发票整理程序架构

程序以 Python 3.11 为基础，在 Windows 本地运行。界面使用 Tkinter；识别依赖 PaddleOCR、PaddleX 和 PaddlePaddle；图像与工作簿处理使用 Pillow 和 openpyxl。

## 入口与处理流程

| 模块 | 职责 |
| --- | --- |
| invoice_attachment_gui.py | 图形界面；后台线程执行任务，队列传递进度；接入附件整理、订单日期识别及模型管理 |
| rename_invoices_orders.py | 读取 CSV，按业务编号匹配附件，按人员复制和重命名，输出 summary.csv；支持预演 |
| order_date/ | 数据加载、文件扫描与哈希、OCR 缓存、平台识别、日期候选提取、规则评分、编号汇总、JSON/Excel 输出 |
| invoice_issuer/ | 读取分类清单上下文，复用 OCR 管线，识别销售方，按日期和商户汇总并检查限额 |
| classify_attachments.py | 综合工作簿、识别结果和人工复核，制定分类复制计划并生成分类清单；支持预演 |

主要数据流：

```text
CSV + 附件 → 编号匹配 → 复制及重命名 → 汇总与缺失项
CSV/分类清单 + 附件 → 哈希扫描 → OCR缓存/识别
                  → 日期规则/销售方提取 → 汇总 → JSON + Excel
```

销售方识别、分类和验证具有独立 CLI 入口，当前 GUI 未接入全部命令行能力。

## 资源与运行状态

- order_date/rules 保存平台及公共识别规则；models/manifest.json 保存模型版本及校验信息；config/release.json 保存发布配置。
- 核心资源根据代码文件位置定位，可随代码目录整体迁移。
- OCR 模型默认位于 %LOCALAPPDATA%\InvoiceAttachmentTool\models。
- SQLite OCR 缓存以文件哈希和引擎指纹为键；日期提取缓存还包含业务编号与规则版本。
- 日期识别、销售方识别及分类流程要求输出位于代码目录之外。业务材料、缓存和验收输出应独立保存。

## 测试与发布

现有 17 个测试模块、59 项测试，覆盖数据加载、文件分组、OCR 适配和缓存、日期规则、工作流、分类、销售方识别和报表。build.ps1 调用 PyInstaller 生成 Windows onedir 程序；GitHub Actions 提供测试和发布流程。

仓库中保留了 14 个原有未跟踪业务脚本，部分需要 pdfplumber、pypdf 或 Codex 的 @oai/artifact-tool Node 环境。本次仅保留这些脚本，不运行、不提交，也不将其额外依赖加入主程序基础依赖。
