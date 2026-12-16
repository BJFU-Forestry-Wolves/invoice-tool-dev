let csrf='';
let connection:Promise<{base:string;token:string}|null>|undefined;
export async function request<T=any>(path:string,options:RequestInit={}):Promise<T>{
 connection??=window.desktop?.connection()??Promise.resolve(null);
 const local=await connection;
 const headers=new Headers(options.headers);
 if(local)headers.set('Authorization','Bearer '+local.token);
 if(csrf)headers.set('X-CSRF-Token',csrf);
 if(options.body&&!(options.body instanceof FormData))headers.set('Content-Type','application/json');
 const response=await fetch(path,{...options,headers,credentials:'same-origin'});
 if(!response.ok){const body=await response.json().catch(()=>({}));const detail=body.detail;throw new Error(response.status===401?'请登录':typeof detail==='object'?`${detail.message||'输入无效'}${detail.diagnostic_id?'（诊断 '+detail.diagnostic_id+'）':''}`:detail||`请求失败 (${response.status})`);}
 if(response.headers.get('Content-Type')?.includes('application/json'))return response.json();
 return response as T;
}
export function setCSRF(value:string){csrf=value;}
export const json=(value:unknown)=>JSON.stringify(value);
export const taskIsActive=(status:string)=>['queued','running','paused','cancelling'].includes(status);
export async function watchTask(id:string,update:(job:any)=>Promise<void>,signal:AbortSignal){
 while(!signal.aborted){
  try{
   const response=await request<Response>(`/api/v1/tasks/${id}/events`,{signal});
   const reader=response.body!.getReader();const decoder=new TextDecoder();let buffer='';
   try{while(!signal.aborted){const chunk=await reader.read();if(chunk.done)break;buffer+=decoder.decode(chunk.value,{stream:true});let end;
    while((end=buffer.indexOf('\n\n'))>=0){const frame=buffer.slice(0,end);buffer=buffer.slice(end+2);const line=frame.split('\n').find(l=>l.startsWith('data: '));if(line){const job=JSON.parse(line.slice(6));await update(job);if(!taskIsActive(job.status))return;}}
   }}finally{await reader.cancel().catch(()=>{});reader.releaseLock();}
  }catch(error){if(signal.aborted)return;if((error as Error).message==='请登录')throw error;}
  await new Promise(resolve=>setTimeout(resolve,1500));
 }
}
export async function download(path:string,name:string){
 const result=await request(path);const blob=result instanceof Response?await result.blob():new Blob([json(result)],{type:'application/json'});
 const url=URL.createObjectURL(blob);const link=document.createElement('a');link.href=url;link.download=name;link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
}
