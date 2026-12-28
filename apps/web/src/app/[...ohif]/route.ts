import { NextRequest, NextResponse } from "next/server";
import { appOrigin, assertTransport, failure, session } from "@/lib/server";

// 仅转发本机受信查看器的静态资源。业务 Cookie 和访问令牌永远不会发送到影像工具容器。
export async function GET(request:NextRequest, ctx:{params:Promise<{ohif:string[]}>}) {
  const {ohif}=await ctx.params;
  const path=ohif.join("/");
  const denied=()=>failure(404,"NOT_FOUND","未找到该资源。");
  if(!request.cookies.get(session))return denied();
  const upstream=process.env.MVM_OHIF_URL;
  if(!upstream)return failure(503,"DEPENDENCY_UNAVAILABLE","OHIF 服务尚未配置。");
  if(path==="init-service-worker.js")return new Response("",{headers:{"content-type":"application/javascript"}});
  if(path==="app-config.js")return new Response(
    "window.config = "+JSON.stringify({
      routerBasename:"/",showStudyList:false,showWarningMessageForCrossOrigin:false,
      showCPUFallbackMessage:true,showLoadingIndicator:true,extensions:[],modes:[],
      defaultDataSourceName:"dicomjson",
      dataSources:[{namespace:"@ohif/extension-default.dataSourcesModule.dicomjson",sourceName:"dicomjson",
        configuration:{friendlyName:"MedProvenance",name:"json"}}],
    })+";",{headers:{"content-type":"application/javascript","Cache-Control":"no-store"}});
  const origin=appOrigin(request);
  const viewer=path==="viewer/dicomjson";
  if(viewer){
    const url=new URL(request.nextUrl.searchParams.get("url")||"/",origin);
    if(url.origin!==origin.origin||!/^\/ohif-study\/[\w-]+$/.test(url.pathname))return denied();
  } else if(!/^([A-Za-z0-9_-]+\/)*[a-zA-Z0-9_.-]+\.(js|json|wasm|css|svg|ico|png|jpg|woff2?|ttf)$/.test(path))return denied();
  const target=new URL(upstream);
  assertTransport(target);
  try{
    const result=await fetch(new URL(viewer?"/index.html":"/"+path,target),{redirect:"error",cache:"no-store"});
    if(!result.ok)return denied();
    const headers=new Headers({
      "Content-Type":result.headers.get("content-type")||"application/octet-stream",
      "Cross-Origin-Resource-Policy":"same-origin",
      "Cache-Control":"no-store",
      "Referrer-Policy":"no-referrer",
      "Content-Security-Policy":"default-src 'self' blob: data:; script-src 'self' 'unsafe-inline' 'wasm-unsafe-eval' blob:; style-src 'self' 'unsafe-inline'; connect-src 'self' blob: data:; frame-ancestors 'self'; object-src 'none'",
    });
    return new NextResponse(result.body,{headers});
  }catch{return failure(503,"DEPENDENCY_UNAVAILABLE","OHIF 服务暂不可用。");}
}
