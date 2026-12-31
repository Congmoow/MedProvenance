import { useRef, useState, type CSSProperties } from "react";
import type { Models } from "@/lib/portal";
import { Button, Copy, Icon, Tag, type IconName } from "./components";

type Step=Models["MerkleProofStep"];
type Details={label:string;hash:string};

function describe(steps:Step[],name:string):Details[] {
  return steps.map(({hash,position},i)=>({hash,
    label:name+"第 "+(i+1)+" 层 · "+(position==="LEFT"?"左":"右")+"兄弟哈希"}));
}

// 这里只展示已在浏览器验证的路径，点击节点不改变抽检范围或核验结论。
export function ProofPath({proof,root,whole,anchored}:{
  proof:Models["MerkleInclusionProof"];root:string;whole:boolean;anchored:boolean;
}) {
  const lower=whole?[]:proof.case_siblings??[];
  const upper=proof.dataset_siblings??[];
  const nodes:Details[]=[
    ...(whole?[]:[{label:"对象叶摘要",hash:proof.leaf_hash},...describe(lower,"病例内")]),
    {label:"病例根",hash:proof.case_shard_ref!.case_merkle_root},
    ...describe(upper,"数据集"),
    {label:anchored?"发布记录根":"本地冻结根",hash:root},
  ];
  const last=nodes.length-1;
  const shard=whole?0:lower.length+1;
  const [active,select]=useState(last);
  const graph=useRef<HTMLDivElement>(null);
  const current=nodes[active];
  function move(index:number) {
    select(index);
    graph.current?.querySelectorAll("button")[index]?.scrollIntoView({block:"nearest",inline:"nearest"});
  }
  function terminal(index:number,icon:IconName,label:string,hint:string) {
    return <button type="button" className={"proof-terminal"+(index===last?" root":"")+(index<=active?" reached":"")}
      aria-pressed={index===active} onClick={()=>select(index)}>
      <Icon name={icon} size={22}/><b>{label}</b><small>{hint}</small>
    </button>;
  }
  function band(name:string,count:number,offset:number) {
    return <div className={"proof-group"+(offset===shard?" upper":"")}>
      <div className="group-caption"><b>{name}</b><small>{count} × 32 B</small></div>
      {!count?<div className="proof-direct"><span>单一成员</span></div>:
        <div className="step-band" style={{"--steps":count} as CSSProperties}>
          {nodes.slice(offset+1,offset+count+1).map((step,i)=>{
            const index=offset+i+1;
            return <button type="button" key={index} title={step.label} aria-label={step.label} aria-pressed={index===active}
              className={"proof-step"+(index<=active?" traced":"")+(active===index?" active":"")} onClick={()=>select(index)}>
              <span className="sibling"/><span className="junction">{i+1}</span>
            </button>;
          })}
        </div>}
    </div>;
  }
  return <>
    <div className="path-scroll proof-path" ref={graph}>
      <div className={"path-flow"+(whole?" whole":"")}>
        {!whole&&<>{terminal(0,"file-check","对象条目","SHA-256")}{band("病例内",lower.length,0)}</>}
        {terminal(shard,"stack-2","CaseShard","病例根")}
        {!whole&&<div className="shard-origin"><Icon name="stack-2" size={16}/>病例根</div>}
        {band("数据集",upper.length,shard)}
        {terminal(last,"fingerprint","Merkle Root",nodes[last].label)}
      </div>
    </div>
    <div className="step-detail">
      <div className="step-controls">
        <Button className="icon-btn" icon="chevron-left" aria-label="上一处摘要" disabled={!active} onClick={()=>move(active-1)}/>
        <code>节点 {active+1} / {nodes.length}</code>
        <Button className="icon-btn" icon="chevron-right" aria-label="下一处摘要" disabled={active===last} onClick={()=>move(active+1)}/>
      </div>
      <span aria-live="polite">{current.label} <Copy key={active} value={current.hash}/></span>
      <Tag tone="green" icon="circle-check">浏览器重算一致</Tag>
    </div>
    <div className="proof-foot"><Icon name="info-circle" size={16}/><p>
      {!lower.length&&!upper.length?"这条路径无需兄弟哈希。":""}仅统计兄弟哈希字节，不含分片、回执等数据。
      抽检只验证所选{whole?"病例":"对象"}的包含关系，未读回影像字节。
    </p></div>
  </>;
}
