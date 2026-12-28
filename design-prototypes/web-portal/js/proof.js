'use strict';

const Proof = (() => {
  const {s,ds,rev,caseName,path,middle,defectPath,fmt,verdict,checkId,sample,observedRoot,trustBasis} = Model;
  const {el,btn,ib,ico,pill,copy,act,head,bar,seg,caseSelect,select,note,boundary,draw} = UI;
  const results={
    PASS:['比对一致','green','circle-check-filled'],
    MISMATCH:['内容不匹配','red','alert-circle'],
    INCOMPLETE:['证据不完整','amber','alert-triangle'],
  };
  const expected=()=>Model.imageHash(rev(),defectPath());
  const changed=()=>sample(expected()+'changed');
  const historical=()=>s.scope==='EVIDENCE_REPLAY';
  const local=()=>trustBasis()==='LOCAL_SNAPSHOT';
  const fileAlert=()=>s.scene==='tamper';
  const basisLabel=()=>local()?'仅本地快照 · 未上链':'Besu 链上锚定';
  const measured=()=>s.missing&&historical()?null:observedRoot();
  function summary() {
    const code=verdict();
    if(historical()&&fileAlert())return [
      code==='PASS'?'历史证据一致 · 存在文件告警':'历史证据不完整 · 存在文件告警',
      'amber','alert-triangle',
    ];
    if(code==='PASS'&&historical())return ['历史证据一致 · 未核验当前文件','indigo','clock'];
    if(code==='PASS'&&local())return ['本地快照比对一致','teal','circle-check'];
    return results[code];
  }
  const footprint=()=>s.proof==='case'?caseName():path();
  function matrix() {
    const code=verdict(),[title,tone,icon]=summary();
    const values=[
      ['database',local()?'本地冻结快照':'数据库记录','Commit 冻结摘要',rev().root],
      ['file-check',historical()?'历史证据重放':'链下重算实测',historical()?'从根版本重放到目标快照':'FULL · '+fmt(ds().files)+' 份文件',measured()],
    ];
    if(!local())values.push(['cube','Besu 链上承诺','ReleaseCommitment',s.missing?null:rev().root]);
    return `<section class="panel verification">
      <div class="result-head"><div role="status"><span class="ink-${tone}">${ico(icon,26)} <strong>${title}</strong></span>${pill((historical()?'仅重放 · ':'')+code,tone)}</div>
        <div class="result-tools"><label class="check-line"><input type="checkbox" data-input="missing" ${s.missing?'checked':''}>模拟证据缺失</label>
          ${seg('scope',[['FULL','FULL 全量重算'],['EVIDENCE_REPLAY','EVIDENCE_REPLAY 证据重放']],s.scope,'核验范围')}</div>
      </div>
      <div class="matrix ${local()?'local-matrix':''}">${values.map(([glyph,name,sub,val])=>{
        const mismatch=val&&val!==rev().root;
        const css=!val?'amber':mismatch?'red':glyph==='database'?'slate':glyph==='cube'||historical()?'indigo':'green';
        return `<div class="matrix-cell ${mismatch?'off':''}">
          <div>${ico(glyph,19)}<strong>${name}</strong>
           ${pill(!val?'不可获取':mismatch?'不一致':glyph==='database'?'基准':'一致',css,!val?'alert-triangle':mismatch?'circle-x':glyph==='database'?'lock':'check')}</div>
          <small>${sub}</small>
          <span class="digest">${val?copy(val,10,6):'缺少可比对的 Merkle Root'}</span>
        </div>`;
      }).join('')}</div>
      <div class="result-caption"><span>${historical()?'仅重放历史证据，未读取当前文件字节。':'逐文件重算 SHA-256，按 Merkle v2 归约比对。'}</span>
        <code>${checkId()}</code></div>
    </section>`;
  }
  function tampered() {
    const before=['A4','2D','00','10','B1','C0','23','4F','0A','16','00','D3','2F','11','B3','90'];
    return `<section class="mismatch panel">
      <div class="mismatch-head">
        <div>${ico('alert-circle',22)}<strong>检测到 1 字节变化</strong>${pill('MISMATCH','red')}</div>
        ${btn('locate','定位到抽检图','target','small')+btn('byte-toggle',s.byteOpen?'收起差异':'展开字节级差异',s.byteOpen?'chevron-up':'chevron-down','small','','aria-expanded="'+s.byteOpen+'"')}
      </div>
      <code class="bad-path">${defectPath()}</code>
      <div class="byte-pair"><span>冻结 SHA-256　${copy(expected())}</span><span>实测 SHA-256　${copy(changed())}</span></div>
      ${s.byteOpen?`<div class="hex-scroll"><div class="hex">
        <code>偏移量 0x00001A37 · 4F → 4E</code>
        ${['冻结','实测'].map((label,j)=>`<div><b>${label}</b>00001A30 ${before.map((v,i)=>i===7?`<mark>${j?'4E':v}</mark>`:v).join(' ')}</div>`).join('')}
      </div></div>`:''}
    </section>`;
  }
  function evidenceState() {
    const missing=s.missing?note('amber','证据不可获取',
      (local()?'模拟缺少父版本变更集原文。':'模拟缺少链上回执。')+(verdict()==='MISMATCH'?'已实测的文件差异仍然成立。':'证据不足，不能推断文件是否被改动。'),
      btn('missing-reset','恢复证据','refresh','small')):'';
    if(!fileAlert()) return missing;
    if(historical())return missing+note('amber','当前文件另有篡改告警','历史证据重放不覆盖最新文件内容，请切回全量重算定位异常。',btn('scope','全量重算','file-search','small','FULL'));
    return missing+tampered();
  }

  // 路径值均为稳定的示意数据。单切片路径先经过病例层，整病例从已知分片根起步。
  function pathData() {
    const below=s.proof==='slice'?[10,11,1,9][s.ds]:0;
    const above=Math.ceil(Math.log2(ds().cases.length));
    const total=below+above;
    const hit=!historical()&&s.scene==='tamper'&&s.caseIndex===ds().pick&&
      (s.proof==='case'||s.slice===middle()||s.ds===2);
    const root=hit?observedRoot():rev().root;
    const leaf=hit?changed():Model.imageHash(rev(),path());
    const shard=sample(rev().root+caseName()+(hit?'delta':''));
    const values=[below?leaf:shard];
    const siblings=[];
    for(let i=0;i<total;i++) {
      const lower=i<below;
      const offset=lower?i:i-below;
      const position=lower?(s.ds===2?0:s.slice-1):s.caseIndex;
      const key=lower?caseName()+'-'+s.slice:'dataset-'+caseName();
      siblings.push({side:(position>>offset)&1?'left':'right',hash:sample(rev().root+key+'sib'+offset)});
      values.push(i+1===total?root:i+1===below?shard:sample((lower?leaf:shard)+'node'+offset));
    }
    return {below,above,total,hit,root,leaf,shard,values,siblings,bytes:total*32};
  }
  function group(type,offset,count,step) {
    return `<div class="proof-group ${type}">
      <div class="group-caption"><b>${offset===0&&type==='case'?'病例内':'数据集'}</b>
        <code>${type}_siblings</code><small>${count} × 32 B</small></div>
      <div class="step-band" style="--steps:${count}">
        ${Array.from({length:count},(_,i)=>{
          const level=i+1+offset;
          return `<button class="proof-step ${level<=step?'traced':''} ${level===step?'active':''}" ${act('proof-step',level)}
            aria-label="${type}_siblings 第 ${i+1} 层" aria-pressed="${level===step}" title="${type}_siblings[${i}]">
            <span class="sibling"></span><span class="junction">${i+1}</span>
          </button>`;
        }).join('')}
      </div></div>`;
  }
  function proofGraph() {
    const {below,above,total,hit,values,siblings,bytes}=pathData();
    const step=s.level??total, bad=hit, end=step===total;
    const active=step?step-1:0;
    const result=bad?['路径不匹配','red']:s.missing?['缺少核验依据','amber']:
      historical()?['历史路径匹配','indigo']:local()?['本地路径匹配','teal']:['路径匹配','green'];
    const isSlice=s.proof==='slice';
    const target=local()?'本地冻结根':'链上承诺';
    return `<section class="panel proof-card" id="proof-path">
      ${bar('Merkle v2 轻量抽检',seg('proof-mode',[['slice',s.ds===2?'单文件':'单切片'],['case','整病例']],s.proof,'包含证明粒度'),
        'CaseShard v1 · 两级包含证明')}
      <div class="proof-selection"><div class="row">${caseSelect()}
        ${isSlice?(s.ds===2?pill('volume.nii.gz','slate','file'):select('proof-slice','选择切片',
            Array.from({length:ds().slices},(_,i)=>[i+1,'IM-'+Model.pad(i+1)+'.dcm']),s.slice,'mono')):pill('病例分片根','teal','stack-2')}
        ${btn('proof-view','检视影像','scan-eye','link small')}</div>
        <div class="proof-size"><strong>${bytes} B</strong><span>兄弟哈希<br>共 ${total} 层</span></div>
      </div>
      <div class="path-scroll"><div class="path-flow ${isSlice?'':'whole'} ${bad?'bad':''}">
        <button class="proof-terminal ${step===0?'current':''}" ${act('proof-step',0)}>
          ${ico(isSlice?'file-check':'stack-2',23)}<b>${isSlice?'对象摘要':'CaseShard'}</b><small>${isSlice?'SHA-256':'病例根'}</small></button>
        ${below?group('case',0,below,step)+`<button class="proof-terminal ${step>=below?'reached':''}" ${act('proof-step',below)}>
          ${ico('stack-2',22)}<b>CaseShard</b><small>病例根</small></button>
          <span class="shard-origin">${ico('stack-2',18)}病例根</span>`:''}
        ${group('dataset',below,above,step)}
        <button class="proof-terminal root ${end?'reached':''}" ${act('proof-step',total)}>
          ${ico(s.missing?'alert-triangle':local()?'lock':'cube',22)}<b>Merkle Root</b><small>${s.missing?'缺少证据':target}</small></button>
      </div></div>
      <div class="step-detail">
        <div class="step-controls">${ib('proof-step','chevron-left','上一层',step-1,'',step===0?'disabled':'')}
          <code>${step} / ${total}</code>${ib('proof-step','chevron-right','下一层',step+1,'',end?'disabled':'')}
          ${btn('play-path','逐层归约','player-play','small')}</div>
        ${step?`<span>${siblings[active].side==='left'?'左':'右'}兄弟 ${copy(siblings[active].hash,5,3)}</span>`:''}
        <span>${end?'归约根':step?'本层结果':'起点'} ${copy(values[step],6,4)}</span>
        ${end?pill(result[0],result[1],bad||s.missing?'alert-circle':'circle-check'):pill('归约中','teal')}
      </div>
      <div class="proof-foot">${ico('info-circle',16)}<p>${historical()?'历史路径不证明当前文件字节一致。':''}以${target}为依据，取得${isSlice?'目标对象':'病例分片根'}${local()?'和冻结清单':'、可信根和存证回执'}后，可用 ${bytes} B 兄弟哈希离线抽检，无需下载 ${ds().size} 全量数据。仅覆盖所选${isSlice?'对象':'病例'}。</p></div>
    </section>`;
  }
  function render() {
    return `${head('完整性核验',btn('export','导出离线证据包','download','primary'),
      `${ds().name} · ${rev().tag}　${pill(basisLabel(),local()?'slate':'indigo',local()?'lock':'link')} <code>${trustBasis()}</code>`)}
      ${matrix()}${evidenceState()}${proofGraph()}${boundary}`;
  }
  function exportBundle() {
    const p=pathData();
    const mismatch=fileAlert()&&!historical();
    UI.download('MedProvenance-'+checkId()+'.json',{
      mock:true,notice:'原型演示。模拟标识与路径不构成真实密码学证明。兄弟哈希体积不包含此 JSON 的封装、元数据和可信根。',
      dataset:ds().name,commit_id:rev().id,ref:rev().branch,verification_id:checkId(),scope:s.scope,result:verdict(),
      trust_basis:trustBasis(),summary:summary()[0],current_bytes_checked:!historical(),
      current_file_alert:fileAlert(),evidence_availability:s.missing?'MISSING':'AVAILABLE',
      manifest_v4:rev().manifest,recorded_root:rev().root,observed_root:measured(),
      besu:local()||s.missing?null:{merkle_root:rev().root,release_commitment:Model.commitment(),tx_hash:Model.tx(),block:Model.block()},
      mismatch:mismatch?{path:defectPath(),offset:'0x00001A37',before:'4F',after:'4E',expected_sha256:expected(),actual_sha256:changed()}:null,
      proof:{version:2,case_shard_version:1,subject:footprint(),case:caseName(),mode:s.proof,
        source:historical()?'historical':'observed',leaf:s.proof==='slice'?p.leaf:null,case_root:p.shard,
        case_siblings:p.siblings.slice(0,p.below),dataset_siblings:p.siblings.slice(p.below),sibling_bytes:p.bytes,
        computed_root:p.root,verdict:p.hit?'MISMATCH':s.missing?'INCOMPLETE':'PASS'},
      trust_root:local()?'仅比对本地冻结快照，未上链':'离线校验需另行取得带外可信根',
    });
  }
  let timer;
  function play(interval=230) {
    clearInterval(timer);
    const key=rev().id+footprint()+s.scene+s.scope;
    const total=pathData().total;
    s.level=0;draw();
    timer=setInterval(()=>{
      if(s.view!==4||s.role==='ops'||key!==rev().id+footprint()+s.scene+s.scope||s.level===null) {
        clearInterval(timer);return;
      }
      s.level++;
      if(s.level>=total)clearInterval(timer);
      // 固定筛选控件和滚动位置，只更新活动节点与归约结果。
      const fragment=document.createElement('template');
      fragment.innerHTML=proofGraph();
      const map=el('.path-flow');
      const controls=el('.step-detail');
      if(!map||!controls){clearInterval(timer);return;}
      map.replaceWith(fragment.content.querySelector('.path-flow'));
      controls.replaceWith(fragment.content.querySelector('.step-detail'));
      const active=el('.path-flow .active');
      if(active) {
        const track=el('.path-scroll');
        const offset=active.getBoundingClientRect().left-track.getBoundingClientRect().left;
        if(offset>track.clientWidth-50||offset<20)track.scrollLeft+=offset-track.clientWidth/2;
      }
    },interval);
  }
  function click(a,v) {
    clearInterval(timer);
    switch(a) {
      case 'scope':s.scope=v;s.level=null;s.byteOpen=false;break;
      case 'export':exportBundle();return;
      case 'missing-reset':s.missing=false;break;
      case 'byte-toggle':s.byteOpen=!s.byteOpen;break;
      case 'locate':Model.chooseCase(ds().pick);s.proof='slice';play(65);el('#proof-path').scrollIntoView({block:'center'});return;
      case 'proof-mode':s.proof=v;s.level=null;break;
      case 'proof-step':s.level=+v;break;
      case 'proof-view':UI.go(2);return;
      case 'play-path':play();return;
      default:return;
    }
    draw();
  }
  return {render,click,stop(){clearInterval(timer);s.level=null;},change(key,v,node){
    clearInterval(timer);
    if(key==='case')Model.chooseCase(+v);
    if(key==='proof-slice')s.slice=+v;
    if(key==='missing')s.missing=node.checked;
    s.level=null;
    if(key==='case'||key==='proof-slice')play(65);else draw();
  }};
})();
