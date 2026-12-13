# 票笺 0.4.0 · Windows 本地版

基于 `invoice-tool-dev` 的 `v0.2.4`（`4552d6d`）开发。上游工作台、原来的命令行和网页服务器仍保留在仓库里。本目录是给个人整理发票的独立入口。

## 选择版本

- **[安装版](https://github.com/BJFU-Forestry-Wolves/invoice-tool-dev/releases/download/piaojian-v0.4.0/Piaojian-0.4.0-Windows-x64-Setup.exe)**　默认使用 `%LOCALAPPDATA%\Programs\Piaojian`。也可以输入完整路径或点击「浏览」选择本机的空目录。开始菜单和 Windows「已安装的应用」会登记票笺，可取消桌面快捷方式。安装完成后可选择打开应用或直接结束。安装器只在缺少 WebView2 时联网安装微软组件。
- **[便携版](https://github.com/BJFU-Forestry-Wolves/invoice-tool-dev/releases/download/piaojian-v0.4.0/Piaojian-0.4.0-Windows-x64-Portable.zip)**　完整解压 ZIP，双击 `Piaojian.exe`。保留 `Piaojian.portable` 标记，票夹始终在程序旁的 `PiaojianData`。需要本机已有 .NET Framework 4.8 和 WebView2。使用可写目录，建议先退出票笺再移动整个文件夹。

两个版本均适用于 Windows 10/11 x64，均内置中文识别模型。安装版与便携版共用单实例锁，请先关闭当前版本再打开另一个版本。两种票夹独立，不会自动合并。程序未签名，请从发行页获取并核对 SHA-256。

## 日常使用

1. 打开票笺。偏好设置中可查看当前票夹位置。
2. 把发票拖入窗口，或用「选择发票」「导入文件夹」。支持 PDF、JPEG、PNG、BMP、WebP、TIFF。每份最多 100 MB、50 页。建议一票一文件。无需 CSV、特定编号或预分类目录。
3. 点击「一键识别」。本地库保留原件副本和字段，原文件不改动。电子 PDF 优先用文本层，图片与扫描件使用随安装包分发的 RapidOCR 中文模型。图片会标为待核对。点击发票可预览、翻页、放大、修改并确认。
4. 勾选记录，点击「导出所选」。默认导出到 Windows 定义的下载文件夹。若该目录无法写入，应用会在确认前提示改用数据目录下的「票笺导出」。点击「更改」可另选位置。每次生成独立目录。票号相同的记录不能在同一批次重复导出。已导出记录可再次选择。
5. 默认表格为 `报销顺序表.xlsx`，沿用 v0.2.4 的上传人、日期、开票日期、发票类型、实付款、用途（必填）、发票单号后四位。未填写的付款日期和实付款会留空。可以勾选另加价税合计和完整票号。副本遵循 `{编号}_{上传人}_{用途}_{金额}_{附件标记}`，按月份归档，另附 `summary.csv`。取消副本选项可只导出 Excel。

`Ctrl+O` 选择发票，`Ctrl+K` 搜索，`Ctrl+E` 导出所选，在核对界面按 `Ctrl+S` 保存。

## 更新与排错

- 安装版默认沿用上次登记的安装路径，支持原目录覆盖升级。更换安装位置前请在 Windows 中卸载原程序。卸载会保留票夹和导出文件。若旧版使用了程序旁的 `PiaojianData`，请先退出程序并另行备份数据，改用新路径时原目录的票夹不会自动跟随。
- 便携版升级时请先完整解压至新目录。退出旧版后把原 `PiaojianData` 复制到新程序旁。不要覆盖已有数据的文件夹。删除便携版前应备份票夹和导出文件。
- 遇到低完整性提示时，请从发行页直接下载到系统「下载」目录，选择普通本地文件夹安装或解压。安装器不会自动提权、改写系统权限或换用其他路径。若导出目录不可写，确认框会显示备用位置，亦可点击「更改」。
- 在 PowerShell 中运行 `Get-FileHash .\Piaojian-0.4.0-Windows-x64-Setup.exe -Algorithm SHA256` 并与对应 `.sha256` 文件核对。便携版可对 ZIP 同样操作。

## 本地数据

安装版优先使用 `%LOCALAPPDATA%\Piaojian\Data`，其次是 `%USERPROFILE%\PiaojianData`、程序旁的 `PiaojianData`。当前用户的权限不足时自动尝试下一处，保留原有票夹优先。数据库为 `library/library.sqlite3`，副本在 `library/originals/`。数据未加密。回收站只做可恢复移除，卸载保留票夹。备份时请先退出程序，再复制整个数据目录。如果使用了程序旁的数据目录，移走或删除安装目录前请先备份。

应用不要求账号，不启动网络服务。`ui.piaojian.invalid` 在 WebView2 内映射到本地静态界面，工作进程通过标准输入输出通信。应用不向外上传票据，系统同步目录、系统安全软件及微软组件本身的网络行为由用户系统配置控制。仅缺少 WebView2 时，安装器会调用微软签名的联网引导程序。发票真伪、付款事实仍需自行核对。

## 构建

Windows 10/11 x64，.NET Framework 4.8，PowerShell 7，Python 3.12 x64。源码位于 `studio`，从仓库根目录执行以下命令。首次构建时，`studio/prepare.ps1` 会在 `build/studio` 下创建隔离环境并下载依赖。所有进程均以普通用户运行。

```powershell
.\studio\prepare.ps1
.\build\studio\engine\Scripts\python.exe .\studio\freeze.py
.\studio\stage.ps1
.\studio\installer.ps1
```

`freeze.py` 收集离线引擎、模型、规则和许可证。`stage.ps1` 编译 WebView2 宿主。`installer.ps1` 生成逐文件 SHA-256 表、卸载程序、Windows 安装包、便携 ZIP 和两份校验文件。输出在 `dist/studio`。UI 图标资源已生成，不需 Node.js 即可构建。需更新图标时运行 `studio/art.cjs`，依赖 `lucide`、`sharp`。

## 验证

`python -m pytest -q tests/test_studio_export.py` 可用临时生成的样本验证写入被拒绝、选择备用目录和中途失败时的数据保护，不需要加载 OCR 模型。`verify.ps1` 可不传样本执行两种包的完整性验证。如提供两份合成样本，还会回归离线 PDF、图片识别和导出。

```powershell
.\studio\stage.ps1 -TestBuild
.\studio\tests\run-ui.ps1 -Sources $twoSamplePdfs
.\studio\tests\verify.ps1 -Sources $twoSamplePdfs
```

`$twoSamplePdfs` 是两份测试票的绝对路径数组。请使用两份内容不同、可直接识别的合成发票。界面测试按测试文件名搜索，不依赖特定商户。测试模式独立于正式二进制，模拟选择器返回值，并通过系统文件对象派发拖放事件。`--verify-only` 在安装包旁的隔离目录执行解包及哈希核对，不写入快捷方式和卸载注册表。自动化测试保留截图和测试库在 `build/studio/tmp` 便于排查，处理私人材料之后请清理对应的测试目录。任何安装包中都不应包含票据、测试截图或用户数据库。

安装集成测试需先执行 `./studio/installer.ps1 -TestBuild`。将 `build/studio/InstallerTests.exe` 复制到普通用户临时目录下全新、名称以 `Piaojian-QA-` 开头的空目录并运行。测试会短暂写入当前账户的票笺卸载登记和快捷方式，运行前会拒绝已存在的票笺登记或快捷方式。检查 `qa.log` 的 `PASS all`，测试结束后可清理本次测试临时目录。低完整性环境只测试拒绝安装分支。

## 发布

票笺使用 `piaojian-v<版本号>` 标签，避免触发原 Electron 工作台的 `v*` 打包流程。先执行仓库隐私扫描、回归测试和安装包校验，再将安装程序、便携版 ZIP 和各自的 `.sha256` 文件放入该版本的 GitHub Release。使用说明和仅含虚构数据的界面预览可作为附件。请勿打包整个 `dist` 目录，其中可能有本机票夹。
