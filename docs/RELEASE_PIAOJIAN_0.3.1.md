直接下载 [Windows x64 安装包](https://github.com/BJFU-Forestry-Wolves/invoice-tool-dev/releases/download/piaojian-v0.3.1/Piaojian-0.3.1-Windows-x64-Setup.exe)（约 102 MiB），双击即可安装。中文 OCR 模型已包含在内。

## 三步整理发票

1. **导入**　拖入 PDF 或图片，也可以多选文件或导入文件夹。无需先整理文件名或准备 CSV。
2. **识别**　点击「一键识别」。结果和原件副本保存在本地票夹中，可预览、搜索、编辑和核对。
3. **导出**　勾选需要的记录，点击「导出所选」。可生成七列报销顺序表、按月归档的发票副本和汇总清单，也可以只要 Excel。

![票笺界面预览，使用虚构示例](https://github.com/BJFU-Forestry-Wolves/invoice-tool-dev/releases/download/piaojian-v0.3.1/Piaojian-Preview.png)

## 本版修复

- 修复下载目录不可写时长时间停在「正在导出」的问题。确认前会检查目录，必要时提示使用本地「票笺导出」。
- 导出时显示当前步骤。写入失败可更改位置重试，完成后可以直接打开文件夹或表格。
- 每批导出使用独立目录，拦截重复票号。未填写的付款日期和实付款留空，请在报销前核对。

## 安装与数据

支持 Windows 10/11 x64，需要 .NET Framework 4.8。仅缺少 WebView2 时需要联网安装该组件。应用未做代码签名，Windows 可能提示未知发布者。请从本页下载，并用随附的 `.sha256` 文件核对安装包。

票笺无需登录，不上传票据。票夹数据未加密，卸载后仍会保留。升级前可在「偏好设置」查看票夹位置，退出应用后备份票夹。若原来安装在安装包旁的 `Piaojian-Desktop` 目录，请把新版安装包放回原安装包所在目录再运行。

[使用说明](https://github.com/BJFU-Forestry-Wolves/invoice-tool-dev/blob/piaojian-v0.3.1/studio/README.md) · [原 Electron 工作台 v0.2.4](https://github.com/BJFU-Forestry-Wolves/invoice-tool-dev/releases/tag/v0.2.4)
