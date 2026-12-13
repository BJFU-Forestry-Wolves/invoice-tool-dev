**适用于 Windows 10/11 x64，两个版本均内置中文 OCR 模型。**

| 版本 | 下载与使用 |
| --- | --- |
| 安装版 | [下载 EXE（约 102 MiB）](https://github.com/BJFU-Forestry-Wolves/invoice-tool-dev/releases/download/piaojian-v0.4.0/Piaojian-0.4.0-Windows-x64-Setup.exe)，双击后可选安装位置和桌面快捷方式。 |
| 便携版 | [下载 ZIP（约 100 MiB）](https://github.com/BJFU-Forestry-Wolves/invoice-tool-dev/releases/download/piaojian-v0.4.0/Piaojian-0.4.0-Windows-x64-Portable.zip)，完整解压后运行 `Piaojian.exe`。无需安装，票夹保存在程序旁。 |

## 安装更清楚

![票笺安装窗口，展示示例路径](https://github.com/BJFU-Forestry-Wolves/invoice-tool-dev/releases/download/piaojian-v0.4.0/Piaojian-Setup-Preview.png)

- 安装版默认使用 `%LOCALAPPDATA%\Programs\Piaojian`，可手动输入路径、浏览目录或恢复默认设置。自动添加开始菜单和系统卸载入口。
- 安装前检查运行权限及目标目录。受限时给出提示，不再自动改换目录。快捷方式或卸载登记失败会尝试还原安装前的状态。
- 升级默认使用原安装目录。卸载保留原有票夹和导出文件。已注册旧版需更换安装位置时，请先卸载再安装。

## 票夹与兼容性

便携版使用独立的 `PiaojianData`，安装版不会自动读取便携版票夹。迁移前请退出应用，备份整个数据目录。旧版若曾把数据保存在安装目录旁，换位置前也请先备份。实际位置可在「偏好设置」查看。

两版均需要 .NET Framework 4.8 和 Microsoft Edge WebView2。仅安装版会在缺少 WebView2 时联网补装。程序未做代码签名，Windows 可能提示未知发布者。建议直接下载到系统「下载」目录，并用附带的 `.sha256` 校验文件检查下载内容。

[使用说明与构建方法](https://github.com/BJFU-Forestry-Wolves/invoice-tool-dev/blob/piaojian-v0.4.0/studio/README.md) · [发票管理界面示例](https://github.com/BJFU-Forestry-Wolves/invoice-tool-dev/releases/download/piaojian-v0.4.0/Piaojian-Preview.png)
