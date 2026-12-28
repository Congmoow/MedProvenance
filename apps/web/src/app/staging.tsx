"use client";
import { useEffect,useRef,useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, pages, short, waitFor,type Dataset, type Models } from "@/lib/portal";
import { Button, Copy, Heading, Icon, Modal, Pairs,Status, Tag } from "./components";

export function Staging({dataset,show,start,refresh,onCommit}:{dataset:Dataset;show:(message:string)=>void;
  start?:string;refresh:()=>void;onCommit:(id:string,ref:string)=>void}) {
  const cache=useQueryClient();
  const [workspace,set]=useState(start??"");
  const [lookup,find]=useState("");
  const [actor,byActor]=useState("全部");
  const [layer,byLayer]=useState("全部");
  const [checked,check]=useState<string[]>([]);
  const [expanded,expand]=useState(false);
  const [posting,dialog]=useState(false);
  const [message,describe]=useState("");
  const pending=useRef<{digest:string;message:string;key:string}|null>(null);
  const active=useRef<AbortController|null>(null);
  useEffect(()=>()=>active.current?.abort(),[]);
  const records=useQuery({queryKey:["workspaces",dataset.id],
    queryFn:({signal})=>pages<Models["Workspace"]>("/datasets/"+dataset.id+"/workspaces",signal)});
  const selected=workspace||records.data?.[0]?.id;
  const path="/workspaces/"+selected;
  const review=useQuery({queryKey:["preview",dataset.id,selected],enabled:!!selected,
    queryFn:async({signal})=>{
      const w=await api<Models["Workspace"]>(path,{signal});
      if(w.dataset_id!==dataset.id)throw new Error("工作区不属于当前数据集。");
      const [changes,stage,preview]=await Promise.all([
        pages<Models["WorkspaceChange"]>(path+"/changes",signal),
        api<Models["StagingIndex"]>(path+"/staging",{signal}),
        api<Models["StagingPreview"]>(path+"/staging/preview",{signal}),
      ]);
      if(w.lock_version!==stage.workspace_lock_version || preview.workspace_lock_version!==w.lock_version ||
          preview.staging_digest!==stage.staging_digest)throw new Error("工作区已变化，请刷新后复核。");
      return {w,changes,stage,preview};
    }});
  const data=review.data;
  const matched=(data?.changes||[]).filter(item=>(layer==="全部"||item.source_layer===layer)&&(actor==="全部"||actor===item.actor_kind));
  const ids=matched.filter(item=>checked.includes(item.object_id)).map(item=>item.object_id);
  const summary=data?.preview.semantic_triage;
  const current=new Map((data?.stage.items||[]).map(item=>[item.object_id,item]));
  const selectedFromServer=records.data?.some(x=>x.id===selected);
  const canSubmit=selectedFromServer&&data?.w.status==="OPEN"&&dataset.status==="ACTIVE";
  const canWrite=canSubmit&&!data?.w.restored_from_commit_id;
  const commit=useMutation({mutationFn:async()=>{
    if(!data||!data.preview.valid||!canSubmit)throw new Error("工作区暂时不能提交。");
    const digest=data.stage.staging_digest;
    if(!pending.current||pending.current.digest!==digest||pending.current.message!==message)
      pending.current={digest,message,key:crypto.randomUUID()};
    const controller=new AbortController();
    active.current=controller;
    const job=await api<Models["CommitRequest"]>(path+"/commit",{key:pending.current.key,signal:controller.signal,
      body:{expected_workspace_lock_version:data.w.lock_version,message}});
    const saved=await waitFor<Models["CommitRequest"]>(job.poll_url,["PENDING","PREPARING","READY"],controller.signal);
    if(saved.status!=="COMMITTED"||!saved.commit_id){
      pending.current=null;
      throw new Error("提交未完成 · "+(saved.error_code??saved.status));
    }
    return {id:saved.commit_id,ref:saved.target_ref_id};
  },onSuccess:async({id,ref})=>{
    show("新快照已生成。");
    await cache.invalidateQueries({queryKey:["refs"]});
    refresh();onCommit(id,ref);
  }});
  const update=useMutation({
    mutationFn:async(action:"stage"|"undo"|"layer"|"close")=>{
      if (!data)throw new Error("未选中工作区。");
      let lock=data.w.lock_version;
      if(action==="close")return api(path+"/close",{body:{expected_workspace_lock_version:lock}});
      if(action==="layer")return api(path+"/staging",{body:{expected_workspace_lock_version:lock,source_layers:[layer]}});
      for(let i=0;i<ids.length;i+=1000){
        const staged=await api<Models["StagingIndex"]>(path+(action==="stage"?"/staging":"/staging:unstage-batch"),{
          body:{expected_workspace_lock_version:lock,object_ids:ids.slice(i,i+1000)}});
        lock=staged.workspace_lock_version;
      }
    },onSuccess:()=>{check([]);show("工作区已更新。");void cache.invalidateQueries({queryKey:["preview",dataset.id]});
      void records.refetch();}});
  function switchTo(id:string){set(id);check([]);byActor("全部");byLayer("全部");}
  return <>
    <Heading title="暂存审阅" description={dataset.name+" · 工作区变更"}>
      <select aria-label="选择工作区" value={selected||""} onChange={e=>switchTo(e.target.value)}>
        {!records.data?.length&&<option value="">无可编辑工作区</option>}
        {records.data?.map(w=><option value={w.id} key={w.id}>{short(w.id)} · 修订 {w.lock_version}</option>)}
      </select>
      <Button icon="refresh" onClick={()=>{void records.refetch();if(selected)void review.refetch();}}>刷新</Button>
    </Heading>
    <form className="panel controls" onSubmit={e=>{e.preventDefault();switchTo(lookup.trim());}}>
      <input placeholder="输入需要审阅的工作区 ID" aria-label="工作区 ID" value={lookup} onChange={e=>find(e.target.value)}/>
      <Button type="submit" disabled={!/^[0-9a-f-]{36}$/.test(lookup)}>打开工作区</Button>
    </form>
    {records.error||review.error?<Status error={records.error||review.error}/>:!selected?
      <Status>{records.isLoading?"正在读取工作区…":"暂无工作区。可从桌面工作台登记影像，或输入他人共享的工作区 ID。"}</Status>:
      !data?<Status>正在核对工作区修订和暂存摘要…</Status>:<>
        <section className="panel allocation"><div className="allocation-line">
          <span>全部变更 <b>{data.changes.length.toLocaleString()}</b></span>
          <span>暂存 <b>{data.preview.selected_object_count}</b></span>
          <span>预计成员 <b>{data.preview.result_entry_count.toLocaleString()}</b></span>
          <span>工作区 <Copy value={data.w.id}/></span>
        </div><p>筛选只影响下方列表。暂存中的内容固定在选择时的修订。</p></section>
        {data.preview.conflicts.map((issue,i)=><div className="notice red" key={i}><Icon name="alert-circle"/><div>
          <strong>{issue.code}</strong><p>{issue.message}</p></div></div>)}
        {summary?.anomaly_buckets.map(bucket=><div className={"panel anomaly issue "+(bucket.severity==="BLOCKING"?"red":"amber")} key={bucket.category+bucket.severity}>
          <Icon name="shield-exclamation"/><strong>{bucket.category}</strong> · {bucket.count} 项
          <span>{bucket.severity==="BLOCKING"?"阻断":"需复核"}</span></div>)}
        <section className="panel filters">
          <div><b>来源</b><div className="segments">{["全部","HUMAN","QC_WORKER","AI_AGENT"].map(a=>
            <Button key={a} aria-pressed={actor===a} onClick={()=>{byActor(a);check([]);}}>{a}</Button>)}</div></div>
          <div><b>逻辑层</b><select aria-label="逻辑层" value={layer} onChange={e=>{byLayer(e.target.value);check([]);}}>
            {["全部",...new Set(data.changes.map(c=>c.source_layer??"default"))].map(l=><option key={l}>{l}</option>)}
          </select>{canWrite&&layer!=="全部"&&actor==="全部"&&<Button onClick={()=>update.mutate("layer")}>暂存整层</Button>}</div>
        </section>
        <section className="panel">
          <Heading small title={"变更明细 · "+matched.length.toLocaleString()}
            description={summary?summary.subject_count+" 例 · 自动通过 "+summary.auto_clean_count+" 份，待复核 "+summary.review_required_count+" 份":undefined}>
            <Button icon={expanded?"chevron-up":"chevron-down"} aria-expanded={expanded} onClick={()=>expand(!expanded)}>
              {expanded?"折叠":"展开明细"}</Button>
            {canWrite&&<Button onClick={()=>check(ids.length===matched.length?[]:matched.map(x=>x.object_id))}>
              {ids.length&&ids.length===matched.length?"取消选择":"选择本组"}</Button>}
          </Heading>
          {expanded&&<div className="table-scroll bounded"><table><thead><tr><th>对象</th><th>变化</th><th>来源层</th><th>状态</th></tr></thead>
            <tbody>{matched.map(item=>{
              const file=item.after_state||item.before_state;
              const staged=current.get(item.object_id);
              return <tr key={item.id}><td><label className="row"><input type="checkbox" disabled={!canWrite}
                checked={checked.includes(item.object_id)} onChange={e=>check(e.target.checked?[...checked,item.object_id]:checked.filter(id=>id!==item.object_id))}/>
                {file?.relative_path}</label></td><td><Tag tone={item.change_type==="DELETED"?"red":"teal"}>{item.change_type}</Tag></td>
                <td>{item.source_layer}<small> · {item.actor_kind}</small></td>
                <td>{!staged?"未暂存":staged.source_change_revision===item.change_revision?"已暂存":"暂存后已修改"}</td></tr>;
            })}</tbody></table></div>}
        </section>
        <div className="panel controls"><Tag tone={data.preview.valid?"green":"red"}>{data.preview.valid?"预览通过":"暂不可提交"}</Tag>
          <Copy value={data.stage.staging_digest}/>
          {canWrite?<div className="actions"><Button disabled={!ids.length||update.isPending} onClick={()=>update.mutate("undo")}>取消暂存</Button>
            <Button icon="check" disabled={!ids.length||update.isPending} onClick={()=>update.mutate("stage")}>暂存所选 ({ids.length})</Button></div>:!canSubmit&&<Tag>只读审阅</Tag>}
          {canSubmit&&<Button className="primary" icon="git-commit" disabled={!data.preview.valid||update.isPending||commit.isPending}
            onClick={()=>{commit.reset();dialog(true);}}>提交暂存内容</Button>}</div>
        {posting&&<Modal title="复核新版本" close={()=>{if(!commit.isPending)dialog(false);}} actions={<>
          <Button disabled={commit.isPending} onClick={()=>dialog(false)}>返回</Button>
          <Button className="primary" disabled={commit.isPending||!message.trim()} onClick={()=>commit.mutate()}>
            {commit.isPending?"提交中…":"确认提交"}</Button></>}>
          <Pairs rows={[["目标分支 ID",<Copy key="ref" value={data.w.target_ref_id}/>],["冻结修订",data.w.lock_version],
            ["已选对象",data.preview.selected_object_count],["删除对象",data.preview.deleted],["新版本成员",data.preview.result_entry_count]]}/>
          <label className="field">提交说明<textarea value={message} readOnly={commit.isPending} onChange={e=>describe(e.target.value)}/></label>
          {commit.error&&<Status error={commit.error} again={refresh}/>}
        </Modal>}
        {update.error&&<Status error={update.error} again={()=>void review.refetch()}/>}
      </>}
  </>;
}
