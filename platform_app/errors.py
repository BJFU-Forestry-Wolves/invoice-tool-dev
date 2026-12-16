"""Actionable, bounded diagnostics without publishing paths or OCR payloads."""
import json
import uuid


def process_diagnostic(settings, returncode, progress, closing=False):
    identity = uuid.uuid4().hex
    exit_code = f"0x{(returncode or 0) & 0xffffffff:08X}"
    code = 'TASK_CLOSED' if closing else 'WORKER_EXITED'
    message = ('窗口关闭，识别任务已中断；重新打开后可再次扫描。' if closing else
               f'识别子进程提前退出（{exit_code}），结果未保存。请重试；再次失败时提供诊断编号。')
    settings.initialize()
    data = {'id': identity, 'code': code, 'exit_code': exit_code,
            'stage': progress.get('stage'), 'elapsed': progress.get('elapsed')}
    (settings.root/'logs'/('diagnostic-'+identity+'.json')).write_text(json.dumps(data), encoding='utf-8')
    return {'code': code, 'message': message, 'diagnostic_id': identity}


def gpu_pause_reason(fault):
    reasons = {
        "GPU_MISSING": "独显组件尚未就绪。请在「识别与加速」安装或修复后重试。",
        "GPU_MEMORY": "显存不足。请关闭占用显存的程序后重试。",
        "GPU_PROCESS": "独显推理进程未能恢复。请重新检测或修复组件后重试。",
        "GPU_SELFTEST": "独显运行环境初始化失败。请重新检测或修复组件后重试。",
    }
    code = fault.code if fault.code in reasons else "GPU_SELFTEST"
    return {"code": code, "message": reasons[code]}


def diagnostic(error,settings):
    from order_date.model_manager import ModelDownloadError
    from order_date.ocr_engine import OCRModelError
    from order_date.ocr_runtime import GPUFault
    identity=uuid.uuid4().hex
    message=str(error)
    # Only known domain validation messages are returned; never arbitrary exception text.
    known=("金额", "支付时间格式", "修改交易参考时间", "交易时间类型", "文档类型变更", "未知文档类型",
           "缺少可复用的OCR", "来源已变化", "包含来源无效", "请至少选择", "业务组必须", "附件已属于",
           "同一发票号码", "项目和订单号", "识别、复核或来源", "无效或重复的整理目标", "至少选择一种报告", "导出列不能为空", "无效的附件类型布局", "结果路径过长", "输出目录不能位于输入目录")
    if isinstance(error,ModelDownloadError):
        code="MODEL_DOWNLOAD_FAILED"; public="模型获取失败，请检查所选来源和网络后重试；已有模型未被替换。"
        if 'certificate' in message.lower():
            code='MODEL_CERTIFICATE_ERROR';public='下载源的 TLS 证书校验失败，请检查网络和证书信任设置后重试。'
        elif '404' in message:
            code='MODEL_SOURCE_NOT_FOUND';public='所选来源没有找到对应版本的模型包，请更换来源或检查发布配置。'
        elif 'SHA-256' in message:
            code='MODEL_CHECKSUM_FAILED';public='模型包完整性校验失败，已拒绝安装，请重新获取；已有模型保持不变。'
        elif '空间' in message:
            code='MODEL_DISK_FULL';public='模型目录所在磁盘空间不足，请释放空间后重试。'
    elif isinstance(error,GPUFault):
        code='DEVICE_UNAVAILABLE';public='独显运行环境不可用，请选择 CPU 或配置本版本独立 GPU 环境后重试。'
    elif isinstance(error,OCRModelError):
        code="MODELS_NOT_READY"; public="模型缺失或校验失败，请在共享 OCR 模型区域重新校验或获取模型。"
    elif isinstance(error,ValueError) and message.startswith(known):
        code="VALIDATION_FAILED";public=message[:220]
    else:
        code="TASK_FAILED";public="操作失败，请根据诊断编号查看本机日志；可以修正输入后重试。"
    settings.initialize()
    # Keep the exception class and call stack, but exclude message, locals and source lines.
    import traceback
    frames=[{"module":f.filename.replace('\\','/').split('/')[-1],"line":f.lineno,"function":f.name}
            for f in traceback.extract_tb(error.__traceback__)]
    (settings.root/'logs'/('diagnostic-'+identity+'.json')).write_text(
        json.dumps({"id":identity,"class":type(error).__name__,"code":code,"frames":frames},ensure_ascii=False),encoding='utf-8')
    return {"code":code,"message":public,"diagnostic_id":identity}
