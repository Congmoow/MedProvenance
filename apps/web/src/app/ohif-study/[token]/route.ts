import { NextRequest, NextResponse } from "next/server";
import { appOrigin, endpoint, failure, session } from "@/lib/server";

type Study = {series:{instances:{url:string}[]}[]};

export async function GET(request:NextRequest,ctx:{params:Promise<{token:string}>}) {
  const {token}=await ctx.params;
  const auth=request.cookies.get(session)?.value;
  if(!auth||!/^[\w-]+$/.test(token))return failure(401,"UNAUTHENTICATED","请重新登录。");
  const result=await fetch(new URL("downloads/"+token,endpoint()),{
    headers:{Authorization:"Bearer "+auth},cache:"no-store",redirect:"error"
  });
  if(!result.ok)return failure(result.status,"NOT_FOUND","无法读取这个固定版本。");
  const body:{studies:Study[]}=await result.json();
  if(!Array.isArray(body.studies))return failure(422,"VALIDATION_ERROR","无效的影像索引。");
  for (const study of body.studies)for(const series of study.series)for(const image of series.instances){
    if(!image.url.startsWith("/api/v1/downloads/"))return failure(422,"VALIDATION_ERROR","无效的实例地址。");
    image.url="dicomweb:"+new URL(image.url,appOrigin(request)).href;
  }
  return NextResponse.json(body,{headers:{"Cache-Control":"private, no-store"}});
}
