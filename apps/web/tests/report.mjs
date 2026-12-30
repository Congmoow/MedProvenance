/** 差异来自隔离 API，测试会主动切换到另一病例，避免用首条默认选择冒充定位。 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

export async function checkReport(owner,{d,url,login,btn,label,visible,fixed,capture,width}){
  const page=await login("reviewer-1");
  const at=async status=>page.locator(".result-head strong").filter({hasText:status})
    .waitFor({timeout:45000});
  const panel=page.getByRole("region",{name:"文件差异"});
  const ticket=async id=>{
    const res=await page.request.get(url+"/api/v1/verification/"+id);
    assert.equal(res.status(),200);
    const row=await res.json();
    assert.equal(row.id,id);
    assert(row.report_download_url.startsWith("/api/v1/downloads/"));
    return row.report_download_url;
  };
  await page.goto(fixed(4));
  await at("FILE_MISMATCH");
  const old=await ticket(d.verification);
  await panel.waitFor();
  const firstChanged=await panel.getByText("FILE_MISMATCH",{exact:true}).isVisible();
  if(firstChanged)await btn(page,"下一项差异").click();
  await panel.getByText("ACCESS_DENIED",{exact:true}).waitFor();
  await panel.getByText(/未取得原文/).waitFor();
  await btn(page,firstChanged?"上一项差异":"下一项差异").click();
  for(const value of [d.target,d.expected,d.actual]){
    await panel.getByTitle(value,{exact:true}).waitFor();
  }
  await page.setViewportSize({width:390,height:844});
  await width(page);
  await capture(page,"difference-mobile");
  await page.setViewportSize({width:1488,height:1058});
  const select=label(page,"抽检病例");
  const ids=await select.locator("option").evaluateAll(items=>items.map(item=>item.value));
  assert.equal(ids.length,2);
  await select.selectOption(ids.find(id=>id!==d.case));
  await btn(page,"整病例").click();
  await btn(page,"定位到抽检图").click();
  await panel.getByText(new RegExp(d.path)).first().waitFor();
  await visible(page,"浏览器重算一致");
  assert.equal(await select.inputValue(),d.case);
  assert.equal(await label(page,"抽检对象").inputValue(),d.target);
  assert.equal(await btn(page,"单切片").getAttribute("aria-pressed"),"true");
  await capture(page,"difference");
  await btn(page,"EVIDENCE_REPLAY 证据重放").click();
  await btn(page,"发起核验").click();
  await at("PASS");
  await visible(page,"查看文件差异");
  await capture(page,"evidence-warning");
  await btn(page,"查看文件差异").click();
  await at("FILE_MISMATCH");
  await btn(page,"发起核验").click();
  await at("PASS");
  await panel.waitFor({state:"detached"});
  const previous=page.locator("tr").filter({hasText:"FILE_MISMATCH"}).getByRole("button");
  await previous.click();
  await at("FILE_MISMATCH");
  const done=page.waitForEvent("download");
  await btn(page,"下载报告").click();
  const report=JSON.parse(readFileSync(await (await done).path(),"utf8"));
  assert.equal(report.verification_id,d.verification);
  assert.equal(report.files.find(f=>f.object_id===d.target).actual_sha256,d.actual);
  await owner.goto(fixed());
  await btn(owner,"数据集管理").click();
  await btn(owner,"成员").click();
  await owner.locator(".member-row").filter({has:owner.getByTitle(d.reviewer,{exact:true})})
    .getByRole("button",{name:"撤权"}).click();
  await owner.getByTitle(d.reviewer,{exact:true}).waitFor({state:"detached"});
  assert.equal((await page.request.get(url+old)).status(),404);
  await btn(page,"刷新状态").click();
  await visible(page,"快照不可用");
  assert.equal(await panel.count(),0);
  assert.equal(await page.getByTitle(d.expected,{exact:true}).count(),0);
  await page.context().close();
  console.log("Web 异常定位 PASS 两种差异、跨病例定位、历史警告、恢复核验、历史报告、撤权");
}
