"use client";

import { useEffect, useRef, useState } from "react";
import { FileDifferences, readReport, type ProofTarget } from "./verification-files";
import { useMutation, useQuery } from "@tanstack/react-query";
import { api, date, download, pages, short, waitFor, type Models, type Scope } from "@/lib/portal";
import { Button, Copy, Heading, Icon, Status, Tag } from "./components";
import { ProofPath } from "./proof-path";
import { checkProof } from "@/lib/proofs";

function ProofPanel({scope:s,target}:{scope:Scope;target?:ProofTarget}) {
  const [whole,mode]=useState(false);
  const [selected,pick]=useState(target?.caseId??"");
  const [key,file]=useState(target?.objectId??"");
  const panel=useRef<HTMLElement>(null);
  useEffect(()=>{if(target)panel.current?.focus();},[target]);
  const manifest=s.commit.manifest_digest;
  const {release}=s;
  const anchored=release?.status==="RELEASED";
  const root=anchored?release.merkle_root:s.commit.merkle_root;
  const cases=useQuery({queryKey:["shards",s.commit.id,manifest],queryFn:({signal})=>pages<Models["CaseShardRef"]>(
    s.prefix+"/shards?include_download_urls=true&expected_manifest_digest="+manifest,signal),staleTime:180000});
  const shard=selected?cases.data?.find(x=>x.case_id===selected):cases.data?.[0];
  const detail=useQuery({queryKey:["case",s.commit.id,manifest,shard?.case_id],enabled:!!shard?.download_url,
    queryFn:({signal})=>api<{entries:Models["ManifestEntry"][]}>(shard!.download_url!,{signal})});
  const entry=key?detail.data?.entries.find(x=>x.object_id===key):detail.data?.entries[0];
  const proof=useQuery({queryKey:["proof",s.commit.id,manifest,root,entry?.object_id,whole],enabled:!!entry,
    queryFn:async({signal})=>{
      const res=await api<Models["MerkleProofBundle"]>(s.prefix+"/proofs/merkle?object_id="+entry!.object_id+
        "&expected_manifest_digest="+manifest,{signal});
      const record=res.proofs[0];
      if(!record||res.manifest_digest!==manifest||record.object_id!==entry?.object_id||res.commit_id!==s.commit.id)
        throw new Error("证明不对应当前快照。");
      await checkProof(record,root,
        whole?detail.data?.entries:undefined);
      return record;
    }});
  const lower=whole?[]:proof.data?.case_siblings??[];
  const upper=proof.data?.dataset_siblings??[];
  const count=lower.length+upper.length;
  return <section className="panel" ref={panel} tabIndex={-1} aria-label="抽检图">
    <Heading small title="Merkle v2 轻量抽检" description="CaseShard v1 · 两级包含证明">
      <div className="segments"><Button aria-pressed={!whole} onClick={()=>mode(false)}>单切片</Button>
        <Button aria-pressed={whole} onClick={()=>mode(true)}>整病例</Button></div>
    </Heading>
    <div className="proof-selection">
      <div className="row">
        <select aria-label="抽检病例" value={shard?.case_id||""} onChange={e=>{pick(e.target.value);file("");}}>
          {cases.data?.map(x=><option value={x.case_id} key={x.case_id}>{short(x.case_id,12,5)}</option>)}</select>
        {!whole&&<select aria-label="抽检对象" value={entry?.object_id||""} onChange={e=>file(e.target.value)}>
          {detail.data?.entries.map(x=><option key={x.object_id} value={x.object_id}>{x.relative_path}</option>)}</select>}
        <Button icon="scan-eye" className="link small" onClick={()=>s.go(2)}>检视影像</Button>
      </div>
      {proof.data&&!proof.error&&<div className="proof-size"><strong>{count*32} B</strong><span>兄弟哈希<br/>共 {count} 层</span></div>}
    </div>
    {cases.error||detail.error||proof.error?<Status error={cases.error||detail.error||proof.error}/>:
      (selected&&cases.isSuccess&&!shard)||(key&&detail.isSuccess&&!entry)?
        <Status error={new Error("抽检目标不在当前快照内。")}/>:
      !proof.data?<Status>{cases.data?.length===0?"空快照没有可用包含证明。":"正在获取分片并重算证明路径…"}</Status>:
      <ProofPath key={proof.data.object_id+":"+whole} proof={proof.data} root={root} whole={whole} anchored={anchored}/>}
  </section>;
}

type Check=Models["VerificationRecord"];
const labels:Record<Check["status"],string>={
  RUNNING:"正在核验",PASS:"核验通过",FILE_MISMATCH:"文件字节不一致",MANIFEST_MISMATCH:"清单不一致",
  CHANGESET_MISMATCH:"变更集不一致",EVIDENCE_MISMATCH:"证据不一致",MERKLE_MISMATCH:"根摘要不一致",
  CHAIN_MISMATCH:"链上承诺不一致",INCOMPLETE:"核验未完成",ERROR:"核验出错",
};
function tone(status:Check["status"]){
  return status==="PASS"?"green":status==="RUNNING"?"teal":status==="INCOMPLETE"?"amber":"red";
}

function Verdict({record,loading,error}:{record?:Check;loading:boolean;error:boolean}){
  if(!record)return <div role="status"><Icon name={error?"alert-circle":"clock"}/>
    <strong>{error?"核验记录不可用":loading?"正在读取核验记录…":"尚未核验"}</strong></div>;
  const {status,verification_scope}=record;
  const text=status==="PASS"?(verification_scope==="FULL"?"全量核验通过":"证据重放通过"):labels[status];
  return <div className={"verdict "+tone(status)} role="status">
    <Icon name={status==="PASS"?"circle-check-filled":status==="RUNNING"?"clock":"alert-triangle"} size={23}/>
    <strong>{text} <Tag tone={tone(status)}>{status}</Tag></strong>
  </div>;
}

export function Verification({scope:s}:{scope:Scope}) {
  const [scope,set]=useState<"FULL"|"EVIDENCE_REPLAY">("FULL");
  const [chosen,pick]=useState("");
  const [focus,locate]=useState<{id:string;target:ProofTarget;count:number}>();
  const anchored=s.release?.status==="RELEASED";
  const records=useQuery({queryKey:["checks",s.commit.id],queryFn:({signal})=>
    api<Models["VerificationPage"]>(s.prefix+"/verifications",{signal}),
    refetchInterval:q=>q.state.data?.items.some(x=>x.status==="RUNNING")?1500:false});
  const selected=chosen||records.data?.items.find(x=>x.verification_scope===scope)?.id;
  const info=useQuery({queryKey:["check",selected],enabled:!!selected,
    queryFn:({signal})=>api<Models["VerificationRecord"]>("/verification/"+selected,{signal}),
    refetchInterval:q=>q.state.data?.status==="RUNNING"?1300:false});
  const result=info.error||records.error?undefined:info.data;
  const bad=records.data?.items.find(x=>x.verification_scope==="FULL"&&x.status!=="RUNNING");
  const verify=useMutation({mutationFn:()=>api<Models["VerificationJob"]>(s.prefix+"/verify",{body:{
    expected_manifest_digest:s.commit.manifest_digest,verification_scope:scope,
    trust_basis:anchored?"CHAIN_ANCHOR":"LOCAL_SNAPSHOT"}}),
    onSuccess:job=>{pick(job.verification_id);void records.refetch();}});
  const evidence=useMutation({mutationFn:async()=>{
    const request=await api<Models["EvidenceBuildJob"]|Models["EvidenceBundle"]>(
        s.prefix+"/evidence?expected_manifest_digest="+s.commit.manifest_digest);
    if("descriptor" in request)return request;
    const job=await waitFor<Models["EvidenceBuildJob"]>(request.poll_url,["PENDING","RUNNING"],AbortSignal.timeout(180000));
    if(!job.evidence_bundle_digest)throw new Error("证据生成失败。");
    return api<Models["EvidenceBundle"]>(s.prefix+"/evidence/"+job.evidence_bundle_digest);
  },onSuccess:bundle=>download(bundle.bundle_download_url)});
  const pending=result?.status==="RUNNING";
  const report=useQuery({queryKey:["report",s.who.id,s.commit.id,result?.id],
    enabled:!!result?.report_download_url,gcTime:0,
    queryFn:({signal})=>readReport(result!,s,signal)});
  const target=focus&&focus.id===result?.id?focus:undefined;
  const problems=new Map<string,number>();
  for(const item of result?.evidence_issues??[]){
    const text=item.component+" · "+item.reason+"　"+item.message;
    problems.set(text,(problems.get(text)??0)+1);
  }
  const alerts={records:records.error,info:info.error,verify:verify.error,evidence:evidence.error,report:report.error};
  return <>
    <Heading title="完整性核验" description={<>{s.dataset.name} · {s.commit.label}　<Tag tone={anchored?"indigo":"slate"}
      icon={anchored?"link":"lock"}>{anchored?"Besu 链上锚定":"本地快照"}</Tag></>}>
      <Button icon="download" className="primary" onClick={()=>evidence.mutate()} disabled={evidence.isPending}>
        {evidence.isPending?"正在准备证据…":"导出离线证据包"}</Button>
    </Heading>
    {Object.entries(alerts).map(([source,e])=>e&&<Status key={source} error={e}/>)}
    <section className="panel verification">
      <div className="result-head">
        <Verdict record={result} loading={records.isLoading||info.isLoading||verify.isPending} error={!!(records.error||info.error)}/>
        <div className="result-tools"><div className="segments" role="group" aria-label="核验范围">
          {(["FULL","EVIDENCE_REPLAY"] as const).map(x=><Button aria-pressed={scope===x} key={x} disabled={verify.isPending}
            onClick={()=>{set(x);pick("");}}><code>{x}</code> {x==="FULL"?"全量重算":"证据重放"}</Button>)}
        </div><Button icon="shield-check" disabled={verify.isPending||pending||info.isLoading||records.isLoading} onClick={()=>verify.mutate()}>发起核验</Button></div>
      </div>
      <div className="matrix">
        <div className="matrix-cell">
          <div><Icon name="database"/><strong>数据库基线</strong><Tag icon="lock">冻结</Tag></div>
          <small>Commit 冻结清单</small><Copy value={s.commit.manifest_digest}/>
        </div>
        <div className={"matrix-cell"+(result?.changeset_replay_status==="MISMATCH"?" off":"")}>
          <div><Icon name="file-check"/><strong>历史证据重放</strong>
            {result&&<Tag tone={result.changeset_replay_status==="PASS"?"green":result.changeset_replay_status==="MISMATCH"?"red":"slate"}>
              {result.changeset_replay_status}</Tag>}</div>
          <small>证据可用性 · {result?.evidence_availability||"未检查"}</small>
          {result?.manifest_digest_actual?<Copy value={result.manifest_digest_actual}/>:"未取得实测摘要"}
        </div>
        <div className={"matrix-cell"+(result?.status==="CHAIN_MISMATCH"?" off":"")}>
          <div><Icon name="cube"/><strong>链上发布承诺</strong></div>
          <small>本次依据 · {result?.trust_basis||"暂无核验记录"}</small>
          {result?.commitment_digest_actual?<Copy value={result.commitment_digest_actual}/>:"未比对链上承诺"}
        </div>
      </div>
      <div className="result-caption"><span>
        {result&&<>{date(result.started_at)} · {result.trust_basis==="CHAIN_ANCHOR"?"链上锚定":"本地快照"} · </>}
        {scope==="FULL"?"重放历史证据并核对目标版本的文件字节。":"只重放历史证据，不检查当前影像字节。"}</span>
        {result?.report_download_url&&<Button className="small" icon="download" onClick={()=>download(result.report_download_url!)}>下载报告</Button>}
      </div>
    </section>
    {scope==="EVIDENCE_REPLAY"&&bad?.status==="FILE_MISMATCH"&&<div className="notice amber">
      <Icon name="alert-triangle"/>最近一次全量核验发现了文件差异，历史重放结论不能消除此告警。
      <Button className="small" onClick={()=>{set("FULL");pick(bad.id);}}>查看文件差异</Button></div>}
    {Array.from(problems,([text,count])=><div className="notice amber" key={text}>
      <Icon name="alert-circle"/><span>{text}</span>{count>1&&<strong>{count} 项</strong>}</div>)}
    {result&&!report.error&&!!report.data?.files.length&&
      <FileDifferences key={result.id} rows={report.data.files} scope={s}
        select={item=>locate(prev=>({id:result.id,target:item,count:(prev?.count??0)+1}))}/>}
    <ProofPanel key={target?.count??0} scope={s} target={target?.target}/>
    {!!records.data?.items.length&&<section className="panel verification-history"><Heading small title="最近核验"/>
      <div className="table-scroll"><table><thead><tr><th>时间</th><th>范围</th><th>信任依据</th><th>状态</th></tr></thead>
        <tbody>{records.data.items.map(r=><tr key={r.id} className={result?.id===r.id?"chosen":""}><td data-label="时间"><Button className="link"
          aria-current={result?.id===r.id?true:undefined} disabled={verify.isPending} onClick={()=>{set(r.verification_scope);pick(r.id);}}>
          {date(r.started_at)}</Button></td><td data-label="范围">{r.verification_scope}</td>
          <td data-label="信任依据">{r.trust_basis}</td><td data-label="状态">
            <Tag tone={tone(result?.id===r.id?result.status:r.status)}>{result?.id===r.id?result.status:r.status}</Tag></td></tr>)}</tbody></table></div></section>}
  </>;
}
