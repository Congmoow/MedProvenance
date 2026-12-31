"use client";

import { useEffect, useRef, useState } from "react";
import { useQuery,useMutation,useQueries } from "@tanstack/react-query";
import { api,date,pages,short,waitFor,type Commit,type Scope,type Models } from "@/lib/portal";
import { Button,Copy,Heading,Modal,Pairs,Status,Tag } from "./components";

type Detail=Models["ExperimentDetail"];
type Frozen=Models["ExperimentInput"];
type Shard=Models["CaseShardRef"];
type Job=Models["EvidenceBuildJob"];
type View=Models["ClinicalViewManifest"];

function useCases(s:Scope){
  return useQuery({queryKey:["ledger-cases",s.commit.manifest_digest],
    queryFn:({signal})=>pages<Shard>(s.prefix+"/shards?expected_manifest_digest="+s.commit.manifest_digest,signal)});
}

async function subset(s:Scope,caseIds:string[],signal:AbortSignal){
  const body:Models["ClinicalViewRequest"]={expected_manifest_digest:s.commit.manifest_digest,include_download_urls:false,
    filters:{case_ids:caseIds,exclude_quarantined:true}};
  const ids:string[]=[];
  let cursor:string|null=null,hash="";
  do {
    const page:View=await api<View>(s.prefix+"/views:resolve?limit=200"+(cursor?"&cursor="+encodeURIComponent(cursor):""),{body,signal});
    if(page.commit_id!==s.commit.id||page.manifest_digest!==s.commit.manifest_digest||
      page.excluded_quarantined_count || hash&&hash!==page.subset_manifest_digest)
      throw new Error("候选子集已变化或包含隔离文件，请重新选择。");
    hash=page.subset_manifest_digest;
    cursor=page.next_cursor;
    ids.push(...page.entries.map(e=>e.object_id));
    if(!cursor&&page.matched_object_count!==ids.length) throw new Error("子集成员未完整取得。");
  }while(cursor);
  return {ids,hash};
}

export function OpenVersion({scope:s,id}:{scope:Scope;id:string}){
  const find=useMutation({mutationFn:async()=>{
    const hit=s.commits.find(c=>c.id===id);
    if(hit)return {commit:hit,ref:s.branch};
    for(const r of s.branches.filter(r=>r.id!==s.branch.id)){
      const all=await pages<Commit>("/datasets/"+s.dataset.id+"/commits?ref_id="+r.id);
      const commit=all.find(c=>c.id===id);
      if(commit)return {commit,ref:r};
    }
    throw new Error("无法在当前可见的分支历史中定位此版本。");
  },onSuccess:({commit,ref})=>s.pick(commit,ref,0)});
  return <>{find.error&&<Status error={find.error}/>}<Button className="primary" icon="git-commit"
    disabled={find.isPending} onClick={()=>find.mutate()}>打开固定快照</Button></>;
}

export function Register({scope:s,close,complete}:{scope:Scope;close:()=>void;complete:(id:string)=>void}){
  const cases=useCases(s);
  const [name,rename]=useState("");
  const [code,setCode]=useState("");
  const [hash,setHash]=useState("");
  const [picks,set]=useState<string[]>([]);
  const [anchor,requireAnchor]=useState(s.release?.status==="RELEASED");
  const [progress,report]=useState("");
  const retry=useRef({identity:"",create:"",freeze:""});
  const controller=useRef<AbortController|null>(null);
  useEffect(()=>()=>controller.current?.abort(),[]);
  const save=useMutation({mutationFn:async()=>{
    const task=new AbortController();
    controller.current=task;
    const signal=task.signal;
    report("正在核对候选子集…");
    const values=await subset(s,picks,signal);
    const body:Models["ExperimentInputCreate"]={dataset_id:s.dataset.id,dataset_commit_id:s.commit.id,
      expected_manifest_digest:s.commit.manifest_digest,object_ids:values.ids,code_commit_id:code.trim(),
      preprocess_config_digest:hash,require_chain_anchor:anchor};
    const identity=JSON.stringify([name,body]);
    if(identity!==retry.current.identity)retry.current={identity,create:crypto.randomUUID(),freeze:crypto.randomUUID()};
    const trial=await api<Models["Experiment"]>("/experiments",{
      body:{name:name.trim(),purpose:"病例子集复现实验"},key:retry.current.create,signal});
    const path="/experiments/"+trial.id+"/inputs";
    report("正在登记并重放完整版本证据…");
    const submit=()=>api<Frozen|Job>(path,{body,key:retry.current.freeze,signal});
    let result=await submit();
    if("poll_url" in result){
      report("正在准备证据包，尚未写入实验输入。");
      const ready=await waitFor<Job>(result.poll_url,["PENDING","RUNNING"],signal);
      if(ready.status!=="COMPLETED")throw new Error("证据构建未通过，请检查核验详情。");
      report("证据包已就绪，正在使用原请求重新登记…");
      result=await submit();
    }
    if("poll_url" in result||result.subset_manifest_digest!==values.hash ||result.dataset_commit_id!==s.commit.id)
      throw new Error("登记尚未完成，或子集摘要不一致。请重新核对。");
    return result.id;
  },onSuccess:complete});
  return <Modal title="登记实验输入" close={()=>{controller.current?.abort();close();}} actions={<>
    <Button onClick={()=>{controller.current?.abort();close();}}>{save.isPending?"停止等待":"取消"}</Button>
    <Button className="primary" icon="lock" disabled={save.isPending||!picks.length||!name.trim()||!code.trim()||!/^[0-9a-f]{64}$/.test(hash)}
      onClick={()=>save.mutate()}>核验并冻结</Button></>}>
    <div className="row"><Tag tone="teal">{s.commit.label}</Tag><Copy value={s.commit.manifest_digest}/></div>
    <label className="field">实验名称<input disabled={save.isPending} value={name} onChange={e=>rename(e.target.value)}/></label>
    <label className="field">代码 Commit ID<input disabled={save.isPending} value={code} onChange={e=>setCode(e.target.value)}/></label>
    <label className="field">预处理配置 SHA-256<input disabled={save.isPending} value={hash} onChange={e=>setHash(e.target.value.trim().toLowerCase())}/></label>
    <strong>病例子集 · 已选 {picks.length} 例</strong>
    {cases.error?<Status error={cases.error}/>:cases.isPending?<Status>正在读取分片…</Status>:
    !cases.data.length?<Status>此快照没有病例。</Status>:<div className="case-list">{cases.data.map(c=>
      <label key={c.case_id} className="row"><input type="checkbox" disabled={save.isPending}
        checked={picks.includes(c.case_id)} onChange={e=>set(e.target.checked?[...picks,c.case_id]:picks.filter(id=>id!==c.case_id))}/>
        {c.case_id} · {c.entry_count} 份</label>)}</div>}
    <label className="row"><input type="checkbox" checked={anchor} disabled={save.isPending||s.release?.status!=="RELEASED"}
      onChange={e=>requireAnchor(e.target.checked)}/>要求有效链上存证</label>
    {save.isPending&&<Status>{progress}</Status>}
    {save.error&&<Status error={save.error}/>}
  </Modal>;
}

function InputView({scope:s,trial,input,close}:{scope:Scope;trial:Detail;input:Frozen;close:()=>void}){
  const version=s.commits.find(c=>c.id===input.dataset_commit_id)?.label;
  const runs=trial.runs.filter(r=>r.experiment_input_id===input.id);
  return <Modal title="实验输入快照" close={close} styleName="large"
    actions={<><Button onClick={close}>返回账本</Button><OpenVersion scope={s} id={input.dataset_commit_id}/></>}>
    <div className="row"><Tag tone="teal" icon="lock">已冻结</Tag><b className="trial-name">{trial.name}</b><Copy value={trial.id}/></div>
    <Pairs rows={[["输入 ID",<Copy key="input" value={input.id}/>],
      ["固定版本",<span key="id">{version} <Copy value={input.dataset_commit_id}/></span>],["清单摘要",<Copy key="hash" value={input.dataset_manifest_digest}/>],
      ["Merkle 根",<Copy key="root" value={input.dataset_merkle_root}/>],["证据包",<Copy key="bundle" value={input.evidence_bundle_digest}/>],
      ["本次重放",<Copy key="replay" value={input.evidence_verification_id}/>],
      ["信任依据",input.release_commitment_digest?<Copy key="anchor" value={input.release_commitment_digest}/>:"登记时本地快照"],
      ["输入范围",input.case_list.length+" 例 · "+input.object_list.length+" 份"],
      ["子集摘要",<Copy key="subset" value={input.subset_manifest_digest}/>],["预处理配置",<Copy key="config" value={input.preprocess_config_digest}/>],
      ["代码版本",input.code_commit_id]]}/>
    <details><summary>查看病例及对象清单</summary><div className="case-list">
      {input.case_list.map(id=><code key={id}>{id}</code>)}{input.object_list.map(id=><code key={id}>{id}</code>)}</div></details>
    <h3>关联运行 · {runs.length}</h3>
    {runs.map(r=><details key={r.id}><summary>{short(r.id)} · {r.status} · {r.artifacts.length} 份产物</summary>
      <Pairs rows={[["代码库",r.code_repository],["参数摘要",<Copy key="params" value={r.parameters_digest}/>],
        ["容器镜像",<Copy key="image" value={r.container_image_digest}/>],["参数",JSON.stringify(r.parameters)],
        ["环境",JSON.stringify(r.environment)],["结果",JSON.stringify(r.metrics_json)],["错误码",r.error_code]]}/>
      {r.artifacts.map(a=><div className="row" key={a.id}>{a.artifact_type}<Copy value={a.file_object_id}/></div>)}
    </details>)}
  </Modal>;
}

export function Ledger({scope:s,selected,inspect}:{scope:Scope;selected:string;inspect:(id:string)=>void}){
  const trials=useQuery({queryKey:["experiments",s.who.id],queryFn:({signal})=>pages<Models["Experiment"]>("/experiments",signal)});
  const details=useQueries({queries:(trials.data||[]).map(t=>({queryKey:["experiment",s.who.id,t.id],
    queryFn:({signal}:{signal:AbortSignal})=>api<Detail>("/experiments/"+t.id,{signal})}))});
  const rows=details.flatMap(q=>!q.error&&q.data?q.data.inputs.filter(x=>x.dataset_id===s.dataset.id)
    .map(input=>({trial:q.data!,input})):[]);
  const versions=new Map(s.commits.map(c=>[c.id,c.label]));
  const chosen=rows.find(r=>r.input.id===selected);
  const error=trials.error||details.find(q=>q.error)?.error;
  const pending=trials.isPending||details.some(q=>q.isPending);
  return <>
    <section className="panel ledger">
      <Heading small title="实验输入冻结账本" description={s.dataset.name+" · 输入不随分支前移"}>
        <Tag tone="teal" icon="lock">{rows.length} 组快照</Tag>
      </Heading>
      {error?<Status error={error} again={s.refresh}/>:pending?<Status>正在核对输入清单…</Status>:
        !rows.length?<div className="blast-note">本数据集还没有可见的实验输入。</div>:
        <div className="table-scroll"><table><thead><tr><th>实验 / 输入 ID</th><th>锁定版本</th><th>输入子集</th>
          <th>登记人</th><th>实验创建时间</th><th>快照</th></tr></thead>
          <tbody>{rows.map(({trial:t,input:i})=><tr key={i.id}>
            <td data-label="实验 / 输入 ID">
              <button className="exp-link" title={i.id} onClick={()=>inspect(i.id)}>
                <b>{t.name}</b><small>{short(i.id,4,6)}</small>
              </button>
            </td>
            <td data-label="锁定版本"><span>{versions.get(i.dataset_commit_id)} <Copy value={i.dataset_commit_id}/></span></td>
            <td data-label="输入子集">{i.case_list.length} 例 · {i.object_list.length} 份</td>
            <td data-label="登记人">{t.owner_id===s.who.id?s.who.display_name:short(t.owner_id)}</td>
            <td data-label="实验创建时间">{date(t.created_at)}</td>
            <td data-label="快照"><Button icon="file-search" className="link small" onClick={()=>inspect(i.id)}>查看输入</Button></td>
          </tr>)}</tbody></table></div>}
    </section>
    <Status>已冻结实际病例、对象、代码版本与预处理摘要。复现实验还需核对运行环境、权重与随机种子。</Status>
    {chosen&&!error&&<InputView scope={s} {...chosen} close={()=>inspect("")}/>}
  </>;
}

export function SplitCheck({scope:s}:{scope:Scope}){
  const cases=useCases(s);
  const [first,setFirst]=useState(""),[second,setSecond]=useState("");
  const [controller]=useState(()=>new AbortController());
  const check=useMutation({mutationFn:async()=>{
    const splits=[];
    for(const [name,id] of [["train",first],["test",second]]){
      const data=await subset(s,[id],controller.signal);
      splits.push({name,object_ids:data.ids});
    }
    return api<Models["SplitGuardReport"]>("/datasets/"+s.dataset.id+"/splits:validate",{body:{
      commit_id:s.commit.id,expected_manifest_digest:s.commit.manifest_digest,splits,enforce_pixel_disjoint:true}});
  }});
  return <section className="panel">
    <Heading small title="训练与测试划分" description="按当前快照比较两组病例，核对病例归属及文件 SHA-256。"/>
    {cases.error?<Status error={cases.error}/>:<div className="controls">
      {(["训练集","测试集"] as const).map((name,i)=><label className="field" key={name}>{name}
        <select value={i?second:first} disabled={check.isPending} onChange={e=>{check.reset();(i?setSecond:setFirst)(e.target.value);}}>
          <option value="">选择病例</option>
          {cases.data?.map(x=><option key={x.case_id} value={x.case_id}>{x.case_id}</option>)}
        </select></label>)}
      <Button className="primary" disabled={!first||!second||check.isPending} onClick={()=>check.mutate()}>校验划分</Button>
    </div>}
    {check.error&&<Status error={check.error}/>}
    {check.data&&<div className="controls"><Tag tone="green">通过</Tag>{check.data.partitions.map(p=>
      <div key={p.name} className="row">{p.name} · {p.object_count} 份<Copy value={p.subset_manifest_digest}/></div>)}</div>}
  </section>;
}
