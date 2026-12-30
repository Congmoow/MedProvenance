"use client";
import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { api, date, memberText, pages, type Dataset, type Models, type Profile } from "@/lib/portal";
import { Button, Copy, Modal, Pairs, Status, Tag } from "./components";

export function Management({dataset,who,close,refresh}:{dataset?:Dataset;who:Profile;close:()=>void;refresh:()=>void}) {
  const [tab,setTab]=useState("信息");
  const [name,setName]=useState(dataset?.name || "");
  const [detail,setDetail]=useState(dataset?.description || "");
  const [user,setUser]=useState("");
  const [role,setRole]=useState("VIEWER");
  const [confirm,setConfirm]=useState(false);
  const owner=dataset?.membership_role==="OWNER";
  const auditor=owner||dataset?.membership_role==="REVIEWER"||who.platform_role==="SYS_ADMIN";
  const path="/datasets/"+dataset?.id;
  const members=useQuery({queryKey:["members",dataset?.id],enabled:owner&&tab==="成员",
    queryFn:({signal})=>pages<Models["DatasetMember"]>(path+"/members",signal)});
  const audit=useQuery({queryKey:["audit",dataset?.id],enabled:!!dataset&&!!auditor&&tab==="审计",
    queryFn:({signal})=>api<Models["AuditPage"]>(path+"/audit-events?limit=100",{signal})});
  const write=useMutation({
    mutationFn:({url,body,method}:{url:string;body?:unknown;method:string})=>api(url,{body,method}),
    onSuccess:()=>{refresh();setUser("");setConfirm(false);if(tab==="信息")close();},
  });
  const readonly=!!dataset&&(!owner||dataset.status!=="ACTIVE");
  return <Modal title={dataset?"数据集管理":"创建数据集"} close={close} styleName="large" actions={<>
    <Button className="quiet" onClick={close}>关闭</Button>
    {tab==="信息"&&!readonly&&<Button className="primary" disabled={!name.trim()||write.isPending}
      onClick={()=>write.mutate({url:dataset?path:"/datasets",method:dataset?"PATCH":"POST",
        body:{name:name.trim(),description:detail,...(dataset?{}:{data_type:"MIXED"})}})}>
      {dataset?"保存变更":"创建"}</Button>}</>}>
    {dataset&&<div className="tabs">{["信息",...(owner?["成员"]:[]),...(auditor?["审计"]:[])].map(label=>
      <Button key={label} aria-pressed={tab===label} onClick={()=>{write.reset();setTab(label);}}>{label}</Button>)}</div>}
    {write.error&&<Status error={write.error}/>}
    {tab==="信息"&&<>
      <label className="field">名称<input value={name} maxLength={200} disabled={readonly} onChange={e=>setName(e.target.value)}/></label>
      <label className="field">用途与范围<textarea value={detail} disabled={readonly} onChange={e=>setDetail(e.target.value)}/></label>
      {dataset&&<Pairs rows={[["数据集 ID",<Copy key="id" value={dataset.id}/>],
        ["我的权限",dataset.membership_role?memberText[dataset.membership_role]:"按数据集授权"],
        ["状态",dataset.status==="ACTIVE"?"使用中":"已归档"]]}/>}
      {dataset&&!readonly&&<div className="row">
        {confirm?<><strong>归档后将停止写入，历史记录仍保留。</strong><Button className="danger" disabled={write.isPending}
          onClick={()=>write.mutate({method:"PATCH",url:path,body:{status:"ARCHIVED"}})}>确认归档</Button>
          <Button onClick={()=>setConfirm(false)}>取消</Button></>:<Button onClick={()=>setConfirm(true)}>归档数据集</Button>}
      </div>}
    </>}
    {tab==="成员"&&<>
      {!readonly&&<div className="row"><input className="user-key" aria-label="用户 ID" placeholder="输入用户 ID" value={user} onChange={e=>setUser(e.target.value)}/>
        <select aria-label="成员角色" value={role} onChange={e=>setRole(e.target.value)}>
          <option value="VIEWER">只读成员</option><option value="REVIEWER">审核成员</option><option value="EDITOR">编辑成员</option>
        </select><Button disabled={!user.trim()||write.isPending} className="primary" onClick={()=>write.mutate({
          method:"POST",url:path+"/members",body:{user_id:user.trim(),role}})}>授权或更新</Button></div>}
      {members.error?<Status error={members.error}/>:members.isPending?<Status>正在读取成员…</Status>:
        members.data.map(m=><div key={m.user_id} className="member-row"><Copy value={m.user_id}/>
          <Tag>{memberText[m.role]}</Tag>
          {!readonly&&m.role!=="OWNER"&&<Button className="small" disabled={write.isPending}
            onClick={()=>write.mutate({method:"DELETE",url:path+"/members/"+m.user_id})}>撤权</Button>}
        </div>)}
    </>}
    {tab==="审计"&&(audit.error?<Status error={audit.error}/>:audit.isPending?<Status>正在读取审计记录…</Status>:
        <div className="table-scroll"><table><thead><tr><th>最近操作</th><th>资源</th><th>时间</th></tr></thead>
          <tbody>{audit.data.items.map(e=><tr key={e.id}><td>{e.action}</td><td><Copy value={e.resource_id}/></td>
            <td>{date(e.created_at)}</td></tr>)}</tbody></table></div>)}
  </Modal>;
}
