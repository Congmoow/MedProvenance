"use client";
import Image from "next/image";
import { useEffect, useRef, useState, type CSSProperties } from "react";
import { useMutation, useQueries, useQuery } from "@tanstack/react-query";
import { api, bytes, date, pages, short, type Dataset, type Scope, type Ref, type Models, type Commit } from "@/lib/portal";
import { Button, Copy, Heading, Icon, Modal, Pairs, Status, Tag } from "./components";

type ReleaseState="pending"|"error"|"ready";

function Card({data,active,choose}:{data:Dataset;active:boolean;choose:()=>void}) {
  const viewer=useQuery({queryKey:["cover",data.id,data.main_commit_id,data.cover_object_id],
    enabled:!!data.cover_object_id&&!!data.main_commit_id,
    queryFn:({signal})=>api<Models["ViewerSource"]>("/datasets/"+data.id+"/commits/"+data.main_commit_id+
      "/objects/"+data.cover_object_id+"/viewer",{signal}),staleTime:90000});
  const released=data.release_status==="RELEASED";
  const [failed,fail]=useState("");
  const image=viewer.isError?undefined:viewer.data?.thumbnail_url;
  const unavailable=viewer.isError||!!image&&image===failed;
  return <button className="dataset panel" aria-pressed={active} onClick={choose} title={data.description||data.name}>
    <span className="preview">
      {image&&!unavailable?<Image unoptimized src={image} onError={()=>fail(image)} fill alt={data.name+" 影像缩略图"}/>:
        <span className="empty-cover"><Icon name={unavailable?"lock-access":data.main_commit_id?"scan":"folder"} size={30}/>
          {unavailable?"暂不可预览":viewer.isLoading?"读取缩略图…":data.main_commit_id?"无可用缩略图":"等待首次提交"}</span>}
      <span className="scan-info"><strong>{viewer.data?.modality||viewer.data?.format||data.data_type}</strong></span>
      {active&&<span className="card-check"><Icon name="circle-check-filled" size={21}/></span>}
    </span>
    <span className="card-body">
      <strong className="dataset-name">{data.name}</strong>
      <span className="counts"><span><Icon name="folder" size={15}/>{data.case_count?.toLocaleString()??"—"} 例</span><i/>
        <span><Icon name="files" size={15}/>{data.entry_count?.toLocaleString()??"—"} 份</span><i/>{data.total_bytes==null?"—":bytes(data.total_bytes)}</span>
      <span className="release-line"><span><Icon name="git-branch" size={15}/>
        {data.main_commit_id?"主分支 · "+(data.head_label||short(data.main_commit_id)):"暂无版本"}
        {data.status==="ARCHIVED"&&" · 已归档"}</span>
        {data.main_commit_id&&<Tag tone={released?"indigo":"slate"} icon={released?"link":"lock"}>
          {released?"已存证":data.release_status||"未上链"}</Tag>}
      </span>
    </span>
  </button>;
}

function Graph({scope,chooseRef}:{scope:Scope;chooseRef:(id:string)=>void}) {
  const container=useRef<HTMLDivElement>(null);
  const branches=[...scope.branches].sort((a,b)=>a.kind.localeCompare(b.kind)||a.created_at.localeCompare(b.created_at));
  const histories=useQueries({queries:branches.map(r=>({
    queryKey:["history",scope.who.id,scope.dataset.id,r.id,r.target_commit_id],
    queryFn:({signal}:{signal:AbortSignal})=>pages<Commit>("/datasets/"+scope.dataset.id+"/commits?ref_id="+r.id,signal),
  }))});
  const rows=branches.map((r,i)=> {
    const history=histories[i].data??[];
    const own=r.kind==="MAIN"?history:history.slice(0,Math.max(0,history.findIndex(x=>x.id===r.fork_commit_id)));
    return {branch:r,nodes:[...own].reverse(),offset:Math.max(0,history.length-own.length)};
  });
  const [links,draw]=useState<{id:string;d:string;color:string}[]>([]);
  const shape=rows.map(r=>r.branch.id+":"+r.nodes.map(c=>c.id).join()).join("|");
  useEffect(()=>{
    const el=container.current;
    if(!el)return;
    const render=()=>{
      const points=new Map<string,{x:number;y:number}>();
      const paths:{id:string;d:string;color:string}[]=[];
      const nodes=el.querySelectorAll<HTMLElement>("[data-commit]");
      const rect=el.getBoundingClientRect();
      nodes.forEach(n=>{
        const b=n.getBoundingClientRect();
        points.set(n.dataset.commit!,{x:b.left+b.width/2-rect.left,y:b.top+b.height/2-rect.top});
      });
      nodes.forEach(n=>{
        const a=points.get(n.dataset.parent||"");
        const b=points.get(n.dataset.commit!)!;
        if(!a)return;
        const turn=(a.x+b.x)/2;
        paths.push({id:n.dataset.commit!,d:"M "+a.x+" "+a.y+" C "+turn+" "+a.y+" "+turn+" "+b.y+" "+b.x+" "+b.y,
          color:getComputedStyle(n).getPropertyValue("--lane")});
      });
      const viewport=el.parentElement;
      const active=el.querySelector<HTMLElement>(".vertex.selected");
      if(viewport&&active) {
        const box=active.getBoundingClientRect();
        const bounds=viewport.getBoundingClientRect();
        if(box.left<bounds.left||box.right>bounds.right)
          viewport.scrollLeft+=box.left-bounds.left-(bounds.width-box.width)/2;
      }
      draw(paths);
    };
    const observer=new ResizeObserver(render);
    observer.observe(el);
    if(el.parentElement)observer.observe(el.parentElement);
    render();
    return ()=>observer.disconnect();
  },[shape,scope.commit.id]);
  if(histories.some(h=>h.isError))return <Status error={histories.find(h=>h.error)?.error}/>;
  const columns=Math.max(3,...rows.map(r=>r.nodes.length+r.offset));
  return <>
    <div className="graph-scroll" tabIndex={0} aria-label="版本血缘图，可水平滚动"><div className="graph" ref={container}
      style={{"--columns":columns,gridTemplateRows:"repeat("+rows.length+", minmax(var(--lane-height, 88px), 1fr))"} as CSSProperties}>
      <svg className="connections" aria-hidden>{links.map(edge=><path key={edge.id} d={edge.d} fill="none" stroke={edge.color} strokeWidth="2"/>)}</svg>
      {rows.map(({branch,nodes,offset},i)=><div key={branch.id} className={"lane "+["primary-lane","seg-lane","val-lane"][i%3]}>
        <div className="lane-name"><Button icon="git-branch" className="ref-label" title={branch.name}
          onClick={()=>chooseRef(branch.id)}>{branch.name}</Button></div>
        {!nodes.length&&<span className="empty-lane">{branch.target_commit_id?"从 "+short(branch.target_commit_id)+" 分出 · 尚无独立提交":"空分支"}</span>}
        {nodes.map((c,j)=>{
          const selected=c.id===scope.commit.id;
          const released=selected?scope.release?.status==="RELEASED":c.has_release===true;
          return <div key={c.id} className={"vertex "+(selected?"selected":"")} style={{gridColumn:offset+j+2}}>
            <button className="node" aria-label={"选择 "+c.label+" · "+c.message} aria-pressed={selected} title={c.message}
              onClick={()=>scope.pick(c,branch)}>
              <span data-commit={c.id} data-parent={c.parent_commit_id||""}
                className={"node-badge "+(released?"RELEASED":c.restored_from_commit_id?"RESTORED":"")}>
                {released?<Icon name="check" size={12}/>:c.restored_from_commit_id?<Icon name="restore" size={12}/>:null}
              </span>
              <span className="node-tag">{c.label}</span>
              <span className="byline" title={c.creator_display_name||c.created_by}>{c.creator_display_name||short(c.created_by,3,3)}</span>
            </button><Copy value={c.id} compact/>
          </div>;
        })}
      </div>)}
    </div></div>
    <div className="legend"><span><i className="key-picked"/>选中快照</span><span><i className="key-commit"/>已冻结</span>
      <span><Icon name="circle-check" size={15}/>已存证</span><span><Icon name="restore" size={15}/>恢复版本</span></div>
  </>;
}

function Snapshot({scope,releaseState}:{scope:Scope;releaseState:ReleaseState}) {
  const {commit,branch,release,show,refresh,go}=scope;
  const [dialog,open]=useState("");
  const [name,setName]=useState("");
  const canEdit=scope.dataset.status==="ACTIVE" && branch.state==="ACTIVE" && scope.who.platform_role!=="REVIEWER"
    && ["OWNER","EDITOR"].includes(scope.dataset.membership_role||"");
  const write=useMutation({
    mutationFn:async()=>{
      if(dialog==="branch")return await api<Ref>("/datasets/"+scope.dataset.id+"/branches",{body:{
        source_ref_id:branch.id,base_commit_id:commit.id,name,purpose:"科研协作",
        expected_source_head:branch.target_commit_id,expected_source_lock_version:branch.lock_version}});
      return await api<Models["Workspace"]>(scope.prefix+"/restore",{body:{target_ref_id:branch.id,
        expected_ref_target:branch.target_commit_id,expected_ref_lock_version:branch.lock_version}});
    },
    onSuccess:row=>{show(dialog==="branch"?"工作分支已创建":"恢复工作区已创建，等待提交");open("");refresh();
      if("owner_id" in row)scope.review(row.id);}
  });
  function start(which:string) {write.reset();open(which);}
  return <aside className="panel snapshot">
    <Heading small title={<>快照详情 <span className="version-label">{commit.label}</span></>}>
      {releaseState==="pending"?<Tag icon="clock">读取中</Tag>:releaseState==="error"?
        <Button className="link small" icon="refresh" onClick={refresh}>重试发布查询</Button>:release?.status==="RELEASED"?<Tag tone="indigo" icon="link">RELEASED</Tag>:<Tag icon="lock">COMMITTED</Tag>}
    </Heading>
    <Pairs rows={[
      ["Commit",<Copy key="c" value={commit.id}/>],["分支 Ref",<code key="r">{branch.name}</code>],
      ["父版本",commit.parent_commit_id?<Copy key="p" value={commit.parent_commit_id}/>:"初始提交"],
      ...(commit.restored_from_commit_id?[["恢复来源",<Copy key="o" value={commit.restored_from_commit_id}/>] as [string,React.ReactNode]]:[]),
      ["提交者",<span key="u" className="author"><b>{commit.creator_display_name||short(commit.created_by)}</b>
        <time>{date(commit.authored_at)}</time></span>],["变更摘要",commit.message||"无说明"]
    ]}/>
    <Pairs rows={[
      ["Manifest v4",<Copy key="m" value={commit.manifest_digest}/>],
      ["CaseShard v1",(commit.case_shard_count??0).toLocaleString()+" 个病例分片"],
      ["Merkle v2",<Copy key="hash" value={commit.merkle_root}/>]
    ]}/>
    <div className="snapshot-links">
      <Button icon="file-description" className="link small" onClick={()=>start("manifest")}>清单详情</Button>
      {canEdit&&<Button icon="restore" className="link small" onClick={()=>start("restore")}>恢复版本</Button>}
      <Button icon="shield-check" className="link small" disabled={releaseState!=="ready"} onClick={()=>go(release?.status==="RELEASED"?4:3)}>
        {releaseState!=="ready"?"发布状态":release?.status==="RELEASED"?"前往核验":"发布存证"}</Button>
    </div>
    {canEdit&&<Button icon="git-fork" className="link small new-ref" onClick={()=>start("branch")}>从此快照创建分支</Button>}
    {dialog==="manifest"&&<Manifest scope={scope} close={()=>open("")}/>}
    {(dialog==="restore"||dialog==="branch")&&<Modal title={dialog==="branch"?"创建工作分支":"创建恢复工作区"} close={()=>open("")}
      actions={<><Button onClick={()=>open("")}>取消</Button><Button className="primary" disabled={write.isPending||dialog==="branch"&&!name.trim()}
        onClick={()=>write.mutate()}>{dialog==="branch"?"创建分支":"创建工作区"}</Button></>}>
      <Pairs rows={[["来源版本",commit.label+" · "+short(commit.id)],["目标分支",branch.name],
        ["当前头",branch.target_commit_id&&short(branch.target_commit_id)]]}/>
      {dialog==="branch"?<label className="field">分支名称<input value={name} maxLength={128} onChange={e=>setName(e.target.value)}/></label>:
        <Status>将按当前分支头生成恢复工作区。原有提交和发布记录都保留。</Status>}
      {write.error&&<Status error={write.error}/>}
    </Modal>}
  </aside>;
}

function Manifest({scope,close}:{scope:Scope;close:()=>void}) {
  const [cursor,set]=useState("");
  const data=useQuery({queryKey:["members",scope.commit.id,cursor],queryFn:({signal})=>
    api<Models["ObjectPage"]>(scope.prefix+"/objects?limit=50"+(cursor?"&cursor="+encodeURIComponent(cursor):""),{signal})});
  return <Modal title={scope.commit.label+" · 清单详情"} close={close} styleName="large" actions={<>
    <Button disabled={!cursor} onClick={()=>set("")}>首页</Button>
    <Button disabled={!data.data?.next_cursor} onClick={()=>set(data.data!.next_cursor!)}>下一页</Button></>}>
    {data.error?<Status error={data.error}/>:!data.data?<Status>正在读取清单…</Status>:<div className="table-scroll">
      <table><thead><tr><th>相对路径</th><th>角色</th><th>大小</th><th>摘要</th></tr></thead>
      <tbody>{data.data.items.map(x=><tr key={x.object_id}><td>{x.relative_path}</td><td>{x.role}</td>
        <td>{bytes(x.size_bytes)}</td><td><Copy value={x.sha256}/></td></tr>)}</tbody></table></div>}
  </Modal>;
}

export function Overview({items,selected,scope,select,create,branches,chooseRef,releaseState}:{
  releaseState:ReleaseState;
  items:Dataset[];selected:Dataset;scope?:Scope;select:(id:string)=>void;create?:(()=>void);branch?:Ref;branches:Ref[];chooseRef:(id:string)=>void;
}) {
  const [list,setList]=useState(false);
  const [wide,expand]=useState(false);
  return <>
    <Heading title="数据集总览">
      {create&&<Button className="quiet small" icon="folder" onClick={create}>新建数据集</Button>}
      <Button icon="git-branch" disabled={!scope||scope.commits.length<2} onClick={()=>scope?.go(2)}>版本对比</Button>
      <Button icon="scan-eye" className="primary" disabled={!scope} onClick={()=>scope?.go(2)}>影像检视</Button>
    </Heading>
    <section className="dataset-grid" data-count={items.length} aria-label="授权数据集">{items.map(d=>
      <Card data={d} key={d.id} active={d.id===selected.id} choose={()=>select(d.id)}/>)}</section>
    {!scope?<section className="panel empty"><h2>该分支尚无版本</h2>
      <p>在桌面工作台导入影像，暂存并提交后即可查看血缘。</p></section>:
      <div className={"lineage-wrap"+(wide?" wide":"")}>
        <section className="panel lineage">
          <Heading small title={<>版本血缘 <span className="subtitle-id">{selected.name}</span></>}
            description={"单父版本 · 1 条主线 / "+branches.filter(b=>b.kind==="WORK").length+" 条工作分支"}>
            <Button icon={list?"git-branch":"list"} className="icon-btn" aria-label={list?"显示血缘图":"显示版本列表"} onClick={()=>setList(!list)}/>
            <Button icon={wide?"minimize":"maximize"} className="icon-btn" aria-label={wide?"恢复布局":"展开血缘图"} onClick={()=>expand(!wide)}/>
          </Heading>
          {list?<div className="history-list table-scroll"><table><thead><tr><th>版本</th><th>提交者</th><th>提交说明</th></tr></thead>
            <tbody>{scope.commits.map(c=><tr key={c.id} className={c.id===scope.commit.id?"chosen":""}>
              <td><Button className="link" onClick={()=>scope.pick(c)}>{c.label} · {short(c.id)}</Button></td>
              <td>{c.creator_display_name||short(c.created_by)}</td><td>{c.message}</td></tr>)}</tbody></table></div>:
            <Graph scope={scope} chooseRef={chooseRef}/>}
        </section>
        {!wide&&<Snapshot scope={scope} releaseState={releaseState}/>}
      </div>}
  </>;
}
