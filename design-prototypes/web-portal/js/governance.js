'use strict';

const Governance = (() => {
  const {s,ds,rev,head,caseName,released,sample,fmt,pad,pin} = Model;
  const {btn,act,ico,pill,copy,kv,tabs,bar,caseSelect,table,dialog,note,draw,go,lockedButton} = UI;
  const key=()=>s.ds+':'+caseName()+':'+rev().id;
  const label=()=>s.workspaces.has(key())?'查看清理工作区':'创建合规清理工作区';
  const study=()=>['Prostate','Lung','Organ','HCC'][s.ds];
  const experimentList=()=>[
    ['019','m3',study()+'-Seg-UNet','陈昕','2026-12-23',86],
    ['016','s2',study()+'-nnUNet','李婧','2026-12-19',64],
    ['013','m1',study()+'-Baseline','林知远','2026-12-08',72],
  ].map(([n,commit,name,author,date,count],i)=>{
    const id='EXP-2026-'+pad(+n+20*s.ds,3);
    const size=Math.min(count,ds().cases.length-(i===1?1:0));
    const subset=ds().cases.filter((name,j)=>i!==1||j!==0).slice(0,size);
    const seed=id+rev(commit).id;
    return {id,commit,name,author,date,subset,manifest:sample(seed+subset.join(',')),
      proof:'VR-F-'+sample(seed,8).toUpperCase(),git:sample(id+'code',40),config:sample(id+'config')};
  });
  const affected=()=>experimentList().filter(exp=>exp.subset.includes(caseName()));
  const affectedHistory=()=>ds().history.filter(c=> {
    // 不同病例进入版本库的时间不同，恢复版本继承来源快照的成员范围。
    const source=Model.contentOf(c);
    return s.caseIndex<ds().cases.length*.78||!['m0','q1'].includes(source.key);
  });
  const info={
    commits:['受影响 Commit','git-commit','teal'],
    refs:['分支头 Ref','git-branch','slate'],
    releases:['已发布 Release','cube','indigo'],
    experiments:['下游实验','flask','amber'],
  };
  function impactMap() {
    const commits=affectedHistory();
    const experiments=affected();
    const isHead=c=>head(c.branch).key===c.key;
    const counts=[commits.length,commits.filter(isHead).length,commits.filter(c=>released(c)).length,experiments.length];
    const node=(type,id,title,caption='')=>`<button class="impact-item ${type}" ${act('impact',type+':'+id)}
      aria-pressed="${s.impact===type+':'+id}"><b>${title}</b>${caption?`<small>${caption}</small>`:''}</button>`;
    return `<div class="impact-map" style="--row-count:${commits.length}">
      <h3>撤回对象</h3>
      ${Object.values(info).map(([name,icon,tone],i)=>`<h3>${ico(icon,17)}${name}${pill(counts[i],tone)}</h3>`).join('')}
      <div class="impact-start">${ico('folder',24)}<b>${caseName()}</b><small>拟撤回 · 1 例</small></div>
      ${commits.map((c,i)=>{
        const exp=experiments.find(item=>item.commit===c.key);
        const limit=exp?4:released(c)?3:isHead(c)?2:1;
        return `<div class="relation" style="grid-row:${i+2};--hops:${limit-1}">
          <div class="branch-line"></div>${node('commits',c.key,c.tag,c.author)}
          ${isHead(c)?node('refs',c.key,c.branch):''}
          ${released(c)?node('releases',c.key,'REL · '+c.tag):''}
          ${exp?node('experiments',exp.id,exp.id,exp.name):''}
        </div>`;
      }).join('')}
      ${!experiments.length?'<div class="no-input">无直接引用</div>':''}
    </div>`;
  }
  function graph() {
    const record=s.workspaces.get(key());
    return `<section class="panel blast">
      ${bar('病例撤回影响范围',record||Model.can('redact')?btn('redact',label(),record?'folder':'shield-lock','primary'):
        lockedButton(label(),'需切换为数据管理员'),
        '基于固定快照定位病例，反查本数据集的所有引用。')}
      <div class="case-strip">${caseSelect()}
        <div class="row">${[ds().pick,Math.floor(ds().cases.length*.58),ds().cases.length-1].filter((v,i,a)=>a.indexOf(v)===i)
          .map(n=>btn('impact-case',ds().cases[n],'','small',n,`aria-pressed="${n===s.caseIndex}"`)).join('')}</div>
      </div>
      <div class="impact-scroll">${impactMap()}</div>
      <div class="blast-note">${ico('info-circle',17)}<span>${affected().length?'同一行均引用左侧 Commit。实验锁定提交快照，不跟随分支头移动。点选节点查看详情。':'当前病例未进入已登记实验的输入子集。'}</span></div>
    </section>
    ${record?note('green','已创建 Redaction Workspace · '+record.name,'该病例已列入清理清单。尚未提交新版本，原始快照与链上记录保持不变。',btn('redact','查看工作区','folder','small')):''}
    ${note('indigo','历史链上锚点保留不可抵赖审计留痕','在清理工作区排除撤回病例，经复核生成新 Commit，冻结新输入并驱动合规重训。')}`;
  }
  function ledger() {
    const list=experimentList();
    return `<section class="panel ledger">
      ${bar('实验输入冻结账本',pill(list.length+' 组快照','teal','lock'),ds().name+' · 固定输入不随分支头变化')}
      ${table(['实验 / 模型','锁定版本','输入子集','登记人','冻结日期',''],list.map(e=>[
        `<button class="exp-link" ${act('experiment',e.id)}><b>${e.id}</b><small>${e.name}</small></button>`,
        `<div class="row">${pill(rev(e.commit).tag)}${copy(rev(e.commit).id,5,4)}</div>`,
        e.subset.length+' 例',e.author,e.date,btn('experiment','查看输入'+ico('chevron-right',15),'','link small',e.id),
      ]))}
    </section>
    ${note('teal','输入可追溯','账本固定数据子集、代码与预处理配置。完整复现还需要运行环境、权重和随机性控制。')}`;
  }
  function experiment(id) {
    const e=experimentList().find(item=>item.id===id), c=rev(e.commit);
    const reads=[12840,1142,12,639][s.ds];
    const local=Math.floor(reads*.72),lan=Math.floor(reads*.21),remote=reads-local-lan;
    dialog('实验输入快照',`<div class="row">${pill('已冻结','teal','lock')}<code>${e.id}</code></div>
      <h2>${e.name}</h2>
      ${kv([
        ['锁定 Commit',c.tag+' · '+copy(c.id)],
        ['输入子集',e.subset.length+' / '+ds().cases.length+' 例'],
        ['Subset Manifest',copy(e.manifest)],['证据包验证 ID',copy(e.proof,10,4,e.proof)],
        ['代码 Git Commit',copy(e.git)],['预处理配置哈希',copy(e.config)],
        ['登记人',e.author+' · '+e.date],
      ])}
      ${e.subset.includes(caseName())?note('amber','包含 '+caseName(),'若该病例撤回，应排除受影响输入并基于新版本重训。'):note('teal','未纳入 '+caseName(),'该病例不在当前冻结子集中。')}
      <div class="cache"><h3>ProofCarryingDataset</h3><p>临床稀疏读取 · 三层零信任 CAS 缓存</p>
      <div class="cache-summary"><b>${fmt(reads)}</b> 次对象读取　<b>${((local+lan)/reads*100).toFixed(1)}%</b> 缓存命中</div>
      ${[['本机 CAS',local],['实验室 LAN Cache',lan],['MinIO 回源',remote]].map(([name,n])=>
        `<div class="cache-metric"><span>${name}</span><progress value="${n}" max="${reads}"></progress><code>${(n/reads*100).toFixed(1)}%</code></div>`).join('')}
      <small>按需拉取对象，命中后仍复核内容摘要。各层比例按总请求数计算。</small></div>`,
      btn('close','关闭')+btn('locate-commit','定位固定快照','git-commit','primary',e.commit),'drawer');
  }
  function impact(kind,id) {
    s.impact=kind+':'+id;draw();
    if(kind==='experiments') {experiment(id);return;}
    const c=rev(id);
    const related=affected().filter(e=>e.commit===id);
    dialog(info[kind][0],`<div class="row">${UI.status(c)}<b>${caseName()}</b></div>${kv([
      ['固定版本',c.tag+' · '+copy(c.id)],['所属分支',c.branch],
      ['提交者',c.author+' · '+c.at],['提交摘要',c.summary],
      ['分支头',head(c.branch).key===id?'此版本为当前头':head(c.branch).tag],
      ['发布记录',released(c)?'REL · '+c.tag:'未发布'],
      ['直接关联实验',related.map(e=>e.id).join('、')||'无'],
    ])}${note('teal','追溯范围','撤回会影响依赖该病例的输入，既有链上发布记录继续保留。')}`,
      btn('close','关闭')+btn('locate-commit','定位版本','git-commit','primary',id),'drawer');
  }
  function workspace() {
    if(!s.workspaces.has(key())) {
      if(!Model.can('redact'))return;
      s.workspaces.set(key(),{name:'redact/'+caseName()+'-'+rev().id.slice(0,6),base:head().id});
      draw();
    }
    const w=s.workspaces.get(key());
    dialog('合规清理工作区',`<div class="row">${pill('已创建','green','circle-check')}<code>Redaction Workspace</code></div>
      <h3>${w.name}</h3>${kv([
        ['撤回对象',caseName()],['审阅快照',copy(rev().id)],['创建时分支头',copy(w.base)],
        ['拟排除病例','1 例'],['待重训实验',affected().length+' 项'],['历史链上存证','保留审计记录'],
      ])}
      ${note('teal','待复核清理清单','工作区仅暂存排除计划。完成复核后生成新的单父 Commit，再冻结合规实验输入。')}`,
      btn('close','返回影响图')+btn('gov-tab','查看实验账本','flask','primary',1));
  }
  function render() {
    return `${UI.head('合规与实验')}${tabs('gov-tab',[[0,'病例伦理撤回','shield-lock'],[1,'实验输入冻结账本','flask']],s.govTab)}
      ${s.govTab===0?graph():ledger()}`;
  }
  function click(a,v) {
    switch(a) {
      case 'gov-tab':UI.close();s.govTab=+v;draw();break;
      case 'impact-case':Model.chooseCase(+v);draw();break;
      case 'impact':impact(...v.split(':'));break;
      case 'redact':workspace();break;
      case 'locate-commit':pin(v);go(0);break;
      case 'experiment':experiment(v);break;
    }
  }
  return {render,click};
})();
