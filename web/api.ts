import {platform} from './platform';
import {requestWithAuth,setCSRF as setPlatformCSRF} from './platform/http';

export async function request<T=any>(path:string,options:RequestInit={}):Promise<T>{
 return requestWithAuth<T>(platform.auth,path,options);
}
export function setCSRF(value:string){setPlatformCSRF(value);}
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
 platform.files.saveBlob(blob,name);
}
