import {useEffect,useId,useRef,useState,type ReactNode} from 'react';
import {createPortal} from 'react-dom';

export function HelpTip({label,children}:{label:string;children:ReactNode}){
 const id=useId();
 const anchor=useRef<HTMLButtonElement>(null),popup=useRef<HTMLDivElement>(null);
 const timer=useRef<ReturnType<typeof setTimeout>|undefined>(undefined);
 const [visible,setVisible]=useState(false);
 const clear=()=>clearTimeout(timer.current);
 const hide=()=>{clear();setVisible(false);};
 useEffect(()=>clear,[]);
 useEffect(()=>{
  if(!visible)return;
  const position=()=>{
   if(!anchor.current||!popup.current)return;
   const rect=anchor.current.getBoundingClientRect(),tip=popup.current;
   tip.style.left=Math.max(8,Math.min(rect.left,window.innerWidth-tip.offsetWidth-8))+'px';
   tip.style.top=Math.max(8,rect.bottom+8+tip.offsetHeight<=window.innerHeight?
    rect.bottom+8:rect.top-tip.offsetHeight-8)+'px';
  };
  const escape=(event:KeyboardEvent)=>{
   if(event.key==='Escape'){event.preventDefault();hide();}
  };
  position();
  window.addEventListener('resize',position);
  window.addEventListener('scroll',hide,true);
  window.addEventListener('keydown',escape,true);
  return()=>{
   window.removeEventListener('resize',position);
   window.removeEventListener('scroll',hide,true);
   window.removeEventListener('keydown',escape,true);
  };
 },[visible]);
 return <>
  <button ref={anchor} type="button" className="option-help" aria-label={label+'说明'} aria-describedby={visible?id:undefined}
   onPointerEnter={e=>{if(e.pointerType!=='touch'){clear();timer.current=setTimeout(()=>setVisible(true),2000);}}}
   onPointerLeave={hide} onFocus={e=>{if(e.currentTarget.matches(':focus-visible')){clear();setVisible(true);}}}
   onBlur={hide} onClick={()=>{clear();setVisible(value=>!value);}}>?</button>
  {visible&&createPortal(<div id={id} ref={popup} className="option-help-tooltip" role="tooltip">{children}</div>,document.body)}
 </>;
}
