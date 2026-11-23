const stages:Record<string,string>={scan:'扫描文件',verify:'校验原件',model_init:'初始化 OCR 模型',ocr_inference:'正在进行 OCR 推理',ocr_page:'已识别页面',ocr_device:'选择识别设备',ocr_retry:'显存不足，降低批量',ocr_fallback:'独显不可用，转为 CPU',ocr:'识别文件',rules:'提取字段',save:'保存结果',complete:'已完成'};
export function progressText(progress:any){
 if(!progress?.stage)return '';
 const count=progress.total>0?` ${progress.current||0}/${progress.total}`:progress.files_total?` · 已完成 ${progress.files_done||0}/${progress.files_total} 个文件`:'';
 const actual=progress.actual_device;
 const device=actual==='gpu:0'?(progress.gpu_name||'独显 GPU'):actual==='cpu'?'CPU':actual;
 const stats=progress.cache_hits!=null?` · 缓存 ${progress.cache_hits} / 新识别 ${progress.new_ocr||0}`:'';
 const failures=progress.ocr_failures?` · 识别失败 ${progress.ocr_failures}`:'';
 const retry=progress.gpu_batch?` · GPU 批量 ${progress.gpu_batch}`:'';
 const fallback=progress.gpu_fallback&&progress.stage!=='ocr_fallback'?' · 独显已回退 CPU':'';
 return `${stages[progress.stage]||progress.stage}${count}${device?' · '+device:''}${stats}${failures}${retry}${fallback}`;
}
