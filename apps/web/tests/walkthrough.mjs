/** 仅由隔离的合成演示启动，沿用本轮浏览器身份，录制正文，不写出登录状态。 */
import assert from "node:assert/strict";
import { writeFileSync } from "node:fs";
import { join } from "node:path";

export async function recordWalkthrough(browser,owner,{d,btn,go,label,fixed,visible,width,output}){
  const viewport={width:1600,height:804};
  const context=await browser.newContext({
    storageState:await owner.context().storageState(),locale:"zh-CN",viewport,
    recordVideo:{dir:output,size:viewport},acceptDownloads:false,
  });
  const marks=[];
  let page,start,video;
  // 人为停留只用于观众阅读。所有状态都要先等真实数据与图像就绪。
  const hold=async (title,text,ms=5200)=>{
    await width(page);
    marks.push({at:Math.round(performance.now()-start),title,text});
    await page.waitForTimeout(ms);
  };
  try {
    page=await context.newPage();
    page.setDefaultTimeout(35000);
    video=page.video();
    start=performance.now();
    await page.goto(fixed());
    const snapshot=page.locator(".snapshot");
    await snapshot.getByTitle(d.manifest,{exact:true}).waitFor();
    await page.locator(".dataset .preview img").first().evaluate(el=>el.decode());
    await hold("01  固定快照","先选数据集和分支。右侧详情与顶部短标识指向同一个提交。",5800);
    await label(page,"选择分支").selectOption(d.work);
    await page.waitForURL(u=>u.searchParams.get("commit")===d.root);
    await snapshot.getByTitle(d.root,{exact:true}).waitFor();
    await hold("01  独立分支","审阅分支保留在早期快照，主分支已经继续演进。",4200);
    await label(page,"选择分支").selectOption(d.ref);
    await snapshot.getByTitle(d.manifest,{exact:true}).waitFor();
    await go(page,1);
    await visible(page,"预览通过");
    await hold("02  暂存审阅","先核对候选成员与异常汇总，再按需展开变更。",4400);
    await btn(page,"展开明细").click();
    await page.locator("#review-table tbody tr").nth(1).waitFor();
    await page.locator("#review-table").scrollIntoViewIfNeeded();
    await hold("02  复核修改","同一工作区可以只暂存一项，其余编辑继续保留。");
    await go(page,2);
    await label(page,"选择基准版本").selectOption(d.root);
    await page.waitForFunction(()=>document.querySelectorAll(".screen img").length===2);
    await page.locator(".screen img").evaluateAll(nodes=>Promise.all(nodes.map(n=>n.decode())));
    await hold("03  影像对比","左右同时读取两个版本的合成切片。相同对象标识可以对应不同像素。",6200);
    await label(page,"窗宽窗位").selectOption({label:"软组织 400 / 40"});
    await page.waitForFunction(()=>[...document.querySelectorAll(".screen img")].every(
      e=>e.src.includes("width=400")&&e.complete&&e.naturalWidth));
    await hold("03  同步调窗","切换同一窗宽与窗位，比较像素差异，原文件保持不变。",3900);
    await label(page,"窗宽窗位").selectOption({label:"自动调窗"});
    await label(page,"选择对象").selectOption(d.volume);
    await label(page,"选择标注叠加").selectOption(d.mask);
    await visible(page,"目标与空间配准已核对");
    await page.locator("img.overlay-mask").evaluate(e=>e.decode());
    await hold("03  标注配对","只有目标、质检和网格检查满足条件，才显示配对的掩码。");
    await go(page,3);
    await label(page,"固定快照").selectOption(d.parent);
    await visible(page,"已完成发布");
    await page.locator("button[title^='0x']").first().waitFor();
    await hold("04  发布存证","V2 已在隔离的 Besu 测试链上确认，可以核对交易回执和版本承诺。",6100);
    await label(page,"固定快照").selectOption(d.commit);
    await visible(page,"尚未生成");
    await hold("04  版本边界","回到 V3。新快照并未发布，不能沿用上一版的回执。",4600);
    await go(page,4);
    await visible(page,"浏览器重算一致");
    await page.locator(".result-head strong").filter({hasText:"PASS"}).waitFor();
    await hold("05  完整性核验","V3 的全量核验使用本地快照，核对历史证据和目标文件字节。");
    await btn(page,"整病例").click();
    await visible(page,"浏览器重算一致");
    await page.locator(".proof-foot").scrollIntoViewIfNeeded();
    await hold("05  成员证明","整病例抽检重算分片与上层证明。它不能代替全量文件核验。");
    await go(page,5);
    const experiment=page.locator(".impact-item.experiments").first();
    await experiment.waitFor();
    await hold("06  合规追溯","从病例定位受影响的分支、版本和实验，评估撤回范围。");
    await experiment.click();
    await page.getByRole("dialog").getByTitle(d.parent,{exact:true}).waitFor();
    await hold("06  冻结输入","实验保存登记时的输入身份和子集。分支推进不改变已登记的输入。");
    await btn(page,"打开固定快照").click();
    await snapshot.getByTitle(d.parent,{exact:true}).waitFor();
    await hold("06  回到原版","从实验返回当时使用的 V2，完成从版本到实验再到版本的追溯。",5900);
    assert.equal(await label(page,"固定快照").inputValue(),d.parent);
    marks.push({at:Math.round(performance.now()-start),title:"",text:""});
  } finally {await context.close();}
  await video.saveAs(join(output,"walkthrough.webm"));
  await video.delete();
  writeFileSync(join(output,"chapters.json"),JSON.stringify(marks,null,2)+"\n","utf8");
  console.log("合成演示实录完成",marks.length-1,"段");
}
