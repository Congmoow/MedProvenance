/** 只使用隔离环境的合成 CT。验证重建像素、质检轮询、跨用户授权和撤权。 */
import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { chromium } from "playwright";

const { dataset, ref, commit, target, slices, url, issuer, output } =
  JSON.parse(readFileSync(0, "utf8"));
for (const host of [url, issuer]) assert.match(host, /^http:\/\/127\.0\.0\.1:\d+$/);
const browser = await chromium.launch({ args: ["--enable-unsafe-swiftshader"] });
const button = (page, name) => page.getByRole("button", { name, exact: true });

async function login(asReviewer) {
  const context = await browser.newContext({
    locale: "zh-CN", viewport: { width: 1800, height: 1160 }, deviceScaleFactor: 1,
    acceptDownloads: false, serviceWorkers: "block",
  });
  await context.route("**/*", route =>
    [url, issuer].includes(new URL(route.request().url()).origin) ? route.continue() : route.abort());
  const page = await context.newPage();
  page.setDefaultTimeout(40000);
  await page.goto(url);
  const link = page.getByRole("link", { name: "登录" });
  if (asReviewer) {
    const auth = await page.request.get(new URL(await link.getAttribute("href"), url).href, { maxRedirects: 0 });
    const address = new URL(auth.headers().location);
    assert.equal(address.origin, issuer);
    assert.equal(address.pathname, "/oauth/authorize");
    assert.equal(address.searchParams.get("code_challenge_method"), "S256");
    address.searchParams.set("dev_user", "reviewer-1");
    await page.goto(address.href);
  } else {
    await link.click();
  }
  await button(page, "用户菜单").waitFor();
  const me = await (await page.request.get(url + "/api/v1/users/me")).json();
  assert.equal(me.platform_role, asReviewer ? "REVIEWER" : "DATA_STEWARD");
  return { page, id: me.id };
}

async function pixels(areas, count) {
  const until = Date.now() + 25000;
  while (Date.now() < until) {
    const seen = await areas.evaluateAll(elements => elements.map(canvas => {
      const readback = document.createElement("canvas");
      readback.width = 120;
      readback.height = 100;
      const ctx = readback.getContext("2d");
      ctx.drawImage(canvas, 0, 0, 120, 100);
      const data = ctx.getImageData(0, 0, 120, 100).data;
      let foreground = 0, color = 0;
      for (let i = 0; i < data.length; i += 4) {
        if (data[i] > 32) foreground++;
        if (data[i] - data[i + 2] > 10) color++;
      }
      return { foreground, color };
    }));
    if (seen.length === count && seen.every(p => p.foreground > 150 && p.foreground < 11000)
        && seen.filter(p => p.color > 100).length === count - 3) return;
    await new Promise(resolve => setTimeout(resolve, 250));
  }
  throw new Error("合成 CT 未绘制完整的正交切面或彩色体绘制");
}

try {
  const { page: owner } = await login(false);
  const { page, id } = await login(true);
  const members = url + "/api/v1/datasets/" + dataset + "/members";
  const headers = () => ({ Origin: url, "Idempotency-Key": randomUUID() });
  const grant = await owner.request.post(members, { headers: headers(), data: { user_id: id, role: "REVIEWER" } });
  assert.equal(grant.status(), 200);
  await page.goto(url + "/?" + new URLSearchParams({ dataset, ref, commit, view: "2" }));
  // 修订后默认出现双窗。单独打开当前版本，确保观测到的所有请求均来自该快照。
  await page.getByLabel("选择基准版本", { exact: true }).selectOption("");
  await page.getByLabel("选择对象", { exact: true }).selectOption(target);
  const view = "/api/v1/datasets/" + dataset + "/commits/" + commit + "/objects/" + target + "/viewer";
  const isStudy = r => new URL(r.url()).pathname.startsWith("/ohif-study/");
  const isUpdate = r => new URL(r.url()).pathname === view && r.ok();
  const loading = page.waitForResponse(r => isStudy(r) && r.ok());
  const downloaded = new Set();
  let opens = 0;
  page.on("response", r => {
    if (isStudy(r)) opens++;
    if (r.ok() && new URL(r.url()).pathname.startsWith("/api/v1/downloads/")) downloaded.add(r.url());
  });
  await button(page, "OHIF MPR").click();
  const index = await (await loading).json();
  const instances = index.studies[0].series[0].instances;
  assert.equal(instances.length, slices);
  const expected = instances.map(row => row.url.replace(/^dicomweb:/, ""));
  assert.ok(expected.every(address => new URL(address).origin === url));
  assert.equal(new Set(expected).size, slices);
  const frame = page.frameLocator("iframe.ohif");
  const areas = frame.locator("canvas.cornerstone-canvas:visible");
  await areas.first().waitFor();
  await frame.getByText("Confirm and hide", { exact: true }).click();
  async function layout(name, count) {
    await frame.locator("[data-cy='layout-button'], [data-testid='layout-button']").first().click();
    await frame.getByText(name, { exact: true }).click();
    await areas.nth(count - 1).waitFor();
    await pixels(areas, count);
  }
  await layout("多平面重建", 3);
  const first = await (await page.waitForResponse(isUpdate)).json();
  assert.equal(first.qc_status, "PENDING");
  assert.equal(first.commit_id, commit);
  await pixels(areas, 3);
  await page.screenshot({ path: join(output, "ct-mpr.png"), animations: "disabled", fullPage: true });
  await layout("三维四窗", 4);
  const second = await (await page.waitForResponse(isUpdate)).json();
  assert.equal(second.qc_status, "PENDING");
  assert.ok(first.dicom_json_url !== second.dicom_json_url);
  await pixels(areas, 4);
  assert.equal(opens, 1);
  assert.equal(expected.filter(address => downloaded.has(address)).length, slices);
  await page.screenshot({ path: join(output, "ct-3d.png"), animations: "disabled", fullPage: true });
  const revoke = await owner.request.delete(members + "/" + id, { headers: headers() });
  assert.equal(revoke.status(), 200);
  await page.locator("iframe.ohif").waitFor({ state: "detached", timeout: 25000 });
  assert.equal((await page.request.get(expected[0])).status(), 404);
  assert.equal(await page.locator(".screen canvas, .screen img").count(), 0);
  console.log("CT 重建通过，24 张切片、三平面与四窗像素、跨轮询保留布局、撤权后清屏和旧地址拒绝");
} finally {
  await browser.close();
}
