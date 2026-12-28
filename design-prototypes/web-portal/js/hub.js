'use strict';

const Hub = (() => {
  const {s,datasets,ds,rev,head,branches,state,released,fmt,can,pendingJob} = Model;
  const {ico,el,act,btn,ib,pill,copy,short,kv,status,bar,dialog,draw,note,close,go,select,lockedButton} = UI;
  function card(d,i) {
    const latest = d.history.filter(c=>c.branch==='main'&&released(c,i)).at(-1);
    const pending = d.history.some(c=>pendingJob(c,i));
    const modalities=['MR','CT · PT','NIfTI','CT · SEG'];
    return `<button type="button" class="dataset panel" ${act('dataset',i)} aria-pressed="${s.ds===i}" title="${d.summary}">
      <span class="preview">
        <canvas data-thumbnail="${i}" width="660" height="380" aria-label="${d.name} 合成影像"></canvas>
        <span class="scan-info"><strong>${modalities[i]}</strong><small>${['AX T2','AX CT','COR CT','AX CT'][i]}<br>${i===0?'384 × 384':'512 × 512'}<br>${d.spacing} mm</small></span>
        <span class="orient">${i===2?'H':'A'}</span><span class="scale">5 cm</span>
        ${s.ds===i?`<span class="card-check">${ico('circle-check-filled',21)}</span>`:''}
      </span>
      <span class="card-body">
        <strong class="dataset-name">${d.name}</strong>
        <span class="counts"><span>${ico('folder',15)}${d.cases.length} 例</span><i></i><span>${ico('files',15)}${fmt(d.files)} 份</span><i></i>${d.size}</span>
        <span class="release-line"><span>${ico('tag',15)}${latest?latest.tag+' · 已发布':'暂无发布'}</span>${pending?pill('发布待确认','amber','clock'):latest?pill('已存证','indigo','link'):pill('未上链','slate','lock')}</span>
      </span>
    </button>`;
  }

  const laneClasses=['primary-lane','seg-lane','val-lane'];
  function graph() {
    const rows=branches.map(branch=>ds().history.filter(c=>c.branch===branch));
    const width=Math.max(rows[0].length,rows[1].length+2,rows[2].length+1);
    return `<div class="graph-scroll"><div class="graph" style="--columns:${width}">
      <canvas aria-hidden="true" class="connections"></canvas>
      ${rows.map((items,i)=>`<div class="lane ${laneClasses[i]}">
        <div class="lane-name">${btn('branch',branches[i],'git-branch','ref-label',branches[i],
          `title="定位 ${branches[i]} 分支头"`)}</div>
        ${items.map((c,j)=>`<div class="vertex ${s.rev===c.key?'selected':''}" style="grid-column:${j+[2,4,3][i]}" data-vertex="${c.key}">
          <button class="node" ${act('commit',c.key)} aria-label="选择 ${c.tag} · ${c.author} · ${c.summary} · ${state(c)}" aria-pressed="${s.rev===c.key}" title="${c.at} · ${c.author} · ${c.summary}">
            <span class="node-badge ${state(c)}">${c.source?ico('restore',13):released(c)?ico('check',12):''}</span>
            <span class="node-tag">${c.tag}</span><span class="byline">${c.author}</span>
          </button>
          ${copy(c.id,4,3)}
        </div>`).join('')}
      </div>`).join('')}
    </div></div>
    <div class="legend"><span><i class="key-picked"></i>选中快照</span><span><i class="key-commit"></i>已冻结</span>
      <span>${ico('circle-check',16)}已存证</span><span>${ico('restore',16)}恢复版本</span></div>`;
  }

  function lines(box) {
    if(!box.isConnected)return;
    const canvas=box.querySelector('canvas');
    const bounds=box.getBoundingClientRect();
    const scale=window.devicePixelRatio||1;
    canvas.width=Math.round(bounds.width*scale);
    canvas.height=Math.round(bounds.height*scale);
    const ctx=canvas.getContext('2d');
    ctx.scale(scale,scale);
    ctx.lineCap='round'; ctx.lineWidth=2;
    const point = key=>{
      const rect=box.querySelector(`[data-vertex="${key}"] .node-badge`).getBoundingClientRect();
      return [rect.left-bounds.left+rect.width/2,rect.top-bounds.top+rect.height/2];
    };
    ds().history.forEach(c=>{
      if(!c.parent)return;
      const [x,y]=point(c.parent), [end,bottom]=point(c.key);
      ctx.strokeStyle=['#079989','#9361d7','#d99530'][branches.indexOf(c.branch)];
      ctx.beginPath();ctx.moveTo(x,y);
      if(Math.abs(y-bottom)>2) {
        const mid=(x+end)/2;
        ctx.bezierCurveTo(mid+18,y,mid-18,bottom,end,bottom);
      } else ctx.lineTo(end,bottom);
      ctx.stroke();
    });
  }
  function listing() {
    return `<div class="history-list"><table><thead><tr><th>版本 / Ref</th><th>提交摘要</th><th>提交者</th><th>状态</th></tr></thead>
    <tbody>${[...ds().history].sort((a,b)=>b.at.localeCompare(a.at)).map(c=>`<tr class="${c.key===s.rev?'chosen':''}">
      <td>${btn('commit',c.tag+' · '+c.branch,'git-commit','link small',c.key)}<div>${copy(c.id,5,3)}</div></td>
      <td>${c.summary}<small>${c.at}</small></td><td>${c.author}</td><td>${status(c)}</td></tr>`).join('')}</tbody></table></div>`;
  }
  function snapshot() {
    const c=rev();
    return `<aside class="panel snapshot">
      ${bar('快照详情',status(c))}
      ${kv([
        ['Commit',copy(c.id,8,5)],
        ['分支 Ref',`<code>${c.branch}</code>`],
        ['父版本',c.parent?copy(rev(c.parent).id):'初始提交'],
        c.source&&['恢复来源',copy(rev(c.source).id)],
        ['提交者',`<b>${c.author}</b> <time>${c.at}</time>`],
        ['变更摘要',c.summary],
      ])}
      ${kv([
        ['Manifest v4',`${ds().manifest} <span class="faint">/ ${fmt(ds().files)} 份文件</span>`],
        ['CaseShard v1',ds().cases.length+' 个病例分片'],
        ['Merkle v2',copy(c.root,9,5)],
      ],'hashes')}
      <div class="snapshot-links">${btn('manifest','清单详情','file-description','link small')}
        ${can('commit')?btn('restore','恢复版本','restore','link small'):lockedButton('恢复版本','仅研究人员和数据管理员可提交','link small')}
        ${released()?btn('go','前往核验','shield-check','link small',4):btn('go','发布存证','cube','link small',3)}
      </div></aside>`;
  }
  function render() {
    return `${UI.head('数据集总览',btn('compare','版本对比','git-branch')+btn('inspect','影像检视','scan-eye','primary'))}
      <section class="dataset-grid" aria-label="选择数据集">${datasets.map(card).join('')}</section>
      <div class="lineage-wrap ${s.wide?'wide':''}">
        <section class="panel lineage">
          ${bar(`版本血缘 <span class="subtitle-id">${ds().name}</span>`,
            ib('list',s.list?'git-fork':'list',s.list?'切换为血缘图':'切换为提交列表')+
            ib('wide',s.wide?'minimize':'maximize',s.wide?'还原布局':'展开血缘图'),
            `单父版本 · 1 条主线 / 2 条独立工作分支`)}
          ${s.list?listing():graph()}
        </section>${snapshot()}
      </div>`;
  }

  function compare() {
    const options = ds().history.filter(c=>c.key!==s.rev).map(c=>[c.key,`${c.tag} · ${c.branch} · ${c.author} · ${short(c.id)}`]);
    dialog('选择对比版本',`<p>${ds().name} · 两侧使用同一病例，目标固定为所选快照。</p>
      <div class="field"><label>左侧 · 基准 Commit</label>${select('base','选择基准版本',options,s.base)}</div>
      <div class="field"><label>右侧 · 固定 Commit</label><div class="readonly">${rev().tag} · ${rev().branch} · ${rev().author} ${copy(rev().id)}</div></div>`,
      btn('close','取消')+btn('go','开始对比','arrows-diff','primary',2));
  }
  function restorePreview() {
    const target=head();
    const choices=ds().history.filter(c=>c.key!==target.key);
    dialog('创建恢复版本',`<p>从历史快照恢复内容，原有版本和存证记录将保留。</p>
      <div class="field"><label>恢复来源 Commit</label>${select('restore-source','恢复来源',choices.map(c=>
        [c.key,`${c.tag} · ${c.branch} · ${short(c.id)} · ${c.author}`]),s.rev!==target.key?s.rev:target.parent)}</div>
      ${kv([['目标分支',target.branch],['唯一父版本',target.tag+' '+copy(target.id)]])}
      ${note('teal','基于当前分支头生成新的恢复 Commit','目标分支头向前推进，所选历史版本仅作为内容来源。')}`,
      btn('close','取消')+btn('restore-confirm','创建恢复 Commit','restore','primary'));
  }
  function click(a) {
    switch(a) {
      case 'inspect':go(2,true);break;
      case 'compare':compare();break;
      case 'list':s.list=!s.list;draw();break;
      case 'wide':s.wide=!s.wide;draw();break;
      case 'restore':if(can('commit'))restorePreview();break;
      case 'restore-confirm':{
        if(!can('commit'))return;
        Model.commitFrom(el('[data-input="restore-source"]').value);
        close();draw();UI.toast('已创建恢复版本 · '+rev().tag);break;
      }
      case 'manifest':dialog('Manifest v4 · 清单详情',`<h3>${ds().name} · ${rev().tag}</h3>
        <p>${ds().summary}</p>
        ${kv([['文件总数',fmt(ds().files)],['对象体积',ds().size],['顶层清单',ds().manifest],
          ['CaseShard v1',ds().cases.length+' 个病例分片'],['清单 SHA-256',copy(rev().manifest,10,6)],
          ['Merkle Root v2',copy(rev().root,10,6)]])}
        ${note('teal','按病例分片','顶层清单只引用病例分片。打开某个病例时，按需读取对应的对象条目。')}`,
        btn('go','查看抽检路径','sitemap','primary',4));break;
    }
  }
  const observer=new ResizeObserver(entries=>entries.forEach(({target})=>{
    if(!target.isConnected)return;
    if(target.matches('.graph'))lines(target);
    else Viewer.thumbnail(target,Number(target.dataset.thumbnail));
  }));
  function after() {
    observer.disconnect();
    document.querySelectorAll('[data-thumbnail]').forEach(canvas=>observer.observe(canvas));
    const box=el('.graph');
    if(box) {
      observer.observe(box);lines(box);
      const scroll=el('.graph-scroll'), active=box.querySelector('.selected');
      if(active.offsetLeft+active.clientWidth>scroll.clientWidth) scroll.scrollLeft=active.offsetLeft+active.clientWidth-scroll.clientWidth;
    }
  }
  return {render,click,after,change(key,v){if(key==='base')s.base=v;}};
})();
