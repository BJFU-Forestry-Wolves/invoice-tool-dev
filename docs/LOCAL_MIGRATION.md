# 本机迁移说明（2026-11-08）

迁移时将代码复制到独立项目目录，保留原代码；CSV、发票、分类清单、历史结果和原缓存留在业务目录，不提交到 Git。下文路径均为示例，请替换为实际项目目录。

## 日常启动

在任意 PowerShell 工作目录执行：

```powershell
& 'D:\Projects\invoice-tool-dev\start.ps1'
```

该入口使用自身目录下的 .ocr-venv，支持传递 --version、--model-status。GUI 中继续选择原 CSV 和附件路径，结果输出到代码目录之外。

打包程序：dist\invoice_attachment_tool\invoice_attachment_tool.exe。移动打包程序时应保留整个 invoice_attachment_tool 目录。

## 环境与重建

使用 Python 3.11 基础解释器，在新项目目录重新创建虚拟环境，不直接复制旧虚拟环境。

```powershell
py -3.11 -m venv .ocr-venv
.\.ocr-venv\Scripts\python.exe -m pip install -r requirements-runtime.txt
py -3.11 -m venv .build-venv
.\.build-venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.build-venv\Scripts\python.exe -m pytest -q
.\build.ps1
```

复用现有用户目录 OCR 模型，已通过哈希校验。主依赖版本保持 requirements 文件规定的版本；未完全锁定的间接依赖存在更新，迁移旁证中保存了新旧包快照、版本差异和安装日志。

## 保全与回退

- 保留完整 .git、分支、远程、hooks 及 14 个原有未跟踪脚本；未进行提交、推送或父仓库配置修改。
- 目标父目录自身也是 Git 仓库，操作本项目时请在 invoice-tool-dev 内运行 Git。
- 虚拟环境、构建输出和缓存未复制；node_modules 目录联接未遍历。排除项已清点，原件均保留。
- 私人脚本、业务资料及历史报表引用未调整。
- 如需回退，使用原代码目录的 .ocr-venv\Scripts\python.exe 启动原 invoice_attachment_gui.py。
- 首次实际业务处理确认完成前保留原代码，本次不自动删除。

## 验收记录

完整证据位于同级 invoice-tool-dev-migration-20261108，入口为 ACCEPTANCE.md。架构说明见 ARCHITECTURE.md。

历史缓存中的旧引擎指纹与当前程序不匹配，新旧程序首次抽样均未命中；原程序本次生成的兼容缓存已由新程序成功复用。不要修改缓存指纹来强行命中。
