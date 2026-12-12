# 订单识别离线对照

使用 Windows Python 3.11。离线工具从未升级的工作区 JSON 读取 detected 作为基线，忽略 overrides，用只读 SQLite 备份重跑字段提取。先冻结原版工作区、引擎指纹和缓存，保留原件。升级后重扫产生的工作区不能代表旧版。模板、模型、缓存和每次运行的全新输出目录都放在仓库外。

## 标注与评测

在项目根目录执行 PowerShell。以下路径均为示例。

```powershell
$py = '.platform-venv\Scripts\python.exe'
$ws = 'D:\order-eval\original.json'
& $py scripts/evaluate_orders.py $ws D:\order-eval\annotation
& $py scripts/evaluate_orders.py $ws D:\order-eval\coverage --coverage
& $py scripts/evaluate_orders.py $ws D:\order-eval\paired --labels D:\order-eval\annotation\labels.json
```

- 在 labels.json 中对照 path 填写 number、amount、purchase、payment，订单号保留前导零，金额使用十进制字符串，时间使用 ISO 日期或日期时间。缺失填 JSON null，无法辨认填 "?"，后者不进分母。不要从预测结果反填标注。
- 同页多单复制该行，每单一行，填写不同订单号。page 从 0 开始，bbox 为原页左上角坐标系的 [左,上,右,下]，未知填 null。位置仅供核对，不作为识别输入。多单无法区分编号时单列待人工核对，不用于逐单对照。
- category 取 normal 或 hard。同一订单跨文件按订单号分组，无号或重复截图用 group 补充分组。固定种子按连通分组数量约 7:3 分配，split.json 保存分配。冻结验收集后勿根据其结果调参。
- report.json 按 dev、test、combined 和常规/疑难分层。correct_rate 分母为可判定标注，包含明确缺失。miss_rate 仅计算应有值，wrong_auto_rate 仅计算自动通过值，confused_rate 统计两种时间互换，cross_rate 统计错配为同图另一订单值的字段。分母为零时返回 null。corrections 是首选值与标注不符的字段数，不等于实际点击数。unassigned 为未配对的预测记录数。
- --coverage 只统计字段有值的文档数及保留模型证据的文档数，不代表正确率。私有 predictions.json、copy.sqlite 和模型缓存含敏感内容，不得提交或上传。

## 本地模型

在仓库外独立环境安装 CUDA 推理依赖，将 [Qwen3-VL-2B-Instruct](https://huggingface.co/Qwen/Qwen3-VL-2B-Instruct) 的 safetensors 和处理器文件放入以固定提交哈希命名的目录。不得原地替换同一版本权重。

```powershell
$vlm = 'D:\order-eval\venv\Scripts\python.exe'
& $vlm -m pip install torch==2.7.1 torchvision==0.22.1 --index-url https://download.pytorch.org/whl/cu126
& $vlm -m pip install transformers==4.57.3 accelerate==1.12.0
$model = 'D:\order-eval\89644892e4d85e24eaac8bacfd4f463576704203'
& $py scripts/evaluate_orders.py $ws D:\order-eval\three --labels D:\order-eval\annotation\labels.json --vlm $vlm $model D:\order-eval\cache
```

仅处理单页 PNG、JPEG、BMP 或 WebP。离线评测只读 OCR 缓存，不启动 OCR。模型在一个 GPU 子进程串行执行，输入缩略图和最多 24 个 OCR 文字块。输出逐字段匹配唯一的 OCR 候选，找不到可靠坐标时只保留原页证据。金额必须有明确实付标签，时间需匹配同类型候选。纵向订单区域只用于复核建议。候选未通过检查时回退，无法恢复 OCR 完全漏掉的内容。不会更改任何工作区或自动确认字段。

performance.json 记录冷启动、推理耗时、PyTorch 保留显存峰值、缓存命中和回退。计时使用空缓存，重复使用同一缓存测试复用。峰值不含其他应用占用。所有报告仅用于离线评估。

scripts/synthetic_orders.py 可生成 10 份合成图片、模拟 OCR 块及 12 笔标注。其基线取决于生成时的源码版本。请用同一份冻结基线比较各轮规则。
