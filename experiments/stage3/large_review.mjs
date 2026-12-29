// 真实样本只检查请求边界和聚合数。不采集 DOM 文本、影像、追踪文件或屏幕截图。
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

const { chromium } = createRequire(resolve("package.json"))("playwright");
const { url, issuer, workspace, dataset, rows, approved, pending } = JSON.parse(readFileSync(0, "utf8"));
for (const endpoint of [url, issuer]) assert.match(endpoint, /^http:\/\/127\.0\.0\.1:\d+$/);
const browser = await chromium.launch();
try {
  const context = await browser.newContext({
    locale: "zh-CN", viewport: { width: 1488, height: 1058 }, acceptDownloads: false, serviceWorkers: "block",
  });
  await context.route("**/*", route => [url, issuer].includes(new URL(route.request().url()).origin)
    ? route.continue() : route.abort());
  const page = await context.newPage();
  page.setDefaultTimeout(600000);
  const button = name => page.getByRole("button", { name, exact: true });
  await page.goto(url);
  await page.getByRole("link", { name: "登录" }).click();
  await button("用户菜单").waitFor();
  const detailRequests = [];
  let stageReads = 0;
  page.on("request", r => {
    const path = new URL(r.url()).pathname;
    if (path.endsWith("/changes")) detailRequests.push(Number(new URL(r.url()).searchParams.get("limit")));
    if (path.endsWith("/staging")) stageReads++;
  });
  await page.goto(url + "/?" + new URLSearchParams({ dataset, workspace, view: "1" }));
  await button("展开明细").waitFor();
  const summary = (await page.locator(".allocation").innerText()).replace(/[,\s]/g, "");
  assert.ok(summary.includes("全部变更" + rows) && summary.includes("预计成员" + rows));
  assert.ok(summary.includes("自动通过" + approved + "份") && summary.includes("待复核" + pending + "份"));
  assert.equal(detailRequests.length, 0);
  await button("展开明细").click();
  const tr = page.locator("#review-table tbody tr");
  await tr.nth(49).waitFor();
  assert.equal(await tr.count(), 50);
  await button("下一页").click();
  await page.getByText("第 2 页，共 " + Math.ceil(rows / 50) + " 页", { exact: true }).waitFor();
  assert.equal(await tr.count(), 50);
  assert.deepEqual(detailRequests, [50, 50]);
  assert.equal(stageReads, 0);
  await context.close();
  console.log(JSON.stringify({ folded_requests: 0, page_requests: detailRequests, full_stage_reads: stageReads }));
} finally {
  await browser.close();
}
