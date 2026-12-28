'use strict';

const Release = (() => {
  const {s,ds,rev,job,jobKey,state,block,tx,sample,fmt,commitment,can,roles} = Model;
  const {btn,ico,act,pill,copy,head,bar,kv,dialog,note,seg,draw,lockedButton,close,boundary,esc,el} = UI;
  const registry='0x'+sample('AnchorRegistry',40);
  const publisher='0x'+sample('Publisher',40);
  const request=()=>sample(rev().id+'release-1',32);
  const workflow=()=>'rel-'+request().slice(0,12);
  const nonce=()=>1029+s.ds*1000+ds().history.indexOf(rev())*10;
  const abandonment=()=>s.abandonments.get(rev().id);
  const actor=()=>s.publishers.get(jobKey())||rev().author;
  const steps=[
    ['冻结 Commit','版本只读','lock'],
    ['候选文件复核','独立重算 · 不回写','file-check'],
    ['生成发布承诺','ReleaseCommitment','fingerprint'],
    ['机构签名','Signer · mTLS','key'],
    ['共识确认','Besu QBFT · 4 节点','cube'],
  ];
  const descriptions=[
    '固定病例分片、文件摘要、变更集和 Merkle Root。后续操作始终引用此 Commit。',
    '重新读取候选文件，验证实际对象与冻结记录的一致性。存在差异时阻断发布，复核结果不回写 Commit。',
    '将固定 Commit、清单摘要和 Merkle Root 绑定为 ReleaseCommitment，链上只记录轻量承诺。',
    'Temporal Worker 经 mTLS 调用独立 Signer。机构密钥由隔离服务保管，按 Nonce 顺序签名。',
    '四节点联盟链确认后，按合约地址、Publisher、交易回执与发布事件进行对账。',
  ];
  const modes={
    RETRYABLE:['RPC 确认超时，可从断点恢复','Temporal 已保存签名结果。查询原交易回执，沿用同一幂等键与 Nonce，避免重复发布。','恢复并重试','refresh','amber'],
    RECONCILE_FAILED:['链上已确认，事件与发布记录尚未对齐','仅重查回执并核对事件，不重新签名或提交。已确认的交易不可永久放弃。','重新对账','file-search','red'],
  };
  const busy=()=>job()==='RUNNING';
  const confirmed=()=>job()==='CONFIRMED';
  const stopped=()=>s.scene==='tamper'&&job()==='FROZEN';
  const reached=()=>confirmed()||job()==='RECONCILE_FAILED'?5:job()==='FROZEN'?1:4;
  const canRun=()=>can('release')&&!stopped()&&(job()==='FROZEN'||Object.hasOwn(modes,job()));
  const activePhases={FROZEN:'pending',RUNNING:'working',RETRYABLE:'interrupted',ABANDONED:'abandoned'};
  const phaseIcons={done:'check',error:'x',interrupted:'alert-triangle',abandoned:'ban'};
  let detail=-1;
  function progress() {
    const n=reached();
    const active=stopped()?'error':activePhases[job()];
    const explanation=active==='abandoned'&&detail===n?'发布已永久放弃，签名围栏已关闭，不再等待共识确认。':descriptions[detail];
    return `<div class="pipeline">${steps.map(([title,sub,icon],i)=>{
      const step=i<n?'done':i>n?'idle':active;
      return `<button ${act('show-step',i)} class="phase ${step} ${i===detail?'focused':''}" aria-expanded="${i===detail}">
        <span class="phase-symbol">${ico(phaseIcons[step]||icon,20)}</span>
        <strong>${title}</strong><small>${step==='abandoned'?'已永久放弃':sub}</small>
      </button>`;
    }).join('')}</div>
    ${detail>=0?`<div class="phase-info">${ico('info-circle',18)}<span>${explanation}</span>${UI.ib('show-step','x','收起说明',-1,'quiet')}</div>`:''}`;
  }
  function failure() {
    const current=job();
    if(busy()) return note('teal','发布工作流执行中','正在核对机构签名与链上回执…');
    if(stopped())return note('red','候选文件重算未通过','冻结快照已保留，修复异常后才能继续发布。',btn('open-report','定位差异','file-search','small'));
    if(current==='FROZEN')return note('teal','当前版本仅在链下冻结','发起后自动重算候选文件，复核一致再由机构签名存证。无需前置审批。',
      canRun()?btn('release-act','复核并发布','file-check','primary'):lockedButton('复核并发布','需要已授权的数据集成员身份'));
    if(confirmed()) return '';
    if(abandonment())return note('amber','ABANDONED · 已永久放弃',
      '本次发布及锚定已终结，原 Commit 保持冻结。再次发布需以当前分支头为父，创建新的 Commit 与承诺。',
      can('commit')?btn('recommit','创建新 Commit','git-commit','small'):lockedButton('创建新 Commit','仅研究人员和数据管理员可提交','small'));
    const [title,desc,action,icon,color]=modes[current];
    return `<section class="panel failure-panel">
      ${bar('Temporal 断点恢复',seg('fault',Object.keys(modes).map(x=>[x,x]),current,'故障处置演示'),'模拟故障类型')}
      <div class="section-body">
        ${note(color,title,desc,canRun()?btn('release-act',action,icon,'primary small'):lockedButton(action,'需显式数据集授权','small'))}
        <div class="recovery-grid">
          <div><small>Workflow ID</small><code>${workflow()}</code></div>
          <div><small>幂等键 · 防止重复发布</small>${copy(request())}</div>
          <div><small>Nonce 围栏 · 已锁定</small><code>${nonce()} · SQLite WAL</code></div>
        </div>
        <div class="separation"><span>${ico('lock',16)} 链上失败不影响已冻结的链下 Commit</span>
          ${lockedButton('永久放弃 · ABANDONED','仅系统管理员可在运维任务中核查处置','small')}
          ${btn('menu','切换运维视角','user-shield','link small','switch')}</div>
      </div></section>`;
  }
  function records() {
    const hasTx=confirmed()||job()==='RECONCILE_FAILED';
    const ended=abandonment();
    return `<div class="cols2">
      <section class="panel">${bar('发布承诺',pill('AnchorRegistry','indigo','cube'))}
        <div class="section-body">${kv([
          ['合约地址',copy(registry,9,6)],['机构 Publisher',copy(publisher,9,6)],
          ['发布发起人',job()==='FROZEN'?'尚未发起':actor()],
          ['Manifest v4',copy(rev().manifest,9,6)],['Merkle Root',copy(rev().root,9,6)],
          ['ReleaseCommitment',reached()<3?'待生成':copy(commitment(),9,6)],
        ])}</div>
      </section>
      <section class="panel">${bar('链上事件对账',confirmed()?pill('已匹配','green','circle-check'):ended?pill('已终结','slate','ban'):pill('待对账','amber','clock'))}
        <div class="section-body">${kv([
          ['交易 tx_hash',hasTx||ended?copy(tx(),9,6):'未取得有效回执'],
          ['区块号',hasTx||ended?copy(block()):'—'],
          ['发布事件',confirmed()?'<code>ReleaseAnchored</code>':ended?'交易回滚，无成功锚定':job()==='RECONCILE_FAILED'?'事件索引缺失':'尚无事件'],
          ['机构签名',reached()>=4?'mTLS · Signer-01':'未执行'],
          ['对账结论',confirmed()?'发布承诺与事件一致':ended?'已封存放弃证据':'尚无完整对账证据'],
          ended&&['放弃记录',ended.by+' · '+ended.at],
        ])}</div>
      </section>
    </div>`;
  }
  function render() {
    return `${head('发布存证',confirmed()?btn('open-report','完整性核验','shield-check','primary'):pill('链下已冻结','teal','lock'),
      `${ds().name} · ${rev().tag} · ${fmt(ds().files)} 份文件 · ${ds().size}`)}
      <section class="panel release-progress">
        ${bar(`${confirmed()?'正式发布已确认':busy()?'共识确认中':job()==='FROZEN'?'待发布快照':abandonment()?'发布已终结':'发布流程中断'}　${pill(state(),confirmed()?'indigo':'slate',confirmed()?'link':'lock')}`,
          copy(rev().id,9,5))}
        ${progress()}
        <div class="release-tail"><span>${ico('network',16)}Hyperledger Besu · QBFT</span>
          <span>${reached()===5?'4 / 4 个节点已同步':abandonment()?'已关闭签名围栏':job()==='FROZEN'?'尚未提交交易':'等待共识结果'}</span>
          <span>${confirmed()?btn('receipt','查看发布回执','file-description','link small'):pill(job(),abandonment()?'slate':busy()?'teal':'amber')}</span>
        </div>
      </section>
      ${s.scene==='tamper'&&confirmed()?note('red','原始发布承诺已保留','最新全量核验发现链下文件变更。历史存证依然指向冻结时的内容。',btn('open-report','查看差异','file-search','small')):''}
      ${failure()}${records()}${boundary}`;
  }
  // 运维面只接收任务及交易元数据。签名栅栏与回执检查均为本地演示。
  function operations() {
    const status=job(),record=abandonment();
    if(record)return note('slate','ABANDONED · 已永久放弃',
      `${record.workflow} · ${record.by} · ${record.at}。请求、发布记录和锚定已同步终结。`,
      btn('ops-tab','查看审计','clipboard-list','small','audit'));
    if(status==='RECONCILE_FAILED')return note('amber','已确认上链 · 仅允许对账',
      '事件索引未同步，不能通过永久放弃清除已确认的交易。',lockedButton('永久放弃','已成功锚定','small'));
    if(status!=='RETRYABLE')return '';
    return note('amber','发布任务 · '+workflow(),
      'RPC 超时不代表交易失效。永久放弃前须核查签名围栏、链上承诺和所有交易回执。',
      btn('ops-abandon','永久放弃','ban','small danger',request()));
  }
  let review;
  function opsClick(action,id) {
    if(!can('abandon')||s.opTab!=='tasks')return;
    if(id!==request()||job()!=='RETRYABLE') {
      close();draw();UI.toast('任务状态已变化，未执行放弃');return;
    }
    if(action==='ops-abandon') {
      review=null;
      dialog('永久放弃发布',kv([['工作流',workflow()],['预期状态','RETRYABLE'],['签名 Nonce',nonce()]])+
        `<label class="field">放弃原因（必填）<textarea id="abandon-reason" required maxlength="160" rows="3" placeholder="请填写运维原因，不含病例信息"></textarea></label>`+
        note('amber','提交后先核查终结条件','仅在无成功锚定、全部交易均已安全终结时，才能永久放弃本次发布。'),
        btn('close','取消')+btn('ops-check','核查终结条件','file-search','primary',id,'disabled'));
      const input=el('#abandon-reason');
      input.oninput=()=>{el('[data-act="ops-check"]').disabled=!input.value.trim();};
      input.focus();
      return;
    }
    if(action==='ops-check') {
      const reason=el('#abandon-reason')?.value.trim();
      if(!reason)return;
      review={id,reason,workflow:workflow(),expected:job(),nonce:nonce(),block:block(),tx:tx()};
      dialog('确认永久放弃',note('teal','模拟服务端核查通过','重试已暂停，签名与广播围栏已关闭。独立查询未发现成功锚定，唯一的已签尝试已回滚。')+
        kv([['工作流',review.workflow],['放弃原因',esc(reason)],['预期状态',review.expected],
          ['回滚交易',copy(review.tx)],['确认区块',copy(review.block)],['Nonce',review.nonce+' · 已消耗']])+
        note('red','此操作不可逆','请求、发布记录和锚定将同步进入 ABANDONED。再次发布相同内容必须创建新 Commit。'),
        btn('close','取消')+btn('ops-end','确认永久放弃','ban','danger',id));
      return;
    }
    if(action==='ops-end'&&review?.id===id&&review.expected===job()) {
      const at=new Date().toLocaleTimeString('zh-CN',{hour12:false});
      s.abandonments.set(rev().id,{...review,by:roles[s.role][1],at});
      s.releaseFaults.delete(jobKey());
      review=null;
      close();draw();UI.toast('已永久放弃 · 运维审计已记录');
    }
  }
  function run() {
    const key=jobKey();
    if(job()==='FROZEN')s.publishers.set(key,roles[s.role][1]);
    s.releaseFaults.delete(key);
    s.jobs.set(key,'RUNNING');
    draw();
    setTimeout(()=>{
      if(s.jobs.get(key)!=='RUNNING')return;
      s.jobs.set(key,'CONFIRMED');
      if(jobKey()===key) {
        draw();
        if(s.view===3&&s.role!=='ops')UI.toast('模拟发布已确认 · 链上事件对账一致');
      }
    },1050);
  }
  function click(a,v) {
    switch(a) {
      case 'show-step':detail=detail===+v?-1:+v;draw();break;
      case 'receipt':dialog('发布回执 · Besu QBFT',kv([
        ['Commit',copy(rev().id)],['区块号',copy(block())],['交易哈希',copy(tx())],
        ['日志索引','0'],['事件','ReleaseAnchored'],['承诺值',copy(commitment())],
        ['发起人',actor()],['Publisher',copy(publisher)],['确认状态',pill('CONFIRMED','green','circle-check')],
      ])+note('indigo','仅上链发布摘要与事件','原始影像、标注和病例清单保留在链下。'),btn('open-report','核对三方摘要','shield-check','primary'));break;
      case 'fault':
        if(s.scene==='retry'&&Object.hasOwn(modes,job())&&Object.hasOwn(modes,v)) {
          s.releaseFaults.set(jobKey(),v);draw();
        }
        break;
      case 'release-act':
        if(!canRun())return;
        dialog(modes[job()]?.[2]||'复核并发布',kv([['目标快照',copy(rev().id)],['文件数',fmt(ds().files)],
          ['操作者',roles[s.role][1]+' · '+roles[s.role][0]],['请求状态',job()],['幂等键',copy(request())]])+
          note('teal',job()==='RECONCILE_FAILED'?'仅重新读取回执，不重复提交':'保留已冻结的快照',
            job()==='FROZEN'?'按固定快照重算候选文件，复核结果不回写。':'Temporal 从当前记录继续，不会产生额外的 Commit。'),
          btn('close','取消')+btn('run-release','确认执行','check','primary',request()));break;
      case 'run-release':
        if(!canRun()||v!==request())return;
        close();run();break;
      case 'recommit':
        if(!can('commit')||!abandonment())return;
        dialog('创建新 Commit',kv([['原快照',copy(rev().id)],['分支',rev().branch],['唯一父版本',copy(Model.head().id)]])+
          note('teal','沿用原快照内容','新 Commit 将获得独立的发布身份。原请求保持永久放弃，原始证据与审计记录继续保留。'),
          btn('close','取消')+btn('confirm-recommit','确认创建','git-commit','primary',request()));break;
      case 'confirm-recommit':
        if(!can('commit')||!abandonment()||v!==request())return;
        Model.commitFrom(s.rev,false);close();draw();UI.toast('新 Commit 已冻结，可发起独立发布');break;
    }
  }
  return {render,click,operations,opsClick};
})();
