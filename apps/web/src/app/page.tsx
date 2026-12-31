"use client";

import Image from "next/image";
import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { QueryClient, QueryClientProvider, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, optional, pages, roleText, ServiceError, short, views,
  type Commit, type Dataset, type Ref, type Profile, type Release, type Scope } from "@/lib/portal";
import { Button, Icon, Modal, Pairs, Status, type IconName } from "./components";
import { Preferences, useDisplay } from "./preferences";
import { Management } from "./members";
import { Overview } from "./overview";
import { Staging } from "./staging";
import { Inspector } from "./inspector";
import { Publication } from "./publication";
import { Verification } from "./verification";
import { Governance } from "./governance";

type Selection = {dataset:string; ref:string; commit:string; view:number;workspace?:string};
const blank: Selection={dataset:"",ref:"",commit:"",view:0};

function current(search:string): Selection {
  const query=new URLSearchParams(search);
  const value=(key:string)=>{
    const id=query.get(key);
    return id&&/^[0-9a-f-]{36}$/.test(id)?id:"";
  };
  const view=Number(query.get("view"));
  return {dataset:value("dataset"),ref:value("ref"),commit:value("commit"),workspace:value("workspace"),
    view:Number.isInteger(view)&&view>=0&&view<views.length?view:0};
}

function Select({title,value,icon,options,onSelect,kind}:{
  title:string;value:string;icon:IconName;options:[string,string][];onSelect:(id:string)=>void;kind:string;
}) {
  const label=options.find(([id])=>id===value)?.[1]||title;
  return <div className={"menu-wrap "+kind+"-wrap"}>
    <label className={kind==="version"?"snapshot-key":"crumb"} title={label}>
      <Icon name={icon} size={17}/>
      <span aria-hidden>{label}</span>
      <select aria-label={title} disabled={!options.length} value={value} onChange={e=>onSelect(e.target.value)}>
        {!options.length&&<option value="">{title}</option>}
        {options.map(([id,label])=><option value={id} key={id}>{label}</option>)}
      </select>
      <Icon name="chevron-down" size={14}/>
    </label>
  </div>;
}

function subscribe(onChange:()=>void) {
  window.addEventListener("popstate",onChange);
  window.addEventListener("mvm-navigation",onChange);
  return ()=>{
    window.removeEventListener("popstate",onChange);
    window.removeEventListener("mvm-navigation",onChange);
  };
}

function writeSelection(value:Selection,replace=false) {
  const query=new URLSearchParams();
  if(value.dataset)query.set("dataset",value.dataset);
  if(value.ref)query.set("ref",value.ref);
  if(value.commit)query.set("commit",value.commit);
  if(value.view)query.set("view",String(value.view));
  if(value.view===1&&value.workspace)query.set("workspace",value.workspace);
  history[replace?"replaceState":"pushState"](null,"",query.size?"/?"+query:"/");
  window.dispatchEvent(new Event("mvm-navigation"));
}

function Portal() {
  const display=useDisplay();
  const cache=useQueryClient();
  const search=useSyncExternalStore<string|null>(subscribe,()=>location.search,()=>null);
  const state=useMemo(()=>current(search??""),[search]);
  const mounted=search!==null;
  const [toast,show]=useState("");
  const [drawer,draw]=useState("");
  const [menu,toggle]=useState(false);
  const [compact,collapse]=useState(false);
  const [nav,showNav]=useState(false);
  const sidebar=useRef<HTMLElement>(null);
  const trigger=useRef<HTMLButtonElement>(null);
  useEffect(()=>{
    if(!nav)return;
    const narrow=window.matchMedia("(max-width:980px)");
    const collapseOnResize=()=>{if(!narrow.matches)showNav(false);};
    const opener=trigger.current;
    sidebar.current?.querySelector<HTMLButtonElement>("nav [aria-current]")?.focus();
    narrow.addEventListener("change",collapseOnResize);
    return ()=>{
      narrow.removeEventListener("change",collapseOnResize);
      if(narrow.matches&&!document.querySelector("dialog[open]"))opener?.focus();
    };
  },[nav]);
  const authFailed=new URLSearchParams(search??"").has("auth");
  const [signedOut,expire]=useState(false);
  const [exiting,busy]=useState(false);

  useEffect(()=>{
    const reset=()=>{expire(true);cache.clear();draw("");};
    const channel=typeof BroadcastChannel==="function"?new BroadcastChannel("mvm-session"):null;
    if(channel)channel.onmessage=reset;
    const escape=(e:KeyboardEvent)=>{
      if(e.key!=="Escape"||document.querySelector("dialog[open]"))return;
      if(sidebar.current?.querySelector(".profile[aria-expanded=true]")){
        toggle(false);
        sidebar.current.querySelector<HTMLButtonElement>(".profile")?.focus();
      }else showNav(false);
    };
    window.addEventListener("mvm-expired",reset);
    window.addEventListener("keydown",escape);
    return ()=>{
      window.removeEventListener("mvm-expired",reset);
      window.removeEventListener("keydown",escape);
      channel?.close();
    };
  },[cache]);
  useEffect(()=>{if(!toast)return;const id=setTimeout(()=>show(""),4000);return ()=>clearTimeout(id);},[toast]);
  useEffect(()=>{document.title="MedProvenance · "+views[state.view][0];},[state.view]);

  const navigate=useCallback((value:Selection)=>{
    writeSelection(value);
    toggle(false);
    showNav(false);
    draw("");
  },[]);

  const me=useQuery({queryKey:["me"],queryFn:({signal})=>api<Profile>("/users/me",{signal}),
    enabled:mounted&&!signedOut,retry:false});
  const who=me.data;
  const datasets=useQuery({queryKey:["datasets",who?.id],enabled:!!who,
    queryFn:({signal})=>pages<Dataset>("/datasets",signal),refetchInterval:30000});
  const dataset=state.dataset?datasets.data?.find(d=>d.id===state.dataset):datasets.data?.[0];
  const base="/datasets/"+dataset?.id;
  const refs=useQuery({queryKey:["refs",who?.id,dataset?.id],enabled:!!dataset,
    queryFn:({signal})=>pages<Ref>(base+"/refs",signal),refetchInterval:30000});
  const branch=state.ref?refs.data?.find(r=>r.id===state.ref):refs.data?.find(r=>r.kind==="MAIN");
  const commits=useQuery({queryKey:["history",who?.id,dataset?.id,branch?.id,branch?.target_commit_id],
    enabled:!!branch,queryFn:({signal})=>pages<Commit>(base+"/commits?ref_id="+branch!.id,signal)});
  const commit=state.commit?commits.data?.find(c=>c.id===state.commit):commits.data?.[0];
  const prefix=base+"/commits/"+commit?.id;
  const record=useQuery({queryKey:["release",who?.id,dataset?.id,commit?.id],enabled:!!commit,
    queryFn:({signal})=>optional<Release>(prefix+"/release",signal),
    refetchInterval:q=>q.state.data && !["RELEASED","FAILED","ABANDONED","RECONCILE_FAILED"].includes(q.state.data.status)?3000:false});

  useEffect(()=>{
    if(!mounted||!dataset||!branch||!commits.isSuccess||state.commit&&!commit)return;
    const pinned={...state,dataset:dataset.id,ref:branch.id,commit:commit?.id??""};
    if(state.dataset!==pinned.dataset||state.ref!==pinned.ref||state.commit!==pinned.commit) writeSelection(pinned,true);
  },[dataset,branch,commit,commits.isSuccess,state,mounted]);

  function refresh(){void cache.invalidateQueries();}
  function go(view:number){navigate({...state,view,workspace:undefined});}
  function pick(c:Commit,r?:Ref,view=state.view){navigate({dataset:c.dataset_id,ref:r?.id||branch?.id||"",commit:c.id,view});}
  const close=()=>draw("");
  const selectDataset=(id:string)=>{if(id!==dataset?.id)navigate({...blank,dataset:id,view:state.view});};
  const selectBranch=(id:string)=>{if(id!==branch?.id)navigate({...state,ref:id,commit:"",workspace:undefined});};

  async function logout(){
    busy(true);
    try{
      const result=await fetch("/auth/logout",{method:"POST",redirect:"error",cache:"no-store"});
      if(result.status!==204)throw new Error();
      cache.clear();
      expire(true);
      if(typeof BroadcastChannel==="function"){
        const channel=new BroadcastChannel("mvm-session");
        channel.postMessage("logout");
        channel.close();
      }
      location.replace("/");
    }catch{
      busy(false);
      show("退出未完成，请检查网络并重试。");
    }
  }

  if(signedOut || me.error instanceof ServiceError && me.error.status===401)
    return <main className="login"><section className="panel"><div className="brand"><Image src="/layers.svg" width={36} height={36} alt=""/>
      <strong>MedProvenance</strong></div><div><h1>医学影像审阅门户</h1>
      <p>使用机构账号登录，查看获授权的数据集和固定快照。</p></div>
      {authFailed&&<Status error={new Error("登录未完成，请检查身份服务或账户授权。")}/>}
      <a className="btn primary" href={"/auth/login?return="+encodeURIComponent(location.pathname+location.search)}><Icon name="lock"/>登录<Icon name="arrow-right"/></a>
      <small><Icon name="shield-check" size={16}/>科研用途 · 非临床诊断</small></section></main>;

  if(!mounted||!who||me.error) return <main className="login"><Status error={me.error} again={me.error?refresh:undefined}>
    正在核对当前身份…</Status></main>;

  const canCreate=["DATA_STEWARD","RESEARCHER"].includes(who.platform_role);
  const selectionError=datasets.error||refs.error||commits.error;
  const unavailable=(state.dataset&&!dataset&&!datasets.isPending)||(state.ref&&!branch&&refs.isSuccess)
    ||(state.commit&&!commit&&commits.isSuccess);
  const scope:Scope|undefined=dataset&&branch&&commit ? {who,dataset,branch,commit,commits:commits.data||[],
    branches:refs.data||[],prefix,release:record.data||null,refresh,go,pick,show,
    review:(workspace:string)=>navigate({...state,view:1,workspace})}:undefined;
  const label=views[state.view][0];
  return <div className={(nav?"show-nav ":"")+(compact?"compact":"")}>
    <a className="skip" inert={nav} href="#page">跳到主要内容</a>
    {nav&&<button className="nav-shade" onClick={()=>showNav(false)} aria-label="关闭导航"/>}
    <aside ref={sidebar} id="navigation" className="sidebar" aria-label="工作空间">
      <div className="brand"><Image src="/layers.svg" width={34} height={34} alt=""/><strong>MedProvenance</strong>
        <Button icon="x" className="icon-btn mobile-only quiet" aria-label="收起导航" onClick={()=>showNav(false)}/></div>
      <nav>{views.map(([name,icon],i)=><button key={name} title={name} aria-label={name}
        aria-current={state.view===i?"page":undefined} onClick={()=>go(i)}><Icon name={icon} size={21}/><span>{name}</span></button>)}</nav>
      <div className="sidebar-bottom">
        <div className="health"><button onClick={()=>draw("health")}><i className={"led "+(selectionError?"warn":"")}/><span>系统状态</span></button>
          <Button className="icon-btn quiet" icon={compact?"layout-sidebar-left-expand":"layout-sidebar-left-collapse"}
            aria-label={compact?"展开导航":"收起导航"} onClick={()=>collapse(!compact)}/></div>
        <button className="profile" title={who.display_name} aria-expanded={menu} aria-label="用户菜单" onClick={()=>toggle(!menu)}>
          <b className="avatar">{who.display_name.slice(0,2).toUpperCase()}</b><span><strong>{who.display_name}</strong>
            <small>{roleText[who.platform_role]}</small></span><Icon name="chevron-up" size={16}/></button>
      </div>
      {menu&&<section className="popover from-profile">
        <button className="menu-line" onClick={()=>{draw("display");toggle(false);}}><Icon name="text-size"/>显示偏好</button>
        <button className="menu-line" onClick={()=>{draw("health");toggle(false);}}><Icon name="user"/>我的身份</button>
        <button className="menu-line" disabled={exiting} onClick={logout}><Icon name="arrow-right"/>退出登录</button>
      </section>}
    </aside>
    <div className="workspace" inert={nav}>
      <header className="topbar">
        <Button ref={trigger} className="quiet icon-btn mobile-only" icon="menu-2" aria-label="打开导航"
          aria-controls="navigation" aria-expanded={nav} onClick={()=>showNav(true)}/>
        <div className="context">
          <Select title="选择数据集" icon="database" kind="dataset" options={(datasets.data??[]).map(d=>[d.id,d.name])}
            value={dataset?.id||""} onSelect={selectDataset}/>
          <Icon name="chevron-right" size={15}/>
          <Select title="选择分支" icon="git-branch" kind="branch" options={(refs.data??[]).map(r=>[r.id,r.name+(r.state==="ARCHIVED"?" · 归档":"")])}
            value={branch?.id||""} onSelect={selectBranch}/>
          <Icon name="chevron-right" size={15}/>
          <Select title="固定快照" icon="lock" kind="version" options={(commits.data??[]).map(r=>[r.id,r.label+" · "+short(r.id)])}
            value={commit?.id||""} onSelect={id=>navigate({...state,commit:id})}/>
        </div>
        <div className="top-actions">
          {dataset&&<Button className="switch-trigger" icon="adjustments-horizontal" onClick={()=>draw("manage")} aria-label="数据集管理"><span>数据集管理</span></Button>}
          <Button icon="refresh" className="quiet icon-btn" aria-label="刷新状态" onClick={refresh}/>
        </div>
      </header>
      <main id="page" className={state.view===2?"viewer-page":undefined} tabIndex={-1} key={[who.id,dataset?.id,branch?.id,commit?.id,state.view].join(":")}>
        {selectionError?<Status error={selectionError} again={refresh}/>:unavailable?
          <section className="panel empty"><h1>快照不可用</h1><p>目标不在当前授权或分支历史中。已停止展示原有资料。</p>
            <Button onClick={()=>navigate(blank)}>重新选择</Button></section>:
          datasets.isPending||dataset&&refs.isPending||branch&&commits.isPending?<Status>正在获取授权数据…</Status>:
          !dataset?<section className="panel empty"><Icon name="database" size={38}/><h1>暂无可访问的数据集</h1>
            <p>{canCreate?"创建数据集后，可通过桌面工作台登记影像。":"需要数据集成员授权才能访问影像和快照。"}</p>
            {canCreate&&<Button icon="folder" className="primary" onClick={()=>draw("new")}>创建数据集</Button>}</section>:
          state.view===0?<Overview items={datasets.data||[]} selected={dataset} scope={scope} select={selectDataset}
            releaseState={record.isError?"error":record.isPending?"pending":"ready"} create={canCreate?()=>draw("new"):undefined} branch={branch} branches={refs.data??[]} chooseRef={selectBranch}/>:
          state.view===1?<Staging dataset={dataset} branches={refs.data??[]} commits={commits.data??[]}
            show={show} start={state.workspace} refresh={refresh}
            onCommit={(id,ref)=>navigate({dataset:dataset.id,ref,commit:id,view:0})}/>:
          !scope?<section className="panel empty"><h1>{label}</h1><p>当前分支尚未提交快照。请在桌面工作台选择变更并提交。</p>
            <Button onClick={()=>go(0)}>数据集总览</Button></section>:
          record.error?<Status error={record.error} again={refresh}/>:record.isPending?<Status>正在核对发布记录…</Status>:
          state.view===2?<Inspector scope={scope}/>:state.view===3?<Publication scope={scope}/>:
          state.view===4?<Verification scope={scope}/>:<Governance scope={scope}/>}
        <p className="boundary"><Icon name="shield-check" size={16}/>核验数据一致性，不保证标注临床真值。</p>
      </main>
    </div>
    {drawer==="display"&&<Preferences display={display} close={close}/>}
    {drawer==="health"&&<Modal title="系统与身份" close={close} actions={<Button onClick={close}>关闭</Button>}>
      <Pairs rows={[["用户 ID",who.id],["平台角色",roleText[who.platform_role]],["数据集访问",datasets.error?"暂不可用":(datasets.data?.length??0)+" 个授权数据集"],
        ["当前状态",selectionError?"查询异常":"身份已验证"]]}/></Modal>}
    {(drawer==="manage"&&dataset||drawer==="new")&&<Management dataset={drawer==="new"?undefined:dataset} who={who} close={close} refresh={refresh}/>}
    <div role="status" aria-live="polite" id="toast" className={toast?"show":""}>{toast}</div>
  </div>;
}

export default function HomePage() {
  const [client]=useState(()=>new QueryClient({defaultOptions:{queries:{retry:false,staleTime:12000,gcTime:30000}}}));
  return <QueryClientProvider client={client}><Portal/></QueryClientProvider>;
}
