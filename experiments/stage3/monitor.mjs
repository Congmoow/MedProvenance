// 仅访问本次回环仪表盘，不向第三方发送凭据或测试记录。
import { createRequire } from "node:module";
import { resolve } from "node:path";
import { readFileSync } from "node:fs";
import assert from "node:assert/strict";

const { chromium } = createRequire(resolve("package.json"))("playwright");
const { url, password, path } = JSON.parse(readFileSync(0, "utf8"));
assert.match(url, /^http:\/\/127\.0\.0\.1:\d+$/);
const browser = await chromium.launch();
try {
  const context = await browser.newContext({
    viewport: { width: 1580, height: 976 },
    deviceScaleFactor: 1,
    locale: "zh-CN",
  });
  const login = await context.request.post(url + "/login", {
    data: { user: "mvm_observer", password },
    maxRedirects: 0,
  });
  assert.equal(login.status(), 200, "Grafana 本机测试会话建立失败");
  await context.route("**/*", route =>
    new URL(route.request().url()).origin === url ? route.continue() : route.abort());
  const page = await context.newPage();
  await page.goto(url + "/d/mvm-operations/operations?from=now-1m&to=now&kiosk&theme=light");
  assert.equal(new URL(page.url()).pathname.startsWith("/d/mvm-operations/"), true);
  const panels = ["业务调用次数", "操作平均耗时", "各阶段最近 5 分钟 P95",
    "各阶段失败比例", "QBFT 节点可达性", "被拒绝的观测记录"];
  for (const title of panels) {
    await page.getByText(title, { exact: true }).first().waitFor({ timeout: 40000 });
  }
  await page.waitForFunction(() => document.querySelectorAll("canvas").length >= 4);
  await page.waitForFunction(() => document.body.innerText.match(/在线/g)?.length === 4);
  for (const index of [1, 2, 3, 4]) {
    const label = page.getByText("besu-node-" + index + ":9545", { exact: true }).first();
    assert.ok(await label.evaluate(el => parseFloat(getComputedStyle(el).fontSize)) >= 12);
  }
  await page.evaluate(() => document.fonts.ready);
  await page.screenshot({ path, animations: "disabled" });
} finally {
  await browser.close();
}
