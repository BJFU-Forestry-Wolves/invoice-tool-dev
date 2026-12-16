# 隐私数据隔离规则

## 目录边界

- `invoice-tool-dev/` 是唯一 Git 仓库，只保存源码、测试、构建配置和脱敏文档。
- `../附件/` 保存报销附件，不属于 Git 工作树。
- `../本地测试数据/` 保存真实冒烟清单与 OCR 输出，不属于 Git 工作树。
- CSV 和 Excel 文件必须保存在 Git 仓库外，例如工作区根目录或单独的数据目录。

## Electron 的 VLM 辅助核验

VLM 默认关闭。仅在 Electron 核验窗口主动选择当前页时运行辅助核验。本机回环服务接收该页图像。HTTPS 服务每次发送前都会显示服务地址、第几页和发送范围，选择取消便不会向该服务发出请求。合成图连接测试使用内置图像，HTTPS 测试也会单独征求确认。

请求包含一张有尺寸限制的整页图像、模型名和固定提取指令。应用会按需将密钥放入发往其绑定地址的认证请求头。工作区、文件路径、原始 OCR、人工修改记录以及其他页面均留在本机。服务商对所收图像的处理与留存以其条款为准。

密钥由 Electron 主进程持有。系统加密可用时，绑定地址和密钥的密文存入 Electron 用户配置目录。系统加密不可用时，密钥只保留在本次应用运行的内存中。更换服务地址会解除旧密钥的绑定。VLM 设置中的「清除配置」会移除已保存的地址、模型和密钥。

通过本地证据校验的建议只显示在当前核验窗口。逐字段采纳时先进入草稿，由已有的「保存字段修正」操作保存。原始 OCR 保留，模型响应不写入日志或工作区。

## 提交保护

仓库 `.gitignore` 额外拒绝 CSV、Excel、PDF、常见图片和 OCR 结果文件。真实输入清单不得复制进仓库；需要运行 P0 冒烟时，显式传入仓库外清单：

```powershell
.\.ocr-venv\Scripts\python.exe .\p0_ocr_smoke.py --manifest ..\本地测试数据\p0-smoke-manifest.json
```

提交前至少执行：

```powershell
python scripts/privacy_check.py --scope all
python scripts/privacy_check.py --scope history
git status --short
git diff --cached --name-only
```

仓库通过 `core.hooksPath=.githooks` 启用提交钩子。钩子会阻止上述敏感文件类型及疑似真实 BX 编号进入新提交。
