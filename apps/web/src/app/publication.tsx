"use client";
import { useRef, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { api, date, type Models, type Scope } from "@/lib/portal";
import { Button, Copy, Heading, Icon, Modal, Pairs, Status, Tag } from "./components";

const steps=[
  ["冻结 Commit","版本只读","lock"],["候选文件复核","独立重算","file-check"],
  ["生成发布承诺","ReleaseCommitment","fingerprint"],["机构签名","Signer · mTLS","key"],
  ["共识确认","Besu QBFT","cube"],
] as const;

export function Publication({scope:s}:{scope:Scope}) {
  const [note,setNote]=useState("");
  const [dialog,setDialog]=useState<"release"|"abandon"|null>(null);
  const [reason,setReason]=useState("");
  const [activity,track]=useState("");
  const retry=useRef<{payload:string;key:string}|null>(null);
  const record=s.release;
  const id=activity||record?.release_request_id;
  const request=useQuery({queryKey:["publication",id],enabled:!!id,
    queryFn:({signal})=>api<Models["ReleaseRequest"]>("/release-requests/"+id,{signal}),
    refetchInterval:q=>q.state.data&&["CONFIRMED","FAILED","ABANDONED","RECONCILE_FAILED"].includes(q.state.data.status)?false:2000});
  const job=request.data;
  const tx=job?.tx_hash||record?.tx_hash;
  const receipt=useQuery({queryKey:["receipt",tx],enabled:!!tx,
    queryFn:({signal})=>api<Models["ChainTransaction"]>("/chain/transactions/"+tx,{signal}),
    refetchInterval:q=>q.state.data?.receipt_status==="CONFIRMED"?false:3500});
  const status=job?.status||record?.status;
  const released=status==="CONFIRMED"||record?.status==="RELEASED";
  const stopped=["ABANDONED","RECONCILE_FAILED"].includes(status||"");
  const allowed=s.dataset.status==="ACTIVE"&&s.dataset.membership_role!=="VIEWER";
  const canSubmit=allowed&&(!record||record.status==="FAILED")&&!activity;
  const canAbandon=status==="RETRYABLE"&&!!job?.anchor_status&&
    (s.who.platform_role==="SYS_ADMIN"||s.who.platform_role==="REVIEWER"&&
      ["REVIEWER","OWNER"].includes(s.dataset.membership_role||""));
  const send=useMutation({
    mutationFn:async()=>{
      const url=dialog==="abandon"?"/release-requests/"+id+"/abandon":s.prefix+"/release";
      const body=dialog==="abandon"?{reason,expected_status:"RETRYABLE"}:{release_note:note||null};
      const payload=url+JSON.stringify(body);
      if (retry.current?.payload!==payload)retry.current={payload,key:crypto.randomUUID()};
      return api<Models["ReleaseRequest"]>(url,{body,key:retry.current.key});
    },
    onSuccess:row=>{track(row.release_request_id);retry.current=null;setDialog(null);s.refresh();s.show("已更新发布请求。");},
  });
  const passed=released?5:tx?4:job?.commitment_digest?3:job?.status==="RUNNING"?1:1;
  return <>
    <Heading title="发布存证" description={s.dataset.name+"  ·  "+s.branch.name+"  ·  "+s.commit.label}>
      <Button icon="refresh" onClick={s.refresh}>刷新对账</Button>
      {canAbandon&&<Button icon="ban" className="danger" onClick={()=>setDialog("abandon")}>永久放弃</Button>}
      <Button icon="cube" className="primary" disabled={!canSubmit} onClick={()=>setDialog("release")}>
        {released?"已完成发布":stopped?"此版本不可重发":status==="RETRYABLE"?"等待原请求恢复":record&&record.status!=="FAILED"?"发布处理中":"复核并发布"}
      </Button>
    </Heading>
    {request.error&&<Status error={request.error} again={()=>void request.refetch()}/>}
    <section className="panel">
      <Heading small title="发布进度"><Tag tone={released?"green":stopped?"red":"slate"}>{status||"未发起"}</Tag></Heading>
      <div className="pipeline">{steps.map(([label,details,icon],i)=>
        <div className={"phase "+(i<passed?"done":i===passed&&record?"focused":"idle")} key={label}>
          <span className="phase-symbol"><Icon name={i<passed?"check":icon}/></span>
          <strong>{label}</strong><small>{details}</small>
        </div>)}</div>
    </section>
    {status==="RETRYABLE"&&<Status>链下快照仍然有效。服务将查询已有尝试并恢复同一请求，勿重复提交。</Status>}
    {stopped&&<div className="notice red" role="alert"><Icon name="shield-exclamation"/>
      <div>{status==="ABANDONED"?"永久放弃已记录，无法重新发布该 Commit。":"链上承诺与回执对账异常，请保留证据并联系运维人员。"}</div></div>}
    {status==="FAILED"&&<Status>发布复核未通过。请根据错误记录排查后再发起新请求。{job?.error_code}</Status>}
    <div className="cols2">
      <section className="panel"><Heading small title="冻结内容"><Copy value={s.commit.id}/></Heading>
        <div className="section-body"><Pairs rows={[
          ["Manifest v4",<Copy key="m" value={s.commit.manifest_digest}/>],["Merkle v2",<Copy key="r" value={s.commit.merkle_root}/>],
          ["变更集摘要",<Copy key="c" value={s.commit.changeset_digest}/>],["成员数量",s.commit.entry_count.toLocaleString()+" 份"],
          ["发布承诺",job?.commitment_digest&&<Copy key="p" value={job.commitment_digest}/>],
          ["发布说明",job?.release_note||"—"],
        ]}/></div>
      </section>
      <section className="panel"><Heading small title="链上回执"><Tag tone={released?"indigo":"slate"} icon="link">
        {job?.anchor_status||"未锚定"}</Tag></Heading>
        <div className="section-body">
          {receipt.error&&<Status error={receipt.error} again={()=>void receipt.refetch()}/>}
          <Pairs rows={[
            ["请求 ID",id&&<Copy key="id" value={id}/>],["机构地址",job?.publisher_address&&<Copy key="a" value={job.publisher_address}/>],
            ["操作人",job?.published_by_user_id&&<Copy key="u" value={job.published_by_user_id}/>],
            ["交易哈希",tx?<Copy key="tx" value={tx}/>:"尚未生成"],["网络 ID",receipt.data?.network_id],
            ["确认区块",receipt.data?.block_number?.toString()],["区块哈希",receipt.data?.block_hash&&<Copy key="b" value={receipt.data.block_hash}/>],
            ["确认时间",receipt.data?.confirmed_at&&date(receipt.data.confirmed_at)]
          ]}/>
        </div>
      </section>
    </div>
    {released&&<div className="actions"><Button icon="shield-check" className="primary" onClick={()=>s.go(4)}>前往完整性核验</Button></div>}
    {dialog&&<Modal title={dialog==="abandon"?"永久放弃发布":"复核并发布 "+s.commit.label} close={()=>setDialog(null)}
      actions={<><Button onClick={()=>setDialog(null)}>取消</Button><Button className={dialog==="abandon"?"danger":"primary"}
        onClick={()=>send.mutate()} disabled={send.isPending||dialog==="abandon"&&!reason.trim()}>
        {dialog==="abandon"?"核对证据并永久放弃":"确认发布"}</Button></>}>
      <Pairs rows={[["数据集",s.dataset.name],["快照",<Copy key="k" value={s.commit.id}/>]]}/>
      {dialog==="release"?<><p>将重新读取全部文件并核对冻结清单。变更后的内容需要另行提交。</p>
        <label className="field">发布说明<textarea value={note} onChange={e=>setNote(e.target.value)} placeholder="可选，仅保存在链下"/></label></>:
      <><p>此操作不可撤销。系统将关闭签名栅栏并核对每次尝试，缺少独立证据时拒绝放弃。</p>
        <label className="field">放弃原因<textarea value={reason} onChange={e=>setReason(e.target.value)}/></label></>}
      {send.error&&<Status error={send.error}/>}
    </Modal>}
  </>;
}
