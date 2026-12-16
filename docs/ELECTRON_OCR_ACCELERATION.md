# Windows 工作台识别与加速

标准测试包含 CPU OCR 和中文模型。离线测试包另外提供已签名的 NVIDIA GPU 分卷。两版都可以安装或便携运行。兼容 NVIDIA 驱动和可用显存仍由电脑提供。

- 安装时保持对应版本的 `*-Setup.exe` 与原始 ZIP 同目录，双击安装程序。它校验并解压内容，在当前用户的开始菜单添加工作台入口。卸载时可选择保留或清理 NVIDIA 加速组件，模型和工作区保留。
- 便携使用时完整解压 ZIP，在解压目录内打开 `InvoicePlatformSpike.exe`。

工作台的「识别与加速」显示显卡、驱动、加速组件状态和实际自检结果。新用户的设备模式是「自动」。加速准备期间可以立即用 CPU，也可以等待独显。已有 CPU 偏好继续生效。强制选择独显时，组件缺失或 GPU 无法恢复会在处理日志暂停任务，显示原因。处理后点击「重试并继续」，已经完成的页会在同一任务内复用。也可取消，已完成文件仍保留在 OCR 缓存中。等待超过 30 分钟或退出工作台会释放工作区。CPU 模式仅调用 CPU 推理。

应用会在后台识别网络用量。发现计费网络或无法确认网络用量时，点击「安装加速组件」再确认下载。点击「暂停下载」保留分卷进度。「继续安装」可恢复。需要手动导入时，把 `gpu-manifest.json` 和所有 `*.partNNN` 保存在同一目录，再在「导入离线组件」中选择清单。「执行自检」可重新校验已安装组件，「修复加速组件」重新安装签名来源的版本。

普通配置下，加速组件、模型和硬件记录位于 `%LOCALAPPDATA%\InvoiceAttachmentTool`。工作区继续使用自己的目录。更换便携程序目录时可继续使用已安装组件。「管理存储空间」可打开组件目录。普通便携包无需管理员权限，显卡驱动由 Windows 和 NVIDIA 单独维护。测试包签名用于本机验收，正式镜像要使用正式密钥部署。

## 构建与测试

1. 用 Windows x64 Python 3.11 获取官方 CPython embeddable ZIP 和 Windows 原始 wheels。wheelhouse 使用 `paddlepaddle-gpu==3.2.0` 的 cu126 版、`paddleocr==3.7.0`、`paddlex==3.7.2`、`nvidia-cudnn-cu12==9.9.0.52` 及完整锁定依赖。组件的 `build-inputs.json` 保存输入摘要。复建时将该文件传入 `--lock`。
2. 运行 `python scripts/build_gpu_component.py <embed.zip> <wheelhouse> <新运行目录>`。使用生成的 `python/python.exe` 执行 `-B -m order_date.gpu_worker --self-test --models <已验证模型> --manifest <模型清单>`。
3. 用 `node scripts/sign_gpu_component.mjs keygen <仓库外密钥.pem>` 生成本机测试密钥，然后执行 `node scripts/sign_gpu_component.mjs package <密钥.pem> <运行目录> <新分卷目录>`。正式构建由发布负责人提供密钥。发布包只收录公钥。签名后可核对清单与分卷的 SHA-256。
4. 将公钥置于 `gpu-channel/public.pem` 并设置 `INVOICE_GPU_CHANNEL`，把 `INVOICE_EMBEDDED_MODELS` 指向名为 `cpu-models` 的校验模型目录，设置 `INVOICE_REQUIRE_MODELS=1`。运行 `build-electron.ps1` 打包标准版。
5. 离线版额外设置 `INVOICE_OFFLINE_GPU` 指向名为 `offline-gpu` 的分卷目录。可以复用同一次构建的后端和前端，执行 `node desktop/package.mjs` 输出另一目录。
6. 默认从项目固定发布源获取组件。发布者可在打包前设置 `INVOICE_GPU_MIRRORS`，以分号分隔可信 HTTPS 下载目录。固定源不可达时，应用按构建清单顺序尝试镜像。镜像内仍需使用同一套已签名清单和原名分卷。本机下载验收通过隔离数据根和回环测试服务。运行时环境变量不能加入正式镜像。开发机显式 GPU 环境设置和老版 `gpu-runtime.local.json` 继续兼容。
7. 对两种 Electron 目录分别运行 `python scripts/package_electron_archive.py <InvoicePlatformSpike-win32-x64> <standard 或 offline> <版本> <产物目录>`。脚本检查打包资源，生成 ZIP 后复读所有条目的 CRC，并写入 SHA-256 文件。
8. 对经校验的标准版与离线版 ZIP 分别运行 `scripts/build_electron_installer.ps1 -Archive <ZIP> -ExpectedSha256 <校验值>`。`-TestBuild` 同时生成隔离测试入口，使用 `python validation/electron-installer.py <产物目录>` 验证。正式交付时只分发 `*-Setup.exe`、对应 ZIP 及校验文件。

CPU OCR、组件选择和模型自检使用本机数据。VLM 有独立的业务开关与确认流程。测试组件依赖的再分发条款见 [GPU 组件第三方声明](GPU_COMPONENT_NOTICES.md)。
