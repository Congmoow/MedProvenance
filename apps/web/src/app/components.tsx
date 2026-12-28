"use client";
import { useEffect, useRef, useState, type ReactNode, type ButtonHTMLAttributes } from "react";
import glyphs from "@/lib/glyphs.json";
import { reason, short } from "@/lib/portal";

export type IconName = keyof typeof glyphs;
export function Icon({name,size=18}:{name:IconName;size?:number}) {
  const filled=name.endsWith("filled");
  return <svg aria-hidden className="icon" width={size} height={size} viewBox="0 0 24 24" fill={filled?"currentColor":"none"}
    stroke={filled?"none":"currentColor"} strokeLinecap="round" strokeLinejoin="round" strokeWidth="1.75">
    {glyphs[name].map((d,i)=><path key={i} d={d}/>)}
  </svg>;
}
type ActionProps=ButtonHTMLAttributes<HTMLButtonElement> & {icon?:IconName};
export function Button({icon,children,className="",type="button",...props}:ActionProps) {
  return <button type={type} className={"btn "+className} {...props}>{icon&&<Icon name={icon}/>}{children}</button>;
}
export function Tag({children,tone="slate",icon}:{children:ReactNode;tone?:string;icon?:IconName}) {
  return <span className={"pill "+tone}>{icon&&<Icon name={icon} size={14}/>}{children}</span>;
}
export function Copy({value,compact=false}:{value:string;compact?:boolean}) {
  const [state,set]=useState("");
  return <button type="button" className="copy" title={value} aria-label={"复制 "+value} onClick={async event=>{
    event.stopPropagation();
    try {await navigator.clipboard.writeText(value);set("已复制");}
    catch {set("请手动复制");window.prompt("复制完整值",value);}
    setTimeout(()=>set(""),1600);
  }}><code>{state||short(value,compact?4:8,compact?4:5)}</code><Icon name="copy" size={14}/></button>;
}
export function Heading({title,description,children,small=false}:{title:ReactNode;description?:ReactNode;children?:ReactNode;small?:boolean}) {
  return <div className={small?"section-head":"page-head"}><div>{small?<h2>{title}</h2>:<h1>{title}</h1>}
    {description&&<p>{description}</p>}</div><div className="actions">{children}</div></div>;
}
export function Status({error,children,again}:{error?:unknown;children?:ReactNode;again?:()=>void}) {
  return <div role={error?"alert":"status"} className={"notice "+(error?"red":"teal")}>
    <Icon name={error?"alert-circle":"info-circle"}/><div>{error?reason(error):children}</div>
    {again&&<Button icon="refresh" onClick={again}>重试</Button>}</div>;
}

export function Modal({title,children,close,actions,styleName=""}:{title:string;children:ReactNode;close:()=>void;
  actions?:ReactNode;styleName?:string}) {
  const ref=useRef<HTMLDialogElement>(null);
  useEffect(()=>{
    const el=ref.current!;
    el.showModal();
    return ()=>el.close();
  },[]);
  return <dialog ref={ref} className={styleName} onCancel={close} aria-label={title}>
    <div className="dialog-head"><h2>{title}</h2>
      <Button className="quiet icon-btn" icon="x" aria-label="关闭" onClick={close}/></div>
    <div className="dialog-body">{children}</div>
    {actions&&<div className="dialog-actions">{actions}</div>}
  </dialog>;
}

export function Pairs({rows}:{rows:[string,ReactNode][]}) {
  return <dl className="pairs">{rows.map(([k,v])=><div key={k}><dt>{k}</dt><dd>{v??"—"}</dd></div>)}</dl>;
}
