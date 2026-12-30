import { NextRequest } from "next/server";
import { appOrigin, endpoint, failure, session } from "@/lib/server";

type Context = { params: Promise<{ segments: string[] }> };

async function proxy(request: NextRequest, context: Context) {
  const method = request.method;
  const token = request.cookies.get(session)?.value;
  if (!token) return failure(401, "UNAUTHENTICATED", "请先登录。");
  if (!["GET", "HEAD"].includes(method) && request.headers.get("origin") !== appOrigin(request).origin) {
    return failure(403, "FORBIDDEN", "写入请求来源不符。");
  }
  const { segments } = await context.params;
  if (segments.some((v) => !/^[a-zA-Z0-9._:-]+$/.test(v) || v === ".." || v === ".")) {
    return failure(404, "NOT_FOUND", "请求资源无效。");
  }
  const url = new URL(segments.join("/").replaceAll(":", "%3A"), endpoint());
  // 批量路径中的冒号属于预定义路由，路径已逐段校验，禁止绝对地址覆盖服务端配置。
  url.pathname = url.pathname.replaceAll("%3A", ":");
  url.search = request.nextUrl.search;
  const headers = new Headers({ Authorization: "Bearer " + token });
  for (const name of ["content-type", "idempotency-key", "range", "accept", "if-range"]) {
    const value = request.headers.get(name);
    if (value) headers.set(name, value);
  }
  try {
    const init: RequestInit & { duplex: "half" } = {
      method, headers, redirect: "error", cache: "no-store", signal: request.signal,
      body: method === "GET" || method === "HEAD" ? undefined : request.body, duplex: "half",
    };
    const upstream = await fetch(url, init);
    const returned = new Headers({ "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff" });
    for (const name of ["content-type", "content-disposition", "content-range", "accept-ranges", "retry-after"]) {
      const value = upstream.headers.get(name);
      if (value) returned.set(name, value);
    }
    return new Response(upstream.body, { status: upstream.status, headers: returned });
  } catch {
    return failure(503, "DEPENDENCY_UNAVAILABLE", "业务服务暂不可用。");
  }
}

export { proxy as GET, proxy as POST, proxy as PATCH, proxy as DELETE, proxy as HEAD };
