import type { components } from "./api-schema";

export type Models = components["schemas"];
export type Dataset = Models["Dataset"];
export type Commit = Models["DatasetCommitDetail"];
export type Ref = Models["DatasetRef"];
export type Profile = Models["UserProfile"];
export type Release = Models["ReleaseRecord"];
export type Page<T> = { items: T[]; next_cursor: string | null; has_more: boolean };

export const roleText = {
  RESEARCHER: "研究人员", DATA_STEWARD: "数据管理员", REVIEWER: "审核人员", SYS_ADMIN: "系统管理员",
};
export const memberText = { OWNER: "所有者", EDITOR: "编辑成员", REVIEWER: "审核成员", VIEWER: "只读成员" };
export const views = [
  ["数据集总览","database"],["暂存审阅","clipboard-list"],["影像对比","photo"],
  ["发布存证","cube"],["完整性核验","shield-check"],["合规与实验","flask"],
] as const;
export const short = (value: string, start=7, end=4) =>
  value.length <= start + end + 1 ? value : value.slice(0,start)+"…"+value.slice(-end);
export const bytes = (n: number) => {
  const i = Math.min(4,Math.floor(Math.log2(Math.max(1,n))/10));
  return (n/Math.pow(1024,i)).toLocaleString("zh-CN",{maximumFractionDigits:2})+" "+["B","KiB","MiB","GiB","TiB"][i];
};
export function date(value: string) {
  return new Date(value).toLocaleString("zh-CN",{dateStyle:"short",timeStyle:"short",hour12:false});
}

export class ServiceError extends Error {
  constructor(public status: number, public code: string, message: string, public requestId?:string) {
    super(message);
  }
}

export async function api<T>(path: string, options: { body?: unknown; method?:string; key?:string; signal?:AbortSignal; accept?:string } = {}): Promise<T> {
  const url = path.startsWith("/api/v1/") ? path : "/api/v1"+path;
  const method = options.method ?? (options.body===undefined?"GET":"POST");
  const headers = new Headers({Accept:options.accept??"application/json"});
  if (method!=="GET") {
    headers.set("Idempotency-Key",options.key ?? crypto.randomUUID());
    if (options.body!==undefined) headers.set("Content-Type","application/json");
  }
  const response = await fetch(url, {
    method,headers,body:options.body===undefined?undefined:JSON.stringify(options.body),
    cache:"no-store",redirect:"error",signal:options.signal,
  });
  if (!response.ok) {
    const e = await response.json().catch(()=>null);
    if (response.status===401) window.dispatchEvent(new Event("mvm-expired"));
    throw new ServiceError(response.status,e?.code ?? "HTTP_ERROR",e?.message || "请求未完成。",e?.request_id);
  }
  if(options.accept&&response.headers.get("content-type")?.split(";")[0].trim()!==options.accept)
    throw new Error("服务未返回所需的审阅格式，请检查服务版本并刷新工作区。");
  return response.json();
}

export async function optional<T>(path:string, signal?:AbortSignal):Promise<T|null> {
  try {return await api<T>(path,{signal});}
  catch (e) {if (e instanceof ServiceError && e.status === 404) return null; throw e;}
}

export async function pages<T>(path:string,signal?:AbortSignal) {
  const items:T[]=[];
  let cursor:string|null=null;
  do {
    const query=new URLSearchParams({limit:"200"});
    if(cursor)query.set("cursor",cursor);
    const page:Page<T>=await api<Page<T>>(path+(path.includes("?")?"&":"?")+query,{signal});
    items.push(...page.items);
    cursor=page.next_cursor;
  } while (cursor);
  return items;
}

export function reason(err:unknown) {
  if(err instanceof ServiceError) return err.message+"  ·  "+err.code;
  if(err instanceof Error) return err.message;
  return "操作未完成，请稍后重试。";
}

export function download(url:string) {
  if(!url.startsWith("/api/v1/downloads/"))throw new Error("授权链接无效。");
  const a=document.createElement("a");
  a.href=url;
  a.download="";
  a.click();
}

export type Scope = {
  who:Profile; dataset:Dataset; branch:Ref; commit:Commit; commits:Commit[]; branches:Ref[];
  prefix:string; release:Release|null; go:(index:number)=>void; refresh:()=>void;
  show:(message:string)=>void; pick:(commit:Commit, branch?:Ref,view?:number)=>void;
  review:(workspace:string)=>void;
};

export async function waitFor<T extends {status:string}>(path:string, active:string[],signal:AbortSignal,
  onChange?:(item:T)=>void):Promise<T> {
  for (;;) {
    const item=await api<T>(path,{signal});
    onChange?.(item);
    if(!active.includes(item.status)) return item;
    await new Promise(resolve=>setTimeout(resolve,850));
    signal.throwIfAborted();
  }
}
