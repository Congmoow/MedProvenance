import type { Models } from "./portal";

function canonical(value:unknown):string {
  if (value===null||typeof value==="string"||typeof value==="boolean"||Number.isSafeInteger(value))return JSON.stringify(value);
  if (Array.isArray(value))return "["+value.map(canonical).join(",")+"]";
  if (typeof value!=="object")throw new Error("非规范 JSON 数据。");
  const record=value as Record<string,unknown>;
  return "{"+Object.keys(record).sort().map(k=>JSON.stringify(k)+":"+canonical(record[k])).join(",")+"}";
}

async function sha(...arrays:Uint8Array[]) {
  const bytes=new Uint8Array(arrays.reduce((s,x)=>s+x.byteLength,0));
  let index=0;
  for(const value of arrays){bytes.set(value,index);index+=value.byteLength;}
  const hash=await crypto.subtle.digest("SHA-256",bytes);
  return Array.from(new Uint8Array(hash),n=>n.toString(16).padStart(2,"0")).join("");
}

function bytes(hash:string) {
  if (!/^[a-f0-9]{64}$/.test(hash))throw new Error("摘要格式不正确。");
  return Uint8Array.from(hash.match(/../g)!,part=>parseInt(part,16));
}

const encode=(value:unknown)=>new TextEncoder().encode(canonical(value));
async function fold(hash:string,index:number,count:number,steps:Models["MerkleProofStep"][]) {
  if(index<0||index>=count)throw new Error("对象位置无效。");
  for(const step of steps) {
    const left=index%2!==0;
    if(count<2||step.position!==(left?"LEFT":"RIGHT")||(!left&&index===count-1&&step.hash!==hash))
      throw new Error("证明方向或层数不符。");
    hash=await sha(new Uint8Array([1]),bytes(left?step.hash:hash),bytes(left?hash:step.hash));
    index=Math.floor(index/2);
    count=Math.ceil(count/2);
  }
  if(count!==1)throw new Error("证明路径不完整。");
  return hash;
}

export async function checkProof(p:Models["MerkleInclusionProof"],trustedRoot:string,whole?:Models["ManifestEntry"][]) {
  const ref=p.case_shard_ref;
  if (!ref||!p.dataset_siblings||!p.case_siblings||!p.case_shard_count||p.shard_index===undefined
    ||ref.case_id!==p.case_id||p.entry.object_id!==p.object_id||p.entry.case_id!==p.case_id
    ||p.case_leaf_count!==ref.entry_count)throw new Error("病例分片与条目绑定不一致。");
  const {case_id,entry_count,case_manifest_digest,case_merkle_root}=ref;
  if (whole) {
    if (whole.length!==entry_count||whole.some((row,i)=>row.case_id!==case_id||(i>0&&row.object_id<=whole[i-1].object_id)))
      throw new Error("分片成员不完整或顺序错误。");
    const raw={case_shard_schema_version:"1.0",merkle_schema_version:"2.0",canonicalization_scheme:"RFC8785-JCS",
      hash_algorithm:"SHA-256",case_id,entry_count,entries:whole};
    if (await sha(encode(raw))!==case_manifest_digest)throw new Error("分片内容摘要不匹配。");
    let level=await Promise.all(whole.map(e=>sha(new Uint8Array([0]),encode(e))));
    while(level.length>1){
      const next=[];
      for(let i=0;i<level.length;i+=2)next.push(sha(new Uint8Array([1]),bytes(level[i]),bytes(level[i+1]??level[i])));
      level=await Promise.all(next);
    }
    if(level[0]!==case_merkle_root)throw new Error("病例根不一致。");
  } else {
    const leaf=await sha(new Uint8Array([0]),encode(p.entry));
    if(leaf!==p.leaf_hash||await fold(leaf,p.leaf_index,p.case_leaf_count,p.case_siblings)!==case_merkle_root)
      throw new Error("对象路径与病例根不一致。");
  }
  const upper=await sha(new Uint8Array([3]),encode({case_id,entry_count,case_manifest_digest,case_merkle_root}));
  if (upper!==p.shard_leaf_hash||await fold(upper,p.shard_index,p.case_shard_count,p.dataset_siblings)!==trustedRoot)
    throw new Error("上层路径与固定版本根不一致。");
  return true;
}
