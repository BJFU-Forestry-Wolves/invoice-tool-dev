# Changelog

## [票笺 0.4.0](https://github.com/BJFU-Forestry-Wolves/invoice-tool-dev/releases/tag/piaojian-v0.4.0)

- 安装时可输入或浏览路径，默认使用当前用户的 Programs 目录。自动创建开始菜单和系统卸载入口，桌面快捷方式可选。
- 检查安装器和目标的 Windows 完整性级别。受限时指出原因，安装过程中登记失败会尝试恢复原文件和原有登记。
- 原目录升级保留票夹，卸载保留数据、导出和已修改文件。新增独立便携 ZIP，使用程序旁的 `PiaojianData`。

## [票笺 0.3.1](https://github.com/BJFU-Forestry-Wolves/invoice-tool-dev/releases/tag/piaojian-v0.3.1)

- 修复 Windows 拒绝创建导出目录时长时间停在「正在导出」的问题。导出前检测权限，提示可选的本地备用目录。
- 新增 Windows x64 安装版和本地票夹，支持拖放、批量识别、预览、核对、搜索和恢复已移除的记录。
- 内置中文 OCR 模型，优先读取电子 PDF 的文本层。无需配置账号、服务器或模型目录。
- 按选择导出报销顺序表与附件，可更换保存位置。同批次拦截重复票号，未填写的付款信息留空。
- 沿用 v0.2.4 的识别和报销表逻辑，保留原工作台、命令行及服务器入口。详见 [票笺说明](studio/README.md)。

## 0.1.0

- 首个公开准备版本。
- 提供附件整理、订单日期 OCR、发票销售方识别与通用分类。
- 增加模型一键下载、GitHub/镜像回退、完整哈希校验和原子安装。
- 增加隐私扫描、Windows CI 和 Release 构建。
