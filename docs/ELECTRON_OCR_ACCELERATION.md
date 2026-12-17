# Electron 工作台 0.2.9 识别与加速

在「识别与加速」中选择自动模式或手动指定设备。首次校准使用合成图测试 CPU 和可用显卡，保存结果。更换显卡或驱动后可重新测试。部分算子由 CPU 处理，核显可能比 CPU 慢。显卡异常时请查看处理日志，必要时手动选择 CPU。模型缺失请重新安装完整程序。无需下载旧版 GPU 组件。

[测试结果与限制](ELECTRON_0.2.9_DIRECTML.md)

---

## 历史说明（仅限 0.2.8 及更早版本）

### Windows 工作台识别与加速

标准测试包含 CPU OCR 和中文模型。离线测试包另外提供已签名的 NVIDIA GPU 分卷。两版都可以安装或便携运行。兼容 NVIDIA 驱动和可用显存仍由电脑提供。

- 安装时保持对应版本的 `*-Setup.exe` 与原始 ZIP 同目录，双击安装程序。它校验并解压内容，在当前用户的开始菜单添加工作台入口。卸载时可选择保留或清理 NVIDIA 加速组件，模型和工作区保留。
- 便携使用时完整解压 ZIP，在解压目录内打开 `InvoicePlatformSpike.exe`。

工作台的「识别与加速」显示显卡、驱动、加速组件状态和实际自检结果。新用户的设备模式是「自动」。加速准备期间可以立即用 CPU，也可以等待独显。已有 CPU 偏好继续生效。强制选择独显时，组件缺失或 GPU 无法恢复会在处理日志暂停任务，显示原因。处理后点击「重试并继续」，已经完成的页会在同一任务内复用。也可取消，已完成文件仍保留在 OCR 缓存中。等待超过 30 分钟或退出工作台会释放工作区。CPU 模式仅调用 CPU 推理。

应用会在后台识别网络用量。发现计费网络或无法确认网络用量时，点击「安装加速组件」再确认下载。点击「暂停下载」保留分卷进度。验证通过的分卷按需直接读取，无需提前拼接大 ZIP。「继续安装」可恢复。需要手动导入时，把 `gpu-manifest.json` 和所有 `*.partNNN` 保存在同一目录，再在「导入离线组件」中选择清单。「执行自检」可重新校验已安装组件，「修复加速组件」重新安装签名来源的版本。

普通配置下，加速组件、模型和硬件记录位于 `%LOCALAPPDATA%\InvoiceAttachmentTool`。工作区继续使用自己的目录。更换便携程序目录时可继续使用已安装组件。「查看存储占用」显示加速组件、缓存、随包分卷及可释放容量。「打开存储目录」可查看本机管理的组件目录。普通便携包无需管理员权限，显卡驱动由 Windows 和 NVIDIA 单独维护。测试包签名用于本机验收，正式镜像要使用正式密钥部署。

## 保留离线修复介质

请保留完整离线版的原始 ZIP。Setup 校验原 ZIP，并记录本次安装使用的介质。应用完成 NVIDIA 组件自检并启用后，才会核对该介质并释放安装目录下已经冗余的分卷副本。便携 ZIP、用户下载的原始 ZIP 和外部导入目录由用户管理。移动安装介质后，可在「导入离线组件」选择原 ZIP 恢复。介质缺失、摘要失败或文件正在使用时，现有副本继续保留。历史运行时槽位继续保留以便回退。

## 构建与测试

1. 用 Windows x64 Python 3.11 获取官方 CPython embeddable ZIP 和 Windows 原始 wheels。wheelhouse 使用 `paddlepaddle-gpu==3.2.0` 的 cu126 版、`paddleocr==3.7.0`、`paddlex==3.7.2`、`nvidia-cudnn-cu12==9.9.0.52` 及完整锁定依赖。组件的 `build-inputs.json` 保存输入摘要。复建时将该文件传入 `--lock`。
2. 运行 `python scripts/build_gpu_component.py <embed.zip> <wheelhouse> <新运行目录>`。使用生成的 `python/python.exe` 执行 `-B -m order_date.gpu_worker --self-test --models <已验证模型> --manifest <模型清单>`。
3. 用 `node scripts/sign_gpu_component.mjs keygen <仓库外密钥.pem>` 生成本机测试密钥，然后执行 `node scripts/sign_gpu_component.mjs package <密钥.pem> <运行目录> <新分卷目录>`。正式构建由发布负责人提供密钥。发布包只收录公钥。签名后可核对清单与分卷的 SHA-256。
4. 将公钥置于 `gpu-channel/public.pem` 并设置 `INVOICE_GPU_CHANNEL`，把 `INVOICE_EMBEDDED_MODELS` 指向名为 `cpu-models` 的校验模型目录，设置 `INVOICE_REQUIRE_MODELS=1`。运行 `build-electron.ps1` 打包标准版。
5. 离线版额外设置 `INVOICE_OFFLINE_GPU` 指向名为 `offline-gpu` 的分卷目录。可以复用同一次构建的后端和前端，执行 `node desktop/package.mjs` 输出另一目录。
6. 默认从项目固定发布源获取组件。发布者可在打包前设置 `INVOICE_GPU_MIRRORS`，以分号分隔可信 HTTPS 下载目录。固定源不可达时，应用按构建清单顺序尝试镜像。镜像内仍需使用同一套已签名清单和原名分卷。本机下载验收通过隔离数据根和回环测试服务。运行时环境变量不能加入正式镜像。开发机显式 GPU 环境设置和老版 `gpu-runtime.local.json` 继续兼容。
7. 对两种 Electron 目录分别运行 `python scripts/package_electron_archive.py <InvoicePlatformSpike-win32-x64> <standard 或 offline> <版本> <产物目录>`。脚本检查打包资源，生成 ZIP 后复读所有条目的 CRC，并写入 SHA-256 文件。
8. 对经校验的标准版与离线版 ZIP 分别运行 `scripts/build_electron_installer.ps1 -Archive <ZIP> -ExpectedSha256 <校验值>`。`-TestBuild` 同时生成隔离测试入口，使用 `python validation/electron-installer.py <产物目录>` 验证。正式交付时只分发 `*-Setup.exe`、对应 ZIP 及校验文件。

0.2.8 重跑体积比较时，用 `scripts/audit_electron_size.py` 固定 `standard`、`offline`、`standard-zip` 和 `offline-zip` 标签，候选审计用 `--compare <基线JSON>` 及 `--require-smaller <标签:字段>`。可另设 `--level 1`、`6` 或 `9` 比较同一程序集，生成两版交付时使用 `--level 9`。独立后端可用 `PyInstaller --distpath <隔离输出> --workpath <隔离缓存> platform_backend.spec` 构建，再将 `INVOICE_BACKEND_DIST` 指向产出的 `platform_backend` 目录。当前减量保留原桌面 CPU 后端依赖，Electron 的区域资源规则位于 desktop/package.mjs，服务端容器继续使用部署锁文件。

CPU OCR、组件选择和模型自检使用本机数据。VLM 有独立的业务开关与确认流程。测试组件依赖的再分发条款见 [GPU 组件第三方声明](GPU_COMPONENT_NOTICES.md)。
