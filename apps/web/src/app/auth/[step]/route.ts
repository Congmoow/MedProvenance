import { createHash, randomBytes } from "node:crypto";
import { NextRequest, NextResponse } from "next/server";
import { appOrigin, assertTransport, authCookie, endpoint, failure, session } from "@/lib/server";
import type { components } from "@/lib/api-schema";

type Context = { params: Promise<{ step: string }> };

async function json(url: URL, init?: RequestInit) {
  const response = await fetch(url, { ...init, redirect: "error", cache: "no-store", signal: AbortSignal.timeout(8000) });
  if (!response.ok) throw new Error("认证请求被拒绝。");
  return response.json();
}

export async function GET(request: NextRequest, ctx: Context) {
  const { step } = await ctx.params;
  const origin = appOrigin(request);
  const callback = new URL("/auth/callback", origin);
  const options = { httpOnly: true, secure: origin.protocol === "https:", sameSite: "lax" as const, path: "/" };
  try {
    const cfg: components["schemas"]["AuthConfiguration"] = await json(new URL("auth/configuration", endpoint()));
    const issuer = new URL(cfg.issuer);
    assertTransport(issuer);
    const metadata = await json(new URL(cfg.issuer.replace(/\/$/, "") + "/.well-known/openid-configuration"));
    if (metadata.issuer !== cfg.issuer) throw new Error("签发方不符。");
    const authorize = new URL(metadata.authorization_endpoint);
    const exchange = new URL(metadata.token_endpoint);
    if (authorize.origin !== issuer.origin || exchange.origin !== issuer.origin) throw new Error("端点不匹配。");
    if (step === "login") {
      const verifier = randomBytes(48).toString("base64url");
      const state = randomBytes(32).toString("base64url");
      const incoming = request.nextUrl.searchParams.get("return") ?? "";
      const destination = incoming.startsWith("/?") ? incoming.slice(0, 1024) : "/";
      authorize.search = new URLSearchParams({
        response_type: "code", client_id: cfg.client_id, redirect_uri: callback.href, state, scope: "openid profile",
        code_challenge_method: "S256", code_challenge: createHash("sha256").update(verifier).digest("base64url"),
      }).toString();
      const dev = process.env.MVM_WEB_DEV_USER;
      if (dev && issuer.hostname === "127.0.0.1" && ["dev", "test"].includes(metadata.mvm_mock_env)) {
        authorize.searchParams.set("dev_user", dev);
      }
      const result = NextResponse.redirect(authorize);
      result.cookies.set(authCookie, JSON.stringify({ verifier, state, destination }), { ...options, maxAge: 300 });
      return result;
    }
    if (step !== "callback") return failure(404, "NOT_FOUND", "未知的认证操作。");
    const nonce = JSON.parse(request.cookies.get(authCookie)?.value || "{}");
    const code = request.nextUrl.searchParams.get("code");
    if (!code || !nonce.verifier || !nonce.state || request.nextUrl.searchParams.get("state") !== nonce.state) {
      throw new Error("认证状态失效。");
    }
    const data = await json(exchange, {
      method: "POST",
      body: new URLSearchParams({
        grant_type: "authorization_code", client_id: cfg.client_id, redirect_uri: callback.href,
        code_verifier: nonce.verifier, code,
      }),
    });
    if (typeof data.access_token !== "string" || !data.access_token || data.token_type?.toLowerCase() !== "bearer") {
      throw new Error("访问凭据无效。");
    }
    await json(new URL("users/me", endpoint()), { headers: { Authorization: "Bearer " + data.access_token } });
    const result = NextResponse.redirect(new URL(nonce.destination?.startsWith("/?") ? nonce.destination : "/", origin));
    result.cookies.delete(authCookie);
    result.cookies.set(session, data.access_token, { ...options, maxAge: Math.min(3600, Number(data.expires_in) || 600) });
    return result;
  } catch {
    const result = NextResponse.redirect(new URL("/?auth=failed", origin));
    result.cookies.delete(authCookie);
    result.cookies.delete(session);
    return result;
  }
}

export async function POST(request: NextRequest, ctx: Context) {
  const origin = appOrigin(request);
  if ((await ctx.params).step !== "logout" || request.headers.get("origin") !== origin.origin) {
    return failure(403, "FORBIDDEN", "无法完成退出。");
  }
  const result = new NextResponse(null, {status:204,headers:{"Cache-Control":"no-store"}});
  result.cookies.delete(session);
  result.cookies.delete(authCookie);
  result.headers.set("Clear-Site-Data", '"cache"');
  return result;
}
