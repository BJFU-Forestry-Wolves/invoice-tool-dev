const stages:Record<string,string>={scan:'扫描文件',verify:'校验原件',model_init:'初始化 OCR 模型',ocr_inference:'正在进行 OCR 推理',ocr_page:'已识别页面',ocr_device:'选择识别设备',ocr:'识别文件',rules:'提取字段',save:'保存结果',complete:'已完成'};
export function progressText(progress:any){
 if(!progress?.stage)return '';
 const count=progress.total>0?` ${progress.current||0}/${progress.total}`:progress.files_total?` · 已完成 ${progress.files_done||0}/${progress.files_total} 个文件`:'';
 const device=progress.actual_device?` · ${progress.actual_device==='cpu'?'CPU':progress.actual_device}`:'';
 return `${stages[progress.stage]||progress.stage}${count}${device}`;
}
