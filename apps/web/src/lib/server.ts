import { NextRequest, NextResponse } from "next/server";
import { randomUUID } from "node:crypto";

export const session = "mvm_session";
export const authCookie = "mvm_authorization";

export function endpoint(): URL {
  const base = new URL(process.env.MVM_API_URL || "http://127.0.0.1:8000/api/v1/");
  if (!base.pathname.endsWith("/")) base.pathname += "/";
  assertTransport(base);
  return base;
}

export function assertTransport(url: URL) {
  if (url.protocol === "https:") return;
  if (url.protocol !== "http:" || !["localhost", "127.0.0.1", "[::1]"].includes(url.hostname)) {
    throw new Error("远程服务要求 HTTPS。");
  }
}

export function appOrigin(request: NextRequest): URL {
  const origin = new URL(process.env.MVM_WEB_ORIGIN || request.nextUrl.origin);
  assertTransport(origin);
  if (!process.env.MVM_WEB_ORIGIN && !["127.0.0.1", "localhost", "[::1]"].includes(origin.hostname)) {
    throw new Error("请固定门户地址。");
  }
  return origin;
}

export function failure(status: number, code: string, message: string) {
  return NextResponse.json({ code, message, request_id: randomUUID() }, {
    status, headers: { "Cache-Control": "private, no-store" },
  });
}
