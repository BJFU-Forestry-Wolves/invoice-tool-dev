import {HelpTip} from './HelpTip';
import {useEffect,useRef,useState} from 'react';
import {request} from '../api';
export function Preview({wid,fid,detail,large=false,onClose,focus,onPageChange}:{onPageChange?:(page:number)=>void;focus?:{index:number};wid:string;fid:string;detail:any;large?:boolean;onClose?:()=>void}){
 const [page,setPage]=useState(0),[count,setCount]=useState(1),[anchor,setAnchor]=useState(0),[region,setRegion]=useState(false),[zoom,setZoom]=useState(1),[fit,setFit]=useState('page'),[src,setSrc]=useState(''),[error,setError]=useState('');
 const [box,setBox]=useState({width:400,height:400}),[size,setSize]=useState({width:1000,height:1400});
 const paper=useRef<HTMLDivElement>(null),pan=useRef<any>(null);
 const changePage=(next:number)=>{setPage(next);onPageChange?.(next);};
 useEffect(()=>{changePage(0);setAnchor(0);setZoom(1);},[fid]);
 useEffect(()=>{const node=paper.current;if(!node)return;const observer=new ResizeObserver(([entry])=>setBox({width:entry.contentRect.width-20,height:entry.contentRect.height-20}));observer.observe(node);return()=>observer.disconnect();},[]);
 useEffect(()=>{let active=true,url='';setError('');setSrc('');request<Response>(`/api/v1/workspaces/${wid}/documents/${fid}/preview?page=${page}&anchor=${anchor}&region=${region}`).then(async response=>{
  const blob=await response.blob();if(active){url=URL.createObjectURL(blob);setSrc(url);setCount(+(response.headers.get('X-Page-Count')||1));}
 }).catch(e=>active&&setError(e.message));return()=>{active=false;if(url)URL.revokeObjectURL(url);};},[wid,fid,page,anchor,region,detail.revision]);
 useEffect(()=>{if(!large)return;const escape=(event:KeyboardEvent)=>{if(event.key==='Escape'&&!event.defaultPrevented)onClose?.();};window.addEventListener('keydown',escape);return()=>window.removeEventListener('keydown',escape);},[large,onClose]);
 useEffect(()=>{
  if(!focus)return;
  const a=detail.anchors?.[focus.index];
  setAnchor(focus.index);changePage(a?.page_index||0);setZoom(1);setRegion(Boolean(a?.bbox));
 },[focus]);
 const width=Math.max(40,(fit==='page'?Math.min(box.width,box.height*size.width/size.height):box.width)*zoom);
 return <div className={large?'modal-backdrop':'preview-module'}><section className={large?'large-preview card':'preview-module'}>
 <div className="row preview-controls"><button disabled={!page} onClick={()=>changePage(page-1)}>上一页</button><span>{page+1}/{count}</span><button disabled={page+1>=count} onClick={()=>changePage(page+1)}>下一页</button><button onClick={()=>{setFit('page');setZoom(1);}}>适应页面</button><button onClick={()=>{setFit('width');setZoom(1);}}>适应宽度</button><button onClick={()=>setZoom(z=>Math.max(.1,z/1.25))}>−</button><span>{Math.round(zoom*100)}%</span><button onClick={()=>setZoom(z=>Math.min(10,z*1.25))}>＋</button><button onClick={()=>setRegion(r=>!r)}>{region?'整页':'疑点区域'}</button><HelpTip label="原件显示">翻页浏览原件，可选择适应页面或宽度并调整缩放。疑点区域会放大所选证据的局部。</HelpTip>{onClose&&<button onClick={onClose}>关闭</button>}</div>
 <select aria-label="选择证据" value={anchor} onChange={e=>{const i=+e.target.value;setAnchor(i);changePage(detail.anchors?.[i]?.page_index||0);}}>{detail.anchors?.map((a:any,i:number)=><option key={i} value={i}>{a.status||'字段核对'} · {a.message}</option>)}</select><HelpTip label="选择证据">切换字段证据时，预览会定位到对应页。</HelpTip>
 <div className="preview-paper" ref={paper} onPointerDown={e=>{if(e.button!==0)return;pan.current={x:e.clientX,y:e.clientY,left:e.currentTarget.scrollLeft,top:e.currentTarget.scrollTop};e.currentTarget.setPointerCapture(e.pointerId);}} onPointerMove={e=>{if(pan.current){e.currentTarget.scrollLeft=pan.current.left-e.clientX+pan.current.x;e.currentTarget.scrollTop=pan.current.top-e.clientY+pan.current.y;}}} onPointerUp={()=>{pan.current=null;}} onPointerCancel={()=>{pan.current=null;}}>
 {error?<p className="error">{error}</p>:src?<img alt="票据原件预览" draggable={false} src={src} onLoad={e=>setSize({width:e.currentTarget.naturalWidth,height:e.currentTarget.naturalHeight})} style={{width,height:'auto',flexShrink:0}}/>:<p>正在加载预览…</p>}</div>
 </section></div>;
}
