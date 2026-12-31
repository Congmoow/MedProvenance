"use client";

import { useState, type CSSProperties } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { api, pages, short, type Models, type Scope } from "@/lib/portal";
import { Button, Copy, Heading, Icon, Modal, Pairs, Status, Tag } from "./components";
import { Ledger, OpenVersion, Register, SplitCheck } from "./ledger";

type Impact=Models["SubjectBlastRadius"];
type Removal=Models["RedactionWorkspaceRequest"];
const reasons={ETHICS_WITHDRAWAL:"伦理撤回",PHI_CONTAMINATION:"身份信息风险",CORRUPTED_ANNOTATION:"标注损坏",OTHER:"其他"};

async function trace(path:string,signal:AbortSignal){
  const result=await api<Impact>(path+"?limit=200",{signal});
  let next=result.next_cursor;
  while(next) {
    const batch:Impact=await api<Impact>(path+"?limit=200&cursor="+encodeURIComponent(next),{signal});
    if(result.subject_id!==batch.subject_id)throw new Error("病例范围发生变化。");
    result.affected_commits.push(...batch.affected_commits);
    result.affected_refs.push(...batch.affected_refs);
    result.affected_experiments.push(...batch.affected_experiments);
    next=batch.next_cursor;
  }
  return result;
}

function ImpactMap({scope:s,impact:i,inspect}:{scope:Scope;impact:Impact;inspect:(id:string)=>void}) {
  const [selected,view]=useState("");
  const heads=i.affected_refs.filter(r=>r.head_contains_subject);
  const row=i.affected_commits.find(c=>c.commit_id===selected);
  const picked=s.branches.filter(r=>r.target_commit_id===selected);
  const trials=i.affected_experiments.filter(e=>e.dataset_commit_id===selected);
  if(!i.affected_commits.length)return <div className="blast-note">该病例未进入任何提交快照。</div>;
  return <>
    <div className="impact-scroll" tabIndex={0} aria-label="病例引用关系，可水平滚动">
      <div className="impact-map" style={{"--row-count":i.affected_commits.length} as CSSProperties}>
        <h3>撤回对象</h3>
        <h3><Icon name="git-commit"/>历史快照<Tag>{i.affected_commits.length}</Tag></h3>
        <h3><Icon name="git-branch"/>分支头<Tag tone="teal">{heads.length}</Tag></h3>
        <h3><Icon name="cube"/>链上存证<Tag tone="indigo">{i.affected_commits.filter(c=>c.released).length}</Tag></h3>
        <h3><Icon name="flask"/>实验输入<Tag tone="amber">{i.affected_experiments.length}</Tag></h3>
        <div className="impact-start"><Icon name="folder" size={24}/><b title={i.case_id}>{short(i.case_id,8,3)}</b><small>拟撤回 · 1 例</small></div>
        {i.affected_commits.map((c,n)=>{
          const refs=s.branches.filter(r=>r.target_commit_id===c.commit_id&&heads.some(x=>x.ref_id===r.id));
          const linked=i.affected_experiments.filter(e=>e.dataset_commit_id===c.commit_id);
          const detail=()=>view(c.commit_id);
          return <div className="relation" key={c.commit_id}
            style={{gridRow:n+2,"--hops":linked.length?3:c.released?2:refs.length?1:0} as CSSProperties}>
            <div className="branch-line"/>
            <button className="impact-item commits" onClick={detail}><b>V{c.commit_number}</b><small>{c.object_count} 份</small></button>
            {!!refs.length&&<button className="impact-item refs" onClick={detail}>
              <b title={refs.map(r=>r.name).join("、")}>{refs[0].name}{refs.length>1?" +"+(refs.length-1):""}</b></button>}
            {c.released&&<button className="impact-item releases" onClick={detail}><b>REL · V{c.commit_number}</b></button>}
            {!!linked.length&&<button className="impact-item experiments"
              title={linked.length===1?"实验 "+linked[0].experiment_id+" · 输入 "+linked[0].experiment_input_id:undefined}
              onClick={linked.length===1?()=>inspect(linked[0].experiment_input_id):detail}>
              <b>V{c.commit_number} · {linked.length===1?short(linked[0].experiment_input_id,4,6):linked.length+" 组输入"}</b>
              <small>{linked.reduce((n,e)=>n+e.run_ids.length,0)} 次运行</small></button>}
          </div>;
        })}
        {!i.affected_experiments.length&&<div className="no-input">无直接引用</div>}
      </div>
    </div>
    <div className="blast-note"><Icon name="info-circle" size={17}/>同一行引用同一个 Commit。分支头可以前移，实验输入始终绑定登记时的快照。</div>
    {row&&<Modal title={"关联快照 · V"+row.commit_number} close={()=>view("")} actions={<OpenVersion scope={s} id={selected}/>}>
      <Pairs rows={[["提交",<Copy key="id" value={selected}/>],["清单摘要",<Copy key="hash" value={row.manifest_digest}/>],
        ["仍在分支头",picked.map(r=>r.name).join("、")||"无"],["关联对象",row.object_count+" 份"],
        ["发布承诺",row.release_commitment_digest?<Copy key="anchor" value={row.release_commitment_digest}/>:"未发布"]]}/>
      {trials.map(t=><Button key={t.experiment_input_id} icon="flask" onClick={()=>inspect(t.experiment_input_id)}>
        输入 {short(t.experiment_input_id,4,6)} · {t.run_ids.length} 次运行 · {t.artifact_count} 份产物</Button>)}
    </Modal>}
  </>;
}

function Withdrawal({scope:s,inspect}:{scope:Scope;inspect:(id:string)=>void}){
  const [subject,choose]=useState("");
  const [confirm,ask]=useState<Removal|null>(null);
  const base="/datasets/"+s.dataset.id+"/subjects";
  const allowed=["OWNER","REVIEWER"].includes(s.dataset.membership_role??"")
    ||s.dataset.membership_role==="EDITOR"&&s.who.platform_role==="DATA_STEWARD";
  const subjects=useQuery({queryKey:["subjects",s.dataset.id],enabled:allowed,
    queryFn:({signal})=>pages<Models["Subject"]>(base,signal)});
  const current=subjects.data?.find(item=>item.id===subject)??subjects.data?.[0];
  const path=base+"/"+current?.id;
  const impact=useQuery({queryKey:["impact",s.dataset.id,current?.id,s.branch.target_commit_id],enabled:allowed&&!!current,
    queryFn:({signal})=>trace(path+"/blast-radius",signal)});
  const request=useMutation({
    mutationFn:(body:Removal)=>api<Models["RedactionWorkspaceResponse"]>(path+"/redaction-workspace",{body}),
    onSuccess:()=>{ask(null);s.refresh();},
  });
  if(!allowed)return <Status>影响范围仅向获授权的数据管理员、所有者和审核成员开放。</Status>;
  const canWrite=s.who.platform_role!=="REVIEWER"&&s.dataset.membership_role!=="REVIEWER"&&s.branch.state==="ACTIVE"&&s.dataset.status==="ACTIVE";
  const includes=impact.data?.affected_refs.some(r=>r.ref_id===s.branch.id&&r.head_contains_subject);
  function select(id:string){request.reset();choose(id);}
  return <>
    <section className="panel blast">
      <Heading small title="病例撤回影响范围" description="反查本数据集内的历史快照、分支头、发布与实验。">
        <Button className="primary" icon="shield-lock" disabled={!canWrite||!includes||!!impact.error||request.isPending}
          onClick={()=>ask({target_ref_id:s.branch.id,expected_ref_target:s.branch.target_commit_id,
            expected_ref_lock_version:s.branch.lock_version,reason:"ETHICS_WITHDRAWAL",mark_files_for_gc_review:false})}>
          创建清理工作区</Button>
      </Heading>
      <div className="case-strip">
        <select aria-label="撤回病例" value={current?.id||""} onChange={e=>select(e.target.value)} disabled={!current}>
          {!current&&<option value="">暂无病例</option>}
          {subjects.data?.map(item=><option value={item.id} key={item.id}>{item.subject_code}</option>)}
        </select>
        {(subjects.data?.length??0)>1&&<div className="row">{subjects.data?.slice(0,3).map(item=><Button key={item.id} className="small"
          aria-pressed={item.id===current?.id} title={item.subject_code} onClick={()=>select(item.id)}>{short(item.subject_code,8,3)}</Button>)}</div>}
      </div>
      {subjects.error||impact.error?<Status error={subjects.error||impact.error} again={s.refresh}/>:
        subjects.isPending||current&&impact.isPending?<Status>正在反查病例引用…</Status>:
        impact.data?<ImpactMap key={current?.id} scope={s} impact={impact.data} inspect={inspect}/>:<Status>还没有登记病例。</Status>}
    </section>
    {request.data&&<div className="notice green"><Icon name="check"/><div><strong>待复核的清理工作区已创建</strong>
      <p>已暂存 {request.data.removed_object_count} 份删除修订。历史快照仍可审计。</p></div>
      <Button onClick={()=>s.review(request.data.workspace.id)} icon="folder">复核工作区</Button></div>}
    <div className="notice indigo"><Icon name="shield-check"/><div><strong>保留历史链上存证</strong>
      <p>清理以 {s.branch.name} 当前分支头为准。复核并提交后生成新版本，已冻结的实验输入保持原样。物理删除另行审批。</p></div></div>
    {confirm&&<Modal title="复核病例清理范围" close={()=>{if(!request.isPending)ask(null);}} actions={<>
      <Button disabled={request.isPending} onClick={()=>ask(null)}>取消</Button>
      <Button disabled={request.isPending} className="primary" onClick={()=>request.mutate(confirm)}>确认创建</Button></>}>
      <Pairs rows={[["病例",current?.subject_code],["目标分支",s.branch.name],["目标头",confirm.expected_ref_target&&<Copy key="head" value={confirm.expected_ref_target}/>],
        ["关联实验输入",impact.data?.affected_experiments.length]]}/>
      <label className="field">撤回原因<select value={confirm.reason} onChange={e=>ask({...confirm,reason:e.target.value as Removal["reason"]})}>
        {Object.entries(reasons).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></label>
      <label className="row"><input type="checkbox" checked={confirm.mark_files_for_gc_review}
        onChange={e=>ask({...confirm,mark_files_for_gc_review:e.target.checked})}/>标记文件，申请后续回收复核</label>
      {request.error&&<Status error={request.error}/>}
    </Modal>}
  </>;
}

export function Governance({scope:s}:{scope:Scope}){
  const [tab,set]=useState(0);
  const [experiment,inspect]=useState("");
  const [creating,start]=useState(false);
  const canRegister=s.who.platform_role!=="REVIEWER"&&s.dataset.membership_role!=="REVIEWER"&&s.dataset.status==="ACTIVE";
  function open(id:string){inspect(id);set(1);}
  return <>
    <Heading title="合规与实验" description={s.dataset.name+" · "+s.commit.label}>
      {tab===1&&canRegister&&<Button className="primary" icon="lock" onClick={()=>start(true)}>登记实验输入</Button>}
    </Heading>
    <div className="tabs governance-tabs" role="group" aria-label="合规与实验视图">{["病例伦理撤回","实验输入冻结账本","划分校验"].map((name,i)=>
      <Button key={name} icon={i===0?"shield-lock":i===1?"flask":"checks"} aria-pressed={tab===i}
        onClick={()=>{set(i);inspect("");}}>{name}</Button>)}</div>
    {tab===0?<Withdrawal scope={s} inspect={open}/>:tab===1?<Ledger scope={s} selected={experiment} inspect={inspect}/>:<SplitCheck scope={s}/>}
    {creating&&<Register scope={s} close={()=>start(false)} complete={id=>{start(false);s.refresh();open(id);}}/>}
  </>;
}
