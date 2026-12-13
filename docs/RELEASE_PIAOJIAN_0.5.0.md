# 票笺 0.5.0 预发布版

适用于 Windows 10/11 x64，内置离线中文 OCR。建议先将便携版解压到新的可写目录，用测试票据体验。需要稳定版时请使用 [票笺 0.4.0](https://github.com/BJFU-Forestry-Wolves/invoice-tool-dev/releases/tag/piaojian-v0.4.0)。

**升级前请退出程序，备份整个票夹数据目录。** 新版会升级数据库，并在首次升级旧库前创建数据库快照。快照不含原件。回退时请恢复升级前的备份，避免用旧版直接写入新版票夹。

| 下载 | 使用方式 |
| --- | --- |
| [便携版 ZIP（约 99.6 MiB）](https://github.com/BJFU-Forestry-Wolves/invoice-tool-dev/releases/download/piaojian-v0.5.0/Piaojian-0.5.0-Windows-x64-Portable.zip) | 完整解压后双击 Piaojian.exe，数据保存在程序旁的 PiaojianData。 |
| [安装版 EXE（约 101.6 MiB）](https://github.com/BJFU-Forestry-Wolves/invoice-tool-dev/releases/download/piaojian-v0.5.0/Piaojian-0.5.0-Windows-x64-Setup.exe) | 可选安装位置。升级已有安装时沿用原目录。 |

## 这次更新

- 在「偏好设置 → 外观」选择跟随系统、经典青绿或深色石墨。支持预览、取消和保存。自定义主题目前仅提供开发接口。
- 点击字段可查看识别来源和候选，定位到原件对应页。有可靠坐标时会高亮。旧记录缺少的识别证据不会自动补齐。
- 重新识别保留人工修改和明确清空的值。可逐字段恢复自动结果。
- 支持连续核对、自动保存和恢复草稿。Ctrl + S 保存草稿，Ctrl + Enter 确认并继续。未确认的草稿需要先处理才能导出。

![深色石墨主题，虚构发票示例](https://github.com/BJFU-Forestry-Wolves/invoice-tool-dev/releases/download/piaojian-v0.5.0/graphite.png)

![字段来源与原件高亮，虚构发票示例](https://github.com/BJFU-Forestry-Wolves/invoice-tool-dev/releases/download/piaojian-v0.5.0/detail.png)

## 测试范围与注意事项

两种版本都需要 .NET Framework 4.8 和 Microsoft Edge WebView2。安装版仅在缺少 WebView2 时联网补装。程序没有代码签名，Windows 可能提示未知发布者。请核对附件中的 SHA256。安装版与便携版的票夹相互独立，本地数据未加密。

已用合成票据验证旧库升级、离线识别、复核、草稿和导出。仍需更多不同电脑、真实票据和完整安装卸载反馈。反馈时请隐去票号、个人信息及业务路径。

[核对与回退说明](https://github.com/BJFU-Forestry-Wolves/invoice-tool-dev/blob/piaojian-v0.5.0/studio/REVIEW.md) · [经典青绿预览](https://github.com/BJFU-Forestry-Wolves/invoice-tool-dev/releases/download/piaojian-v0.5.0/classic.png) · [主题选择预览](https://github.com/BJFU-Forestry-Wolves/invoice-tool-dev/releases/download/piaojian-v0.5.0/settings.png)
