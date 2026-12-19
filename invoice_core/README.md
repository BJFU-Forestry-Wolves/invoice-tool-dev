# 票笺和工作台的共享 Python 接口

从仓库根目录按模块导入。基础模块保留原有类型和调用签名。新增的宿主接口、数据转换、使用示例和兼容约定见 [核心 API v1 与移植指南](PORTABILITY.md)。

| 模块 | 使用场景 | 常用入口 |
| --- | --- | --- |
| `invoice_core.models` | 表示文件、识别页、工作区和报表顺序 | `SourceFile`、`OCRPage`、`Document`、`Workspace`、`SequenceEntry` |
| `invoice_core.files` | 计算文件摘要、生成目标文件名 | `sha256_path`、`render_target_filename` |
| `invoice_core.recognition` | 读取 PDF 文本、归一化 OCR、提取字段和票种 | `read_pdf_text`、`normalize_page`、`classify_and_extract`、`detect_invoice_type` |
| `invoice_core.preview` | 原件预览、问题定位与坐标转换 | `SourceReference`、`SourceRenderer`、`anchors`、`project_box` |
| `invoice_core.reports` | 校验列设置、组织报表、写出工作簿 | `validate_settings`、`business_rows`、`write_business_workbook`、`export_business_report` |

## 从已有识别页获取票种

```python
from invoice_core.recognition import detect_invoice_type

def invoice_label(pages):
    match = detect_invoice_type(pages)
    if match["value"] is None:
        return "待复核"
    return f'{match["value"]}（第 {match["page_index"] + 1} 页）'
```

按传入顺序返回首次匹配。命中时包含票种 `value`、原页索引 `page_index` 和匹配文本 `evidence`。无匹配时只返回 `{"value": None}`。此函数不启动 OCR，也不写回人工字段。旧的 `standalone.business_export._invoice_type` 仅用于兼容。

## 扩展约定

- 票笺的 `studio/reader.py` 和 `studio/library.py` 通过以上模块调用共享逻辑。工作台的 `platform_app` 已迁移模型、摘要、预览和业务报表。各端保留自己的识别引擎、任务调度、权限和持久化逻辑。
- 新增共享能力时，在实现模块中定义公开函数，再由对应模块显式导出。不要在包初始化时加载模型或打开业务库。保持旧调用签名和返回结构，增加合成样本契约测试。
- 共享代码不代表共享工作区。票笺通过本地 worker 调用，工作台通过现有 API 和任务系统调用。导出前由应用确认目标路径和写入权限。
- 运行 `python -m pytest -q tests/test_invoice_core_api.py` 检查契约和导入边界。涉及识别或报表时同时运行 Python 全套测试，并按 [票笺说明](../studio/README.md) 用合成 PDF 验证离线引擎。
