// 使用真实本机服务和合成对象验证按修订分页，禁止记录 Cookie 和接口原文。
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { chromium } from "playwright";

const { url, dataset, workspace, selected, output } = JSON.parse(readFileSync(0, "utf8"));
assert.match(url, /^http:\/\/127\.0\.0\.1:\d+$/);
const browser = await chromium.launch();
const page = await browser.newPage({ locale: "zh-CN", viewport: { width: 1488, height: 1058 } });
page.setDefaultTimeout(18000);
const button = name => page.getByRole("button", { name, exact: true });
const capture = name => page.screenshot({ path: join(output, name + ".png"), animations: "disabled", fullPage: true });
const changes = [];
const stageReads = [];
const errors = [];
page.on("pageerror", error => errors.push(error.name));
page.on("request", request => {
  const u = new URL(request.url());
  if (request.method() !== "GET") return;
  if (u.pathname.endsWith("/changes")) changes.push([u.searchParams.get("limit"), request.headers().accept]);
  if (u.pathname.endsWith("/staging")) stageReads.push(u.pathname);
});
async function waitForRows(n) {
  await page.waitForFunction(size => document.querySelectorAll("#review-table tbody tr").length === size, n);
}
try {
  await page.goto(url);
  await page.getByRole("link", { name: "登录" }).click();
  await button("用户菜单").waitFor();
  await page.goto(url + "/?" + new URLSearchParams({ dataset, workspace, view: "1" }));
  await button("展开明细").waitFor();
  const scope = page.locator(".allocation");
  const total = await scope.innerText();
  assert.ok(total.includes("107") && total.includes(String(selected)));
  await page.locator(".anomaly").first().waitFor();
  const locate = page.getByRole("button", {name:/^定位对象/});
  assert.equal(await locate.count(), 3);
  assert.equal(changes.length, 0);
  assert.equal(stageReads.length, 0);
  await capture("review-collapsed");
  await button("展开其余 17 个样本").click();
  assert.equal(await locate.count(), 20);
  await button("收起样本").click();
  await button("展开明细").click();
  await waitForRows(50);
  await button("选择本页").click();
  await button("暂存所选 (50)").waitFor();
  await button("下一页").click();
  await page.getByText("第 2 页，共 3 页").waitFor();
  assert.equal(await page.locator("tbody input:checked").count(), 0);
  await button("下一页").click();
  await waitForRows(7);
  await button("选择本页").click();
  await button("暂存所选 (57)").waitFor();
  await capture("review-last-page");
  await button("上一页").click();
  await waitForRows(50);
  await button("QC_WORKER").click();
  await button("curation").click();
  await waitForRows(107 - selected);
  assert.equal(await scope.innerText(), total);
  assert.equal(await page.locator("tbody input:checked").count(), 0);
  await button("选择本组").click();
  assert.equal(await page.locator("tbody input:checked").count(), 107 - selected);
  await page.getByRole("button", { name: /^定位对象/ }).first().click();
  await waitForRows(1);
  await button("返回全部变更").click();
  await waitForRows(50);
  await page.setViewportSize({width: 390, height: 844});
  await button("下一页").waitFor();
  const bounds = await page.evaluate(() => [document.documentElement.scrollWidth, innerWidth]);
  assert.ok(bounds[0] <= bounds[1]+1, "窄屏视图横向溢出");
  assert.ok(await page.locator("#review-table .table-scroll").evaluate(
    el => el.scrollWidth <= el.clientWidth+1), "窄屏下审阅表应完整显示状态列");
  await capture("review-mobile");
  await page.setViewportSize({width: 1488,height:1058});
  await button("选择本组").click();
  const receipt = page.waitForResponse(r => r.request().method()==="POST" && new URL(r.url()).pathname.endsWith("/staging"));
  await button("暂存所选 (107)").click();
  const reply = await receipt;
  assert.equal(reply.headers()["content-type"].split(";")[0], "application/vnd.medprovenance.staging-receipt+json");
  const message = await reply.json();
  assert.ok(!("items" in message) && message.selected_object_count === 107);
  await button("展开明细").waitFor();
  assert.ok(changes.length >= 5 && changes.every(([size, media]) =>
    size==="50" && media==="application/vnd.medprovenance.workspace-review+json"));
  assert.deepEqual(stageReads, []);
  assert.deepEqual(errors, []);
  console.log("正式门户审阅通过，折叠时明细零请求，分页、定位、跨页选择、窄屏与整组暂存均通过");
} catch (error) {
  await capture("review-failed");
  throw error;
} finally {
  await browser.close();
}
