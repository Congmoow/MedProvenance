'use strict';

const Staging = (() => {
  const {s,ds,rev,fmt,sample} = Model;
  const {ico,btn,ib,act,pill,copy,head,bar,note,table,seg,dialog,draw,kv} = UI;
  const sources = ['HUMAN','QC_WORKER','AI_AGENT'];
  const layers = ['raw-imaging','annotations','curation'];
  const issues = [
    {code:'409 SUBJECT_SPLIT_LEAKAGE',title:'训练集与测试集存在病例及像素重叠',icon:'users',items:[
      {ds:0,caseIndex:42,files:740,source:0,layer:2,text:'ProstateX-0042 · 同一病例进入 train 和 test。'},
      {ds:0,caseIndex:67,files:736,source:0,layer:0,text:'ProstateX-0067 · 原始切片与测试集副本的 SHA-256 重合。'},
      {ds:0,caseIndex:90,files:625,source:2,layer:2,text:'ProstateX-0090 · 自动划分重复引用训练集切片。'},
    ]},
    {code:'FILE_QUARANTINED',title:'深度质检隔离了疑似含身份信息的截图',icon:'shield-lock',items:[
      {ds:1,caseIndex:0,files:1167,source:1,layer:0,text:'Lung_Dx-A0001 · 468 张 RGB Secondary Capture 中 3 张疑似含烧录文字 PHI，已隔离。'},
    ]},
    {code:'SEMANTIC_WARNING',title:'医学语义与元数据需要复核',icon:'alert-triangle',items:[
      {ds:3,caseIndex:0,files:397,source:2,layer:1,text:'HCC_001 · CT 与 SEG 掩码维度不匹配，需确认参考帧。'},
      {ds:0,files:120,source:1,layer:1,text:'衍生 SEG 缺失 PatientIdentityRemoved 标签。'},
    ]},
  ];
  const scope = item => item.ds===s.ds;
  const matches = item => scope(item)&&(s.source==='all'||sources[item.source]===s.source)
    &&(s.layer==='all'||layers[item.layer]===s.layer);
  const count = () => issues.filter(group=>group.items.some(scope)).length;
  const included = () => issues.map((g,i)=>({...g,i,items:g.items.filter(matches)})).filter(g=>g.items.length);
  // 同库异常项按文件互斥归集。整例暂缓与单独送审的衍生 SEG 分开计数。
  const held=()=>issues.flatMap(group=>group.items.filter(scope));
  function cleanRows() {
    const excluded = held().map(item=>item.caseIndex);
    return ds().cases.filter((name,i)=>!excluded.includes(i)).map((name,i)=>{
      const raw=910+(i%9-4)*7+(i<24?1:0);
      const parts=[
        [[raw,0,0],[1,2,2]],
        [[972,0,0],[1,2,1],[3,1,2]],
        [[1,0,0],[1,2,1]],
        [[298,0,0],[4,2,1]],
      ][s.ds];
      return {name,parts:parts.map(([files,source,layer])=>({id:name+'-'+layer,ds:s.ds,files,source,layer}))};
    });
  }
  const filtered = () => cleanRows().map(row=>({...row,parts:row.parts.filter(matches)})).filter(row=>row.parts.length);
  const selected = () => cleanRows().flatMap(row=>row.parts).filter(p=>s.selected.has(p.id));
  const sum = parts=>parts.reduce((n,p)=>n+p.files,0);
  const allSelected = parts => parts.length>0&&parts.every(p=>s.selected.has(p.id));
  const canStage = () => Model.can('commit');

  function allocation() {
    const clean=cleanRows();
    const total=sum(clean.flatMap(r=>r.parts));
    const review=held();
    const waiting=sum(review);
    const notes=[
      `划分冲突涉及 3 例的 ${fmt(waiting-120)} 份影像与报告，另有 120 份衍生 SEG 单独送审。按对象去重计数。`,
      'Lung_Dx-A0001 共 1,167 份，含 468 张 RGB 截图与 699 份其他文件。仅 3 张截图隔离，余下 465 张截图和 699 份其他文件同例暂缓。',
      '6 例 CT 与掩码均成对通过检查，每例 2 份文件。',
      'HCC_001 共 397 份，含 392 份 CT 和 5 份 SEG。1 份 SEG 配对异常，其余 396 份同例暂缓。',
    ];
    return `<section class="panel allocation" aria-label="全库文件去向">
      <div class="allocation-line"><strong>全库文件去向</strong>
        <span>${clean.length} 例正常 <b>${fmt(total)}</b> 份</span>
        ${waiting?`<span>暂缓与复核 <b>${fmt(waiting)}</b> 份</span>`:''}
        <span>合计 <b>${fmt(total+waiting)}</b> 份</span>
      </div><p>${notes[s.ds]}</p></section>`;
  }

  function detail(i,items) {
    if(i===0) return `<div class="issue-detail">${table(['冲突病例','已有划分','本次划分','重合 SHA-256'],items.map(item=>{
      const name=ds().cases[item.caseIndex];
      return [btn('inspect-case',name,'scan-eye','link small',name),
        'train · '+rev().tag,'test · 暂存候选',copy(sample(name+'pixel'),10,6)];
    }))}<p>请先在工作区移除跨划分副本，按病例重新划分，再运行泄露检查。</p></div>`;
    if(i===1) return `<div class="issue-detail">${kv([
      ['异步任务','mvm-imaging-qc · OCR-00468'],['对象','SC-0318.dcm · SC-0321.dcm · SC-0324.dcm'],
      ['本例文件','3 份已隔离 · 1,164 份暂缓'],
      ['隔离状态',pill('FILE_QUARANTINED','red','lock')],['复核建议','重新脱敏并通过像素复检后重新提交'],
    ])}<p>截图内容受限，审阅页仅展示隔离记录。</p></div>`;
    return `<div class="issue-detail">${items.map(item=>item.ds===3?
      `<div class="detail-row"><span>CT 512 × 512 × 244<br>SEG 512 × 512 × 238</span>${btn('inspect-case','检视 HCC_001','scan-eye','small',ds().cases[item.caseIndex])}</div>`:
      `<div class="detail-row"><span>标签 (0012,0062) · 120 份缺失，其余 100,513 份为 YES。<br>缺失标签需人工复核，无法据此判定存在身份泄露。</span>${btn('inspect-case','查看主序列','scan-eye','small',ds().cases[ds().pick])}</div>`).join('')}</div>`;
  }
  function issue({i,items,title,code,icon}) {
    const expanded=s.openIssues.has(i),tone=i===2?'amber':'red';
    return `<article class="panel anomaly ${tone}-issue">
      <button class="anomaly-head" ${act('issue',i)} aria-expanded="${expanded}">
        <span class="anomaly-icon ${tone}">${ico(icon,21)}</span>
        <span class="anomaly-name">${title} ${pill(i===2?'WARNING':'BLOCKING',tone)}</span>
        <code>${code}</code>${ico(expanded?'chevron-up':'chevron-down',18)}</button>
      <div class="reasons">${items.map(item=>`<div>
        <span><b>${fmt(item.files)} 份</b>${item.caseIndex===undefined?'':' · '}${item.text}</span>
        <span class="origin"><code>${sources[item.source]}</code><code>${layers[item.layer]}</code></span>
      </div>`).join('')}</div>
      ${expanded?detail(i,items):''}
    </article>`;
  }
  function normal(rows) {
    if(!rows.length)return '';
    const parts=rows.flatMap(r=>r.parts);
    const picked=sum(parts.filter(p=>s.selected.has(p.id)));
    const page=s.casePage, pages=Math.ceil(rows.length/6);
    return `<section class="panel clean">
      <div class="clean-top">
        <button ${act('fold')} aria-expanded="${s.expanded}">
          ${ico(s.expanded?'chevron-down':'chevron-right',17)}${ico('circle-check-filled',20)}
          <b>${rows.length} 例正常变更</b><span>${fmt(sum(parts))} 份文件</span>
          <small>${s.expanded?'收起病例':'Antique 已折叠'}</small></button>
        ${canStage()?btn('choose-all',allSelected(parts)?'取消全选':'选择本组','checks','small'):pill('仅审阅','slate','lock')}
      </div>
      ${s.expanded?`<div class="stage-rows">
        ${table(['病例','逻辑层 · 文件数','变更数','选择'],rows.slice(page*6,page*6+6).map(({name,parts})=>[
          name,
          `<div class="row">${parts.map(p=>btn('toggle-part',`${layers[p.layer]} · ${p.files}`,'','small',p.id,
            `aria-pressed="${s.selected.has(p.id)}" ${canStage()?'':'disabled'} title="${sources[p.source]}"`)).join('')}</div>`,
          fmt(sum(parts)),`<input type="checkbox" data-input="row" aria-label="选择 ${name}" value="${name}" ${allSelected(parts)?'checked':''} ${canStage()?'':'disabled'}>`,
        ]))}
        <div class="page-row"><span>已选 ${fmt(picked)} 份</span>
          ${ib('case-page','chevron-left','上一页',-1,'quiet',page===0?'disabled':'')}
          <code>${page+1} / ${pages}</code>${ib('case-page','chevron-right','下一页',1,'quiet',page===pages-1?'disabled':'')}</div>
      </div>`:''}</section>`;
  }
  function render() {
    const groups=included(), rows=filtered(), n=sum(selected());
    return `${head('暂存审阅',btn('preview',`分层暂存预览${n?' · '+fmt(n):''}`,'stack-2','primary'),
      `${ds().name} · ${ds().cases.length} 例 / ${fmt(ds().files)} 份文件`)}
      ${allocation()}
      <section class="panel filters">
        <div><b>变更来源</b>${seg('source',[['all','全部来源'],...sources.map(x=>[x,x])],s.source,'变更来源')}</div>
        <div><b>逻辑层</b>${seg('layer',[['all','全部层'],...layers.map(x=>[x,x])],s.layer,'逻辑层')}
          ${s.source!=='all'||s.layer!=='all'?btn('clear-filters','重置筛选','refresh','link small'):''}</div>
      </section>
      ${groups.length?`<div class="review-summary">${bar('异常分组',
        (groups.some(g=>g.i<2)?pill(groups.filter(g=>g.i<2).length+' 项阻断','red','ban'):'')+
        (groups.some(g=>g.i===2)?pill('1 项警告','amber','alert-triangle'):''))}</div>`:''}
      <div class="issue-stack">
        ${groups.map(issue).join('')||note(rows.length?'green':'slate',rows.length?'当前筛选下无异常':'未匹配变更',rows.length?'可在下方查看正常变更。':'请调整来源或逻辑层。',s.source!=='all'||s.layer!=='all'?btn('clear-filters','查看全部','','small'):'')}
        ${normal(rows)}
      </div>
      <p class="boundary">${ico('shield-check',16)}阻断项不可暂存，告警项留待复核。当前选择仅影响本地预览。</p>`;
  }
  function preview() {
    const picked=selected();
    const candidates=filtered().flatMap(r=>r.parts);
    const rows=picked.length?picked:candidates;
    dialog('分层暂存预览',`<div class="row">${pill(picked.length?'已选择':'可选范围','teal','stack-2')}<b>${fmt(sum(rows))} 份文件</b></div>
      <p>${ds().name} · 基于 ${copy(rev().id)}。${picked.length?'已选项跨筛选保留。':'尚未选择，以下为当前筛选可暂存的正常变更。'}</p>
      ${table(['逻辑层','来源','文件数'],layers.map((layer,i)=>{
        const group=rows.filter(r=>r.layer===i);
        return [layer,group[0]?sources[group[0].source]:'—',fmt(sum(group))];
      }))}
      ${note('teal','暂存边界','仅预览已通过门禁的对象。隔离文件、跨划分副本和待复核项均不包含在内。')}`,
      btn('close','返回审阅')+(canStage()&&rows.length?(picked.length?btn('clear-stage','清空选择','x'):btn('take-stage','选择可暂存项','checks','primary')):''),'large');
  }
  function toggle(parts) {
    if(!canStage())return;
    const remove=allSelected(parts);
    parts.forEach(p=>remove?s.selected.delete(p.id):s.selected.add(p.id));
    draw();
  }
  function click(a,v) {
    switch(a) {
      case 'source': case 'layer':s[a]=v;s.casePage=0;break;
      case 'clear-filters':s.source=s.layer='all';s.casePage=0;break;
      case 'issue':if(s.openIssues.has(+v))s.openIssues.delete(+v);else s.openIssues.add(+v);break;
      case 'fold':s.expanded=!s.expanded;break;
      case 'case-page':s.casePage+=Number(v);break;
      case 'toggle-part':toggle([{id:v}]);return;
      case 'choose-all':toggle(filtered().flatMap(r=>r.parts));return;
      case 'take-stage':UI.close();toggle(filtered().flatMap(r=>r.parts));UI.toast('已选择通过门禁的变更');return;
      case 'clear-stage':if(!canStage())return;s.selected.clear();UI.close();break;
      case 'preview':preview();return;
      default:return;
    }
    draw();
  }
  return {render,click,count,change(name,v){if(name==='row')toggle(filtered().find(r=>r.name===v).parts);}};
})();
