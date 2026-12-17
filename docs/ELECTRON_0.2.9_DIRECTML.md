# 工作台 0.2.9 · DirectML 工作台测试版

实验分支从 `electron-v0.2.8` 开始。它提供模型转换、ONNX CPU 和 DirectML 推理、适配器枚举、合成样本校准与逐页对照工具。实验分支的 Electron 已经接入独立 ONNX 工作进程。正式版本仍沿用原有引擎。

## 首轮对照与合并条件

Windows 11 x64 上用 10 个合成文件共 12 页对照。三个模型均为 FP32 ONNX。以 Paddle CPU 为参照，ONNX CPU、RTX 4060 Laptop 和 AMD Radeon 610M 的文字、顺序、文字框和关键字段一致，置信度存在微小浮点差异。两张显卡均有 DirectML 算子和少量 CPU 回落。AMD 在这批输入上慢于 ONNX CPU，设备选择需要通过实际测速决定。

在 RTX 4060 Laptop 上与历史 CUDA 引擎交错运行七组，关闭业务缓存。下表为耗时中位数，首张从模型初始化完成后计时，单页 P95 不含多页文件。

| 指标 | CUDA | DirectML |
| --- | ---: | ---: |
| 冷初始化 | 6.219 秒 | 3.391 秒 |
| 加载后首张 | 0.442 秒 | 0.573 秒 |
| 首轮整批 | 2.421 秒 | 2.560 秒 |
| 热推理整批 | 1.953 秒 | 1.898 秒 |
| 单页 P95 | 0.472 秒 | 0.466 秒 |

首张耗时七轮均增加，中位数增加 29.56%。与 CUDA 比较时，一个 PDF 文字框偏移 1–2 像素，文字、顺序和关键业务字段一致。以上结果仅覆盖这组样本。

合并前须定位首张和首轮延迟，消除可复现的退化，复核文字框差异及其对原件定位的影响。随后验证工作台设备设置、任务中途故障恢复、旧组件兼容、离线安装升级和异机运行。当前故障回退只做过模拟测试。详见[联合路线图](PIAOJIAN_ROADMAP.md)。

## 环境

在独立的 Windows x64 Python 3.11 环境中安装 `onnxruntime-directml==1.24.4`、`paddleocr==3.7.0`、`paddlex==3.7.2` 和开发用 `onnx==1.17.0`。对照用 Paddle CPU 为 `3.2.0`。另建 Python 3.11 转换环境并安装 `paddlepaddle==3.1.1`、`paddle2onnx==2.1.0`、`onnx==1.17.0`、`polygraphy==0.53.6` 和 `onnx-graphsurgeon==0.6.1`。这些版本在 Windows 本机进行验证。转换前安装完整锁定环境。Windows 的 Paddle 3.2.0 与此版转换器存在 DLL 入口不匹配，生产 Paddle 基线保留 3.2.0。

[DirectML 配置](https://onnxruntime.ai/docs/execution-providers/DirectML-ExecutionProvider.html) · [WinML 平台说明](https://onnxruntime.ai/docs/get-started/with-windows.html) · [Paddle2ONNX 兼容性记录](https://github.com/PaddlePaddle/Paddle2ONNX/issues/1615)

## 转换及运行

从仓库根目录启动命令。原 Paddle 模型从标准版 `resources/cpu-models` 读取。目标输出必须是尚不存在的实验目录。

```powershell
$ort = '<独立实验环境>/Scripts/python.exe'
$converter = '<独立转换环境>/Scripts/python.exe'
& $ort -B -m scripts.directml_convert '<原 CPU 模型目录>' models/manifest.json build/ocr-onnx --converter $converter
& $ort -B -m scripts.directml_cli --devices
& $ort -B -m scripts.directml_cli --models build/ocr-onnx --device cpu --profile --output result.json '<合成文档>'
& $ort -B -m scripts.directml_cli --models build/ocr-onnx --device auto --calibration '<合成校准图>' --profile --output result.json '<合成文档>'
```

转换器先核对原始图和权重的 SHA-256，再复制到私有临时目录转换。ONNX 文件保留嵌入式 FP32 权重、原配置和字典，检测高宽和识别宽度支持动态输入。每份产物附有图、配置摘要和算子清单。ONNX 用现有 PaddleOCR/PaddleX 预处理、解码与后处理。设备用当前系统 DXGI LUID 标识，DirectML 调用仍按同次枚举的顺序传入设备索引。预览期将同名、同厂商及同显存大小的逻辑适配器合并用于自动校准。持久化设备设置需要验证跨重启身份。

使用 `--profile` 可记录方向、检测、识别各阶段实际执行的算子数量。DirectML 支持与实际推理分别判断。自动校准先检查文字一致性，再根据三次热推理耗时选择。自动模式的设备故障会让当前文档和之后的文档交给 ONNX CPU，已完成文档保留；手动模式使用显式设备。每份结果都带实际设备标识。

## 精度及速度验证

```powershell
& $ort -B validation/ocr-light-fixtures.py create build/ocr-029-cases | Set-Content -Encoding utf8 build/ocr-029-truth.json
& $ort -B -m validation.directml_probe --device paddle --source '<原 CPU 模型目录>' --cases build/ocr-029-cases --output build/ocr-029-paddle.json
& $ort -B -m validation.directml_probe --device '<DXGI LUID 或 cpu>' --converted build/ocr-onnx --cases build/ocr-029-cases --output build/ocr-029-ort.json
& $ort -B -m validation.directml_compare build/ocr-029-paddle.json build/ocr-029-ort.json build/ocr-029-truth.json build/ocr-029-cases build/ocr-029-delta.json
& $ort -B -m validation.directml_tensors '<原 CPU 模型目录>' build/ocr-onnx models/manifest.json build/ocr-029-tensors.json
```

GPU 对照工具的 `paddle-cuda` 仅连接历史版已验签的隔离基线进程。基线运行时不包含在新原型中。核对结果包括原文字及排序、坐标、置信度差异、固定真值、正式提取器产生的关键字段和状态。样本覆盖图片、透明图、长图、旋转、小字、低对比度、多订单与多页 PDF。计时路径直接运行引擎且不读取 OCR 缓存。

## 冻结原型

`directml_prototype.spec` 可构建本地独立 Windows 原型，入口为 `InvoiceDirectMLPrototype.exe`。在程序同级放置 `ocr-models` 转换产物、`models/manifest.json` 与可选的 `calibration.jpg` 合成校准图片。PyInstaller 使用独立实验解释器。冻结产物无需用户安装 Python、CUDA 或转换工具。此规格给本地实验使用。

```powershell
& $ort -B -m PyInstaller --distpath dist/electron-0.2.9-directml-local --workpath build/directml-freeze directml_prototype.spec
```

## Windows 工作台构建与验证

使用 Python 3.11，在 `build/directml-029/venv` 准备上述运行环境和 requirements-platform.txt 依赖、PyInstaller、openpyxl。将三个转换目录及 conversion.json 放在 `build/directml-029/converted-paddle311`。构建会比对仓库固定的转换清单摘要和各模型摘要。转换工具及旧引擎不随工作台分发。

在空的合成样本目录运行以下步骤。已有样本时跳过生成命令。发布前必须确认校准图来自合成样本。

```powershell
$ort = 'build/directml-029/venv/Scripts/python.exe'
& $ort -B validation/ocr-light-fixtures.py create build/directml-029/cases
npm.cmd ci
./build-electron.ps1
& $ort -B validation/onnx_workbench.py dist/electron/InvoicePlatformSpike-win32-x64/resources build/directml-029/cases
& $ort -B -m validation.onnx_recovery build/directml-029
```

设备接口要求桌面会话授权。GET /api/v1/ocr/devices 返回可用设备、最近推理设备、自动推荐、测速及自检算子统计。POST /api/v1/ocr/benchmark 重新校准。首次自动识别会依次测试 CPU 和硬件设备，随后复用缓存。设备标识优先使用 PCI 地址，缺失时使用 DXGI LUID。旧偏好 gpu:0 映射到自动模式。驱动、硬件、线程数、模型和运行时信息参与缓存校验。

工作台仅包含 ONNX CPU 和 DirectML。旧版本专用组件保留到用户显式选择卸载清理。旧命令行环境保留用于版本对照，打包规格排除旧版运行模块。单独启动校准或扫描需要测试资源目录完整，模型缺失时重新安装测试包。

首轮验收仅覆盖 Windows 11 x64 上的合成材料。正式合并前还需要不同设备、干净系统、窗口操作和原件定位复核。
