import {useState,useEffect} from 'react';
import {request} from '../api';
import {platform} from '../platform';
import {Preview} from './Preview';
export function PreviewWindow(){
 const params=new URLSearchParams(location.search),wid=params.get('preview'),fid=params.get('file');
 const [detail,setDetail]=useState<any>(null),[error,setError]=useState('');
 useEffect(()=>{if(!wid||!fid)return;request(`/api/v1/workspaces/${wid}/documents/${fid}`).then(setDetail).catch(e=>setError(e.message));},[wid,fid]);
 useEffect(()=>{const close=(e:KeyboardEvent)=>{if(e.key==='Escape'&&!e.defaultPrevented)platform.windows.closeWindow();};window.addEventListener('keydown',close);return()=>window.removeEventListener('keydown',close);},[]);
 return <main className="workbench preview-window"><div className="command-bar preview-command"><h2>原件大图</h2><span className="spacer"/><button onClick={()=>platform.windows.closeWindow()}>关闭</button></div>{!wid||!fid?<p className="error">缺少要预览的附件</p>:error?<p className="error">{error}</p>:detail?<Preview wid={wid} fid={fid} detail={detail}/>:<p>正在加载原件…</p>}</main>;
}
