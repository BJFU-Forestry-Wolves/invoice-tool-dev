const gpuErrors:Record<string,string>={GPU_MISSING:'已选设备不可用',GPU_PROCESS:'推理进程异常',GPU_MEMORY:'显存不足',GPU_SELFTEST:'设备自检失败'};
const stages:Record<string,string>={scan:'扫描文件',verify:'校验原件',model_init:'初始化 OCR 模型',ocr_inference:'正在进行 OCR 推理',ocr_page:'已识别页面',ocr_device:'选择识别设备',ocr_retry:'显存不足，降低批量',ocr_fallback:'显卡不可用，转为 CPU',ocr:'识别文件',rules:'提取字段',save:'保存结果',complete:'已完成'};
export function progressText(progress:any){
 if(!progress?.stage)return '';
 const count=progress.total>0?` ${progress.current||0}/${progress.total}`:progress.files_total?` · 已完成 ${progress.files_done||0}/${progress.files_total} 个文件`:'';
 const actual=progress.actual_device;
 const device=actual==='gpu:0'?(progress.gpu_name||'独显 GPU'):actual==='cpu'?'CPU':actual;
 const stats=progress.cache_hits!=null?` · 缓存 ${progress.cache_hits} / 新识别 ${progress.new_ocr||0}`:'';
 const failures=progress.ocr_failures?` · 识别失败 ${progress.ocr_failures}`:'';
 const retry=progress.gpu_batch?` · GPU 批量 ${progress.gpu_batch}`:'';
 const fallback=progress.gpu_fallback&&progress.stage!=='ocr_fallback'?' · 显卡已回退 CPU':'';
 const reason=progress.gpu_code&&gpuErrors[progress.gpu_code];
 const requested=progress.requested_device?{auto:'自动',cpu:'CPU','gpu:0':'独显'}[String(progress.requested_device) as 'auto'|'cpu'|'gpu:0']:'';
 const timing=progress.avg_page_seconds>0?(' · '+progress.avg_page_seconds.toFixed(1)+' 秒/页 · '+(60/progress.avg_page_seconds).toFixed(1)+' 页/分钟'):'';
 const eta=progress.files_done&&progress.files_total>progress.files_done&&progress.elapsed>0?' · 预计 '+Math.ceil(progress.elapsed*(progress.files_total/progress.files_done-1))+' 秒':'';
 return `${progress.stage==='ocr_retry'&&progress.gpu_code==='GPU_PROCESS'?'正在重启 GPU 工作进程':stages[progress.stage]||progress.stage}${count}${requested?' · 请求 '+requested:''}${device?' · '+device:''}${stats}${failures}${retry}${fallback}${timing}${eta}${reason?' · '+reason:''}`;
}
