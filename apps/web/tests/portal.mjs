/** 真实 Next.js 与隔离集群的合成数据验收。仅接受本轮回环地址。 */
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { chromium } from "playwright";

const {data:d,url,issuer,chain,output,section,recording}=JSON.parse(readFileSync(0,"utf8").replace(/^\uFEFF/,""));
for(const host of [url,issuer])assert.match(host,/^http:\/\/127\.0\.0\.1:\d+$/);
const browser=await chromium.launch({args:["--enable-unsafe-swiftshader"]});
const errors=[];
const screens=["数据集总览","暂存审阅","影像对比","发布存证","完整性核验","合规与实验"];
const btn=(page,name)=>page.getByRole("button",{name,exact:true});
const label=(page,name)=>page.getByLabel(name,{exact:true});
const visible=(page,text)=>page.getByText(text,{exact:true}).first().waitFor({state:"visible"});
const fixed=(view=0,commit=d.commit)=>url+"/?"+new URLSearchParams({dataset:d.dataset,ref:d.ref,commit,view});
const atDesktop={width:1488,height:1058};
const capture=async(page,name)=>{
  if(output)await page.screenshot({path:join(output,name+".png"),animations:"disabled",fullPage:true});
};
async function width(page){
  const bounds=await page.evaluate(()=>[document.documentElement.scrollWidth,window.innerWidth]);
  assert(bounds[0]<=bounds[1]+1,JSON.stringify([await page.title(),bounds]));
}
async function go(page,i){
  if(await btn(page,"打开导航").isVisible())await btn(page,"打开导航").click();
  await btn(page.locator("aside nav"),screens[i]).click();
  await page.getByRole("heading",{name:screens[i],exact:true}).first().waitFor();
}
async function login(role="steward-1"){
  const context=await browser.newContext({locale:"zh-CN",viewport:atDesktop,acceptDownloads:true});
  const page=await context.newPage();
  page.setDefaultTimeout(14000);
  page.on("pageerror",error=>errors.push(error.name+": "+error.message.split("http")[0].slice(0,115)));
  page.on("response",r=>{
    if(r.status()>=500 && !r.headers()["x-mvm-fixture"]) {
      const path=new URL(r.url()).pathname;
      errors.push(r.status()+" "+path.replace(/[\w-]{40,}/g,"…"));
    }
  });
  // 只在隔离身份服务的授权端点选择预置角色。令牌仍由服务签发，门户必须完成 PKCE。
  await page.goto(url);
  const link=page.getByRole("link",{name:"登录"});
  if(role==="steward-1")await link.click();
  else {
    const auth=await page.request.get(new URL(await link.getAttribute("href"),url).href,{maxRedirects:0});
    const target=new URL(auth.headers().location);
    assert.equal(target.origin,issuer);
    assert.equal(target.pathname,"/oauth/authorize");
    assert.equal(target.searchParams.get("code_challenge_method"),"S256");
    target.searchParams.set("dev_user",role);
    await page.goto(target.href);
  }
  await btn(page,"用户菜单").waitFor();
  const me=await (await page.request.get(url+"/api/v1/users/me")).json();
  const roles={"steward-1":"DATA_STEWARD","sysadmin-1":"SYS_ADMIN","researcher-1":"RESEARCHER","reviewer-1":"REVIEWER"};
  assert.equal(me.platform_role,roles[role]);
  const cookie=(await context.cookies()).find(c=>c.name==="mvm_session");
  assert(cookie?.httpOnly);
  assert.equal(await page.evaluate(()=>document.cookie.includes("mvm_session")),false);
  return page;
}

async function overview(page){
  await page.locator(".snapshot").waitFor();
  const selection=new URL(page.url()).searchParams;
  for(const key of ["dataset","ref","commit"])assert.equal(selection.get(key),d[key],key);
  await page.locator(".snapshot").getByTitle(d.manifest,{exact:true}).waitFor();
  await page.locator(".dataset .preview img").first().evaluate(e=>e.decode());
  await capture(page,"overview");
  await label(page,"选择分支").selectOption(d.work);
  await page.waitForURL(u=>u.searchParams.get("commit")===d.root);
  await label(page,"选择分支").selectOption(d.ref);
  await page.waitForURL(u=>u.searchParams.get("commit")===d.commit);
  await label(page,"固定快照").selectOption(d.parent);
  await page.waitForURL(u=>u.searchParams.get("commit")===d.parent);
  await page.goBack();
  await page.waitForURL(u=>u.searchParams.get("commit")===d.commit);
  await page.locator(".snapshot").getByTitle(d.manifest,{exact:true}).waitFor();
  await page.goForward();
  await page.waitForURL(u=>u.searchParams.get("commit")===d.parent);
  await page.reload();
  await page.locator(".snapshot").getByTitle(d.parent,{exact:true}).waitFor();
  const card=page.locator(".dataset[aria-pressed=true]");
  assert.match(await card.locator(".release-line").innerText(),/主分支\s*·\s*V3/);
  assert.equal(await page.locator(".snapshot .version-label").innerText(),"V2");
  assert.match(await label(page,"固定快照").locator("option:checked").innerText(),/^V2 · /);
  await card.click();
  await btn(page,"main").click();
  assert.equal(await label(page,"固定快照").inputValue(),d.parent);
  await btn(page,"清单详情").click();
  await visible(page,"scan/phantom.dcm");
  await page.keyboard.press("Escape");
  await page.getByRole("combobox",{name:"选择数据集"}).selectOption(d.other);
  await visible(page,"该分支尚无版本");
  assert.equal(await page.locator(".snapshot").count(),0);
  await page.getByRole("combobox",{name:"选择数据集"}).selectOption(d.dataset);
  await page.locator(".snapshot").getByTitle(d.manifest,{exact:true}).waitFor();
  console.log("Web 总览通过 · 固定快照、清单、分支切换、空分支");
}

async function staging(page){
  await go(page,1);
  await visible(page,"预览通过");
  const total=await page.locator(".allocation").innerText();
  assert.match(total,/待复核/);
  assert.match(await page.locator(".review-context").innerText(),/基准\s*V3/);
  await btn(page,"展开明细").click();
  await page.locator("tbody tr").nth(1).waitFor();
  assert.equal(await page.locator("tbody tr").count(),2);
  await btn(page,"QC_WORKER").click();
  await page.locator("tbody tr").first().waitFor();
  assert.equal(await page.locator("tbody tr").count(),1);
  await btn(page,"选择本组").click();
  assert.equal(await page.locator("tbody input:checked").count(),1);
  await btn(page,"curation").click();
  await visible(page,"当前筛选没有变更。");
  assert.equal(await page.locator("tbody tr").count(),0);
  assert.equal(await page.locator(".allocation").innerText(),total);
  await btn(page,"全部").click();
  await btn(page,"全部层").click();
  await page.locator("tbody tr").nth(1).waitFor();
  await capture(page,"staging");
  console.log("Web 暂存审阅通过 · 来源与逻辑层、选择和整体统计");
}

async function frames(page){
  await go(page,2);
  await label(page,"选择基准版本").selectOption(d.root);
  const images=page.locator(".screen img");
  await page.waitForFunction(()=>document.querySelectorAll(".screen img").length===2);
  await images.evaluateAll(nodes=>Promise.all(nodes.map(e=>e.decode())));
  const pixels=await images.evaluateAll(nodes=>nodes.map(e=>{
    const canvas=document.createElement("canvas");
    canvas.width=e.naturalWidth;canvas.height=e.naturalHeight;
    const ctx=canvas.getContext("2d");ctx.drawImage(e,0,0);
    return ctx.getImageData(0,0,canvas.width,canvas.height).data.reduce((n,x)=>n+x,0);
  }));
  assert.notEqual(pixels[0],pixels[1]);
  await label(page,"窗宽窗位").selectOption({label:"软组织 400 / 40"});
  await page.waitForFunction(()=>[...document.querySelectorAll(".screen img")].every(e=>e.src.includes("width=400")&&e.complete&&e.naturalWidth));
  await label(page,"窗宽窗位").selectOption({label:"自动调窗"});
  await btn(page,"放大").click();
  await visible(page,"125%");
  await btn(page,"缩小").click();
  await label(page,"窗宽窗位").selectOption({label:"软组织 400 / 40"});
  await btn(page,"放大").click();
  await btn(page,"重置缩放和调窗").click();
  await page.waitForFunction(()=>[...document.querySelectorAll(".screen img")].every(e=>
    !e.src.includes("width=400")&&e.parentElement.style.transform==="scale(1)"&&e.complete&&e.naturalWidth));
  assert(await btn(page,"重置缩放和调窗").isDisabled());
  await capture(page,"inspector");
  await label(page,"选择标注叠加").selectOption(d.mask);
  await page.getByText(/未确认唯一目标/).waitFor({timeout:50000});
  assert.equal(await page.locator("img.overlay-mask").count(),0);
  await label(page,"选择对象").selectOption(d.volume);
  await label(page,"选择标注叠加").selectOption(d.mask);
  await visible(page,"目标与空间配准已核对");
  await page.locator("img.overlay-mask").evaluate(e=>e.decode());
  await label(page,"滑动切片").press("End");
  await page.waitForFunction(()=>document.querySelector(".overlay-mask")?.src.endsWith("frame=23"));
  await capture(page,"mask");
  await label(page,"选择标注叠加").selectOption("");
  await btn(page,"NiiVue 3D").click();
  const webgl=page.locator("canvas");
  await webgl.waitFor();
  await page.waitForFunction(()=>document.querySelector(".screen canvas")?.width>300);
  await visible(page,"该版本不含此对象");
  await waitPixels(webgl);
  await capture(page,"volume");
  await label(page,"选择对象").selectOption(d.image);
  await btn(page,"OHIF 2D").click();
  await page.waitForFunction(()=>document.querySelectorAll("iframe.ohif").length===2);
  for(const iframe of await page.locator("iframe.ohif").all()) {
    const frame=iframe.contentFrame();
    const viewport=frame.locator("canvas.cornerstone-canvas:visible, [data-cy='viewport'] canvas:visible").first();
    await viewport.waitFor({timeout:30000});
    await waitPixels(viewport);
  }
  await capture(page,"ohif");
  await btn(page,"切片").click();
  console.log("Web 影像通过 · 同 UID 不同像素、窗宽窗位、NiiVue 与 OHIF 双版画布");
}

// 读取实际画布的 PNG，过滤仅挂载 canvas 但仍为空白的情况。
async function waitPixels(canvas){
  const until=Date.now()+18000;
  let bytes=0;
  do{
    const image=await canvas.screenshot({animations:"disabled",timeout:5000});
    bytes=image.length;
    if(bytes>17000)return;
    await new Promise(resolve=>setTimeout(resolve,250));
  }while(Date.now()<until);
  throw new Error("画布未绘制出测试体，采集字节 "+bytes);
}

async function evidence(page){
  await go(page,3);
  await visible(page,"尚未生成");
  await capture(page,"publication-empty");
  if(chain){
    await label(page,"固定快照").selectOption(d.parent);
    await visible(page,"已完成发布");
    await page.locator("button[title^='0x']").first().waitFor();
    await capture(page,"publication");
    await btn(page,"前往完整性核验").click();
    await visible(page,"浏览器重算一致");
    assert.equal(await label(page,"固定快照").inputValue(),d.parent);
    await go(page,3);
    await page.reload();
    await visible(page,"已完成发布");
    await label(page,"固定快照").selectOption(d.commit);
    await visible(page,"尚未生成");
  }
  await go(page,4);
  await visible(page,"浏览器重算一致");
  const band=page.locator(".proof-path .proof-step");
  await band.first().click();
  assert.equal(await band.first().getAttribute("aria-pressed"),"true");
  assert.match(await page.locator(".step-detail").innerText(),/兄弟哈希/);
  await btn(page,"下一处摘要").click();
  assert.equal(await band.first().getAttribute("aria-pressed"),"false");
  await btn(page,"整病例").click();
  await visible(page,"浏览器重算一致");
  assert.equal(await page.locator(".proof-size strong").innerText(),"0 B");
  await page.getByText(/这条路径无需兄弟哈希/).waitFor();
  await btn(page,"发起核验").click();
  await page.locator(".result-head strong").filter({hasText:"PASS"}).waitFor({timeout:45000});
  const job=page.waitForEvent("download");
  await btn(page,"下载报告").click();
  const file=await job;
  assert.equal(await file.failure(),null);
  const report=JSON.parse(readFileSync(await file.path(),"utf8"));
  assert.equal(report.manifest,d.manifest);
  assert.equal(report.status,"PASS");
  await capture(page,"verification");
  console.log("Web 发布与核验通过 · 无交易初态、浏览器重算、真实 FULL 报告");
}

async function lineage(page){
  await go(page,5);
  const linked=page.locator(".impact-item.experiments").first();
  await linked.waitFor();
  await capture(page,"governance");
  await linked.click();
  await page.getByRole("dialog",{name:"实验输入快照"}).waitFor();
  await page.getByRole("dialog").getByTitle(d.parent,{exact:true}).waitFor();
  await btn(page,"打开固定快照").click();
  await page.locator(".snapshot").getByTitle(d.parent,{exact:true}).waitFor();
  await label(page,"固定快照").selectOption(d.commit);
  await go(page,5);
  await btn(page,"划分校验").click();
  await page.locator(".controls select").first().selectOption({index:1});
  await page.locator(".controls select").last().selectOption({index:1});
  await btn(page,"校验划分").click();
  await page.getByText(/SUBJECT_SPLIT_LEAKAGE/).waitFor();
  await btn(page,"实验输入冻结账本").click();
  await btn(page,"登记实验输入").click();
  await label(page,"实验名称").fill("基于所选病例的实验");
  await label(page,"代码 Commit ID").fill("e13c6b0");
  await label(page,"预处理配置 SHA-256").fill(createHash("sha256").update("{}").digest("hex"));
  await page.locator(".case-list input").first().check();
  await btn(page,"核验并冻结").click();
  const dialog=page.getByRole("dialog",{name:"实验输入快照"});
  await dialog.getByTitle(d.commit,{exact:true}).waitFor({timeout:40000});
  await dialog.getByText("1 例 · 3 份",{exact:true}).waitFor();
  await btn(page,"返回账本").click();
  console.log("Web 合规与实验通过 · 影响图、原版本、划分阻断与新登记");
}

async function display(page){
  await go(page,0);
  const mirror=await page.context().newPage();
  await mirror.goto(fixed(0,d.parent));
  await mirror.locator(".snapshot").waitFor();
  await btn(page,"用户菜单").click();
  await btn(page,"显示偏好").click();
  await page.getByRole("radio",{name:/深色/}).check();
  const sizes=page.locator('#display-preferences input[name="size"]');
  assert.deepEqual(await sizes.evaluateAll(r=>r.map(input=>input.value)),["12","14","16"]);
  assert(await page.getByRole("radio",{name:/标准 14 px/}).isChecked());
  await page.getByRole("radio",{name:/小号 12 px/}).check();
  await mirror.waitForFunction(()=>document.documentElement.dataset.theme==="dark"&&
    document.documentElement.dataset.fontSize==="12"&&getComputedStyle(document.documentElement).fontSize==="12px");
  assert.equal(await label(mirror,"固定快照").inputValue(),d.parent);
  assert.equal(await label(page,"固定快照").inputValue(),d.commit);
  await capture(page,"preferences");
  await page.keyboard.press("Escape");
  await page.reload();
  await page.locator(".snapshot").waitFor();
  assert.deepEqual(await page.locator("html").evaluate(e=>[e.dataset.theme,e.dataset.fontSize]),["dark","12"]);
  await capture(page,"dark-overview");
  const branch=page.locator(".graph .ref-label").filter({hasText:"WORK/review"});
  await branch.waitFor();
  assert(await branch.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
  await page.setViewportSize({width:768,height:900});
  assert(await page.locator(".snapshot-key>span").evaluate(el=>el.scrollWidth<=el.clientWidth+1));
  await page.setViewportSize(atDesktop);
  await btn(page,"用户菜单").click();
  await btn(page,"显示偏好").click();
  await page.getByRole("radio",{name:/大号 16 px/}).check();
  await mirror.waitForFunction(()=>getComputedStyle(document.documentElement).fontSize==="16px");
  await btn(page,"完成").click();
  await page.setViewportSize({width:390,height:844});
  await btn(page,"打开导航").click();
  await page.waitForFunction(()=>document.activeElement.matches("nav [aria-current]")&&document.querySelector(".workspace").inert);
  await page.keyboard.press("Escape");
  await page.waitForFunction(()=>document.activeElement.getAttribute("aria-label")==="打开导航"&&!document.querySelector(".workspace").inert);
  for(const i of [0,1,2,3,4,5]){
    await go(page,i);
    await page.locator([".snapshot",".allocation",".screens",".cols2",".proof-path",".impact-map"][i]).first().waitFor();
    if(i===0)await page.waitForFunction(()=>{
      const boundary=document.querySelector(".graph-scroll")?.getBoundingClientRect();
      const node=document.querySelector(".vertex.selected")?.getBoundingClientRect();
      const refs=[...document.querySelectorAll(".graph-scroll .ref-label")];
      const inView=area=>area.left>=boundary.left-1&&area.right<=boundary.right+1;
      return boundary&&node&&inView(node)&&refs.length>1&&refs.every(ref=>inView(ref.getBoundingClientRect()));
    });
    if(i===2){
      await page.waitForFunction(()=>document.querySelectorAll(".screen img").length===2);
      await page.locator(".screen img").evaluateAll(nodes=>Promise.all(nodes.map(e=>e.decode())));
    }
    if(i===2){
      const row=page.locator(".comparison-head");
      const base=await row.locator("select").boundingBox();
      const target=await row.locator("strong").boundingBox();
      assert(base&&target&&base.y<target.y+target.height&&target.y<base.y+base.height);
    }
    if(i===4){
      const log=page.locator(".verification-history .table-scroll");
      await log.locator("tbody tr").first().waitFor();
      assert(await log.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
      assert.equal(await log.locator("tbody tr").first().locator("td[data-label]").count(),4);
    }
    await width(page);
    await capture(page,"mobile-"+i);
  }
  await btn(page,"实验输入冻结账本").click();
  await page.locator(".ledger tbody tr").first().waitFor();
  for(const selector of [".governance-tabs",".ledger .table-scroll"])
    assert(await page.locator(selector).evaluate(e=>e.scrollWidth<=e.clientWidth+1));
  await btn(page,"查看输入").first().click();
  await page.getByRole("dialog").getByText("输入 ID",{exact:true}).waitFor();
  await btn(page,"返回账本").click();
  await page.setViewportSize(atDesktop);
  await btn(page,"用户菜单").click();
  await btn(page,"显示偏好").click();
  await btn(page,"恢复默认").click();
  await btn(page,"完成").click();
  await page.waitForFunction(()=>document.documentElement.dataset.fontSize==="14");
  await mirror.waitForFunction(()=>document.documentElement.dataset.theme==="light"&&
    document.documentElement.dataset.fontSize==="14");
  // 旧浏览器里留存的最大档仍对应新版的大号，其他未知值回到标准档。
  for(const [saved,expected] of [["18","16"],["99","14"]]){
    await mirror.evaluate(size=>localStorage.setItem("medprovenance.web-portal.display.v1",JSON.stringify({theme:"light",size})),saved);
    await page.waitForFunction(size=>document.documentElement.dataset.fontSize===size,expected);
  }
  await mirror.evaluate(()=>localStorage.removeItem("medprovenance.web-portal.display.v1"));
  await mirror.close();
  console.log("Web 显示偏好通过 · 主题、三档字号、键盘、六视图窄屏");
}

async function faults(page){
  await page.route("**/api/v1/datasets?*",route=>route.fulfill({status:503,headers:{"x-mvm-fixture":"1"},
    json:{code:"DEPENDENCY_UNAVAILABLE",message:"查询暂不可用。"}}),{times:1});
  await page.goto(fixed());
  await page.getByText(/DEPENDENCY_UNAVAILABLE/).waitFor();
  assert.equal(await page.locator(".snapshot").count(),0);
  await btn(page,"重试").click();
  await page.locator(".snapshot").getByTitle(d.manifest,{exact:true}).waitFor();
  await page.route("**/api/v1/datasets?*",async route=>{
    await new Promise(resolve=>setTimeout(resolve,850));
    await route.continue();
  },{times:1});
  await page.reload();
  await visible(page,"正在获取授权数据…");
  await page.locator(".snapshot").waitFor();
  const response=await page.request.post(url+"/api/v1/datasets",{data:{},headers:{Origin:"http://localhost.invalid"}});
  assert.equal(response.status(),403);
  console.log("Web 故障恢复通过 · 加载、依赖失败、重试和同源限制");
}

async function members(owner){
  for(const who of ["sysadmin-1","researcher-1","reviewer-1"]){
    const page=await login(who);
    if(who==="sysadmin-1"){
      await visible(page,"暂无可访问的数据集");
      await page.goto(fixed());
      await visible(page,"快照不可用");
      assert.equal(await page.locator(".dataset,.snapshot").count(),0);
    }else{
      await page.locator(".snapshot").waitFor();
      const editor=who==="researcher-1";
      assert.equal(await btn(page,"恢复版本").count(),editor?1:0);
      await go(page,5);
      if(editor)await page.getByText(/影响范围仅向获授权/).waitFor();
      else {
        await page.locator(".impact-map").waitFor();
        assert(await btn(page,"创建清理工作区").isDisabled());
        await go(page,2);
        const img=page.locator(".screen img").first();
        await img.waitFor();
        const ticket=await img.getAttribute("src");
        assert(ticket.startsWith("/api/v1/downloads/"));
        await btn(owner,"数据集管理").click();
        await btn(owner,"成员").click();
        await owner.locator(".member-row").filter({has:owner.getByTitle(d.users[who],{exact:true})}).getByRole("button",{name:"撤权"}).click();
        await owner.getByTitle(d.users[who],{exact:true}).waitFor({state:"detached"});
        await owner.keyboard.press("Escape");
        assert.equal((await page.request.get(url+ticket)).status(),404);
        await btn(page,"刷新状态").click();
        await visible(page,"快照不可用");
        assert.equal(await page.locator(".screen img").count(),0);
      }
    }
    await page.context().close();
  }
  console.log("Web 四角色通过 · 无隐式管理员权限、只读审核和已签发链接撤权");
}

async function cleanup(page){
  await page.goto(fixed(5));
  await page.locator(".impact-map").waitFor();
  await btn(page,"创建清理工作区").click();
  await btn(page,"确认创建").click();
  await btn(page,"复核工作区").click();
  await visible(page,"预览通过");
  await btn(page,"展开明细").click();
  await page.getByText("DELETED",{exact:true}).nth(2).waitFor();
  assert.equal(await page.getByText("DELETED",{exact:true}).count(),3);
  await btn(page,"提交暂存内容").click();
  await label(page,"提交说明").fill("按授权撤回合成病例");
  await btn(page,"确认提交").click();
  await page.waitForURL(u=>u.searchParams.get("commit")&&u.searchParams.get("commit")!==d.commit&&
    u.searchParams.get("ref")===d.ref&&!u.searchParams.get("view"),{timeout:40000});
  await page.locator(".snapshot").getByTitle(d.commit,{exact:true}).waitFor();
  await go(page,5);
  await page.locator(".impact-map").waitFor();
  assert(await btn(page,"创建清理工作区").isDisabled());
  await page.locator(".relation").filter({has:page.getByText("V2",{exact:true})})
    .locator(".impact-item.experiments").click();
  await btn(page,"打开固定快照").click();
  await page.locator(".snapshot").getByTitle(d.parent,{exact:true}).waitFor();
  await btn(page,"用户菜单").click();
  await btn(page,"退出登录").click();
  await page.getByRole("link",{name:"登录"}).waitFor();
  assert(!(await page.context().cookies()).some(c=>c.name==="mvm_session"));
  console.log("Web 清理提交通过 · 审阅、干净快照、历史登记和退出");
}

async function checkRetained(page){
  await page.goto(url+"/?"+new URLSearchParams({dataset:d.dataset,workspace:d.workspace,view:"1"}));
  const panel=page.getByRole("region",{name:"仅在暂存区"});
  if(d.paging){
    await panel.getByText("第 1 页，共 2 页").waitFor();
    assert.equal(await panel.getByRole("listitem").count(),50);
    await page.route("**/staging?*cursor=*",route=>route.fulfill({status:422,
      json:{code:"VALIDATION_ERROR",message:"分页凭据失效，请重新查询。"}}),{times:1});
    await btn(panel,"下一页").click();
    await panel.getByRole("alert").waitFor();
    const fresh=page.waitForResponse(r=>{
      const u=new URL(r.url());
      return u.pathname.endsWith("/staging")&&!u.searchParams.has("cursor")&&r.ok();
    },{timeout:8000});
    await btn(panel,"重试").click();
    await fresh;
    await panel.getByText("第 1 页，共 2 页").waitFor();
    await btn(panel,"下一页").click();
    await panel.getByText("第 2 页，共 2 页").waitFor();
    assert.equal(await panel.getByRole("listitem").count(),3);
    assert(await btn(page,"提交暂存内容").isEnabled());
    console.log("RETAINED_CURSOR PASS 重试刷新首页并可再次翻页");
    return;
  }
  const remove=btn(panel,"取消暂存 "+d.original);
  await remove.waitFor();
  assert.match(await panel.innerText(),/冻结修订 \d+/);
  if(d.only){
    await btn(page,"展开明细").click();
    await visible(page,"当前筛选没有变更。");
    assert.deepEqual(await page.locator(".allocation-line b").allInnerTexts(),["0","1","2"]);
    assert(await remove.isEnabled());
    await capture(page,"retained-only");
    await remove.click();
    await panel.waitFor({state:"detached"});
    await page.locator(".allocation-line").getByText(/已暂存\s*0/).waitFor();
    assert(await btn(page,"提交暂存内容").isDisabled());
    console.log("RETAINED_ONLY PASS 只有冻结修订时也能清空");
    return;
  }
  const fold=panel.locator(".retained-title");
  await fold.press("Enter");
  assert(await remove.isHidden());
  await fold.press("Enter");
  await btn(page,"展开明细").click();
  await page.locator("#review-table tbody tr").first().waitFor();
  await btn(page,"选择本组").click();
  await btn(page,"提交暂存内容").click();
  await page.getByText(/本次将提交 1 项已在工作区撤销的暂存修订/).waitFor();
  await btn(page,"返回").click();
  await capture(page,"retained");
  await page.setViewportSize({width:390,height:844});
  await width(page);
  await capture(page,"retained-narrow");
  const request=page.waitForRequest(r=>r.method()==="POST"&&new URL(r.url()).pathname.endsWith("/staging:unstage-batch"));
  await remove.click();
  const body=(await request).postDataJSON();
  assert.deepEqual(body.object_ids,[d.object]);
  assert(!body.change_filter&&!body.unstage_all);
  await panel.waitFor({state:"detached"});
  await page.locator(".allocation-line").getByText(/已暂存\s*1/).waitFor();
  await btn(page,"提交暂存内容").click();
  await label(page,"提交说明").fill("只提交保留的 B");
  await btn(page,"确认提交").click();
  await page.waitForURL(u=>!!u.searchParams.get("commit"),{timeout:45000});
  console.log("RETAINED_BROWSER PASS 单项取消、确认提示和窄屏实际提交");
}

async function checkUnits(page){
  await page.goto(fixed(2));
  await label(page,"选择对象").selectOption(d.volume);
  const select=label(page,"选择标注叠加");
  for(const rejected of d.rejected){
    await select.selectOption(d.mask);
    await visible(page,"目标与空间配准已核对");
    await page.locator("img.overlay-mask").evaluate(e=>e.decode());
    await select.selectOption(rejected);
    await page.getByText(/未确认唯一目标/).waitFor();
    assert.equal(await page.locator("img.overlay-mask").count(),0);
    assert.equal(await page.getByText("目标与空间配准已核对").count(),0);
  }
  await width(page);
  await capture(page,"rejected-mask");
  console.log("NIFTI_BROWSER PASS 单位未知、不同及网格漂移均移除旧叠加");
}

let current;
try{
  current=await login();
  if(section==="units")await checkUnits(current);
  if(section==="retained")await checkRetained(current);
  if(section==="differences"){
    const {checkReport}=await import("./report.mjs");
    await checkReport(current,{d,url,login,btn,label,visible,fixed,capture,width});
  }
  for(const task of [overview,staging,frames,evidence,lineage,display,faults,members,cleanup]){
    if(section&&!section.split(",").includes(task.name))continue;
    console.log("运行",task.name);
    await task(current);
    await width(current);
    if(recording && task===evidence){
      assert(chain&&output);
      const {recordWalkthrough}=await import("./walkthrough.mjs");
      await recordWalkthrough(browser,current,{d,btn,go,label,fixed,visible,width,output});
    }
  }
  assert.deepEqual(errors,[]);
}catch(error){
  if(current)await capture(current,"failed").catch(()=>{});
  console.error("验收未通过",errors,String(error).replace(/[0-9a-zA-Z_-]{48,}/g,"…").slice(0,720));
  process.exitCode=1;
}finally{
  await browser.close();
}
