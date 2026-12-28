'use strict';

const App = (() => {
  const {s,ds,rev,roles,datasets,branches,scenes,job,chooseCase,pin,jobKey,pendingJob} = Model;
  const {ico,el,btn,ib,act,copy,short,pill,head,bar,dialog,close,toast,kv,table,tabs,esc} = UI;
  const views = [
    ['数据集总览','database',Hub], ['暂存审阅','clipboard-list',Staging],
    ['影像对比','photo',Viewer], ['发布存证','cube',Release],
    ['完整性核验','shield-check',Proof], ['合规与实验','flask',Governance],
  ];
  const shell = el('#shell');
  const isOps = () => s.role==='ops';
  const roleName = () => roles[s.role][0];
  function sidebar() {
    const user=roles[s.role];
    const issues=isOps()?0:Staging.count();
    return `<aside class="sidebar" aria-label="工作空间">
      <div class="brand"><img src="assets/layers.svg" width="34" height="34" alt=""><strong>MedProvenance</strong>
        ${ib('mobile','x','关闭导航','','quiet mobile-only')}</div>
      <nav>${views.map(([name,icon],i)=>`<button type="button" ${act('go',i)} title="${name}" ${s.view===i?'aria-current="page"':''}>
        ${ico(icon,21)}<span>${name}</span>${i===1&&issues>0?'<b class="count">'+issues+'</b>':''}
        ${i===4&&s.scene==='tamper'&&!isOps()?'<b class="red-dot"></b>':''}</button>`).join('')}</nav>
      <div class="sidebar-bottom">
        <div class="health"><button ${act('health')} title="系统状态与任务"><i class="led ${pendingJob()?'warn':''}"></i><span>系统状态</span></button>
          ${ib('compact',s.compact?'layout-sidebar-left-expand':'layout-sidebar-left-collapse',s.compact?'展开导航':'收起导航','','quiet')}</div>
        <button class="profile" ${act('menu','profile')} aria-expanded="${s.menu==='profile'}" aria-label="用户菜单 · ${user[1]} · ${user[0]}" title="用户菜单 · 显示偏好">
          <b class="avatar">${user[2]}</b><span><strong>${user[1]}</strong><small>${user[0]}</small></span>${ico('chevron-up',16)}</button>
      </div>${s.menu==='profile'?profileMenu():''}
    </aside>`;
  }

  function profileMenu() {
    return `<section class="popover from-profile" aria-label="用户菜单">
      <button class="menu-line" ${act('display-open')} aria-haspopup="dialog" aria-label="显示偏好">
        ${ico('device-desktop-cog',20)}<span>显示偏好<small data-display-summary>${DisplayPreferences.summary()}</small></span>${ico('chevron-right',15)}
      </button>
      <button class="menu-line" ${act('menu','switch')}>${ico('adjustments-horizontal',20)}<span>角色与场景</span>${ico('chevron-right',15)}</button>
    </section>`;
  }

  function switcher() {
    return `<section class="popover switcher" aria-label="原型评审">
      <div class="popover-h"><strong>原型评审</strong>${pill('本地模拟','slate')}${ib('menu','x','收起评审栏','','quiet')}</div>
      <p class="group-label">角色视角</p>
      <div class="role-grid">${Object.entries(roles).map(([key,[name,,,icon]])=>
        btn('role',name,icon,'',key,`aria-pressed="${s.role===key}"`)).join('')}</div>
      <p class="permission">${roles[s.role][4]}</p><hr>
      <p class="group-label">演示场景</p>
      ${Object.entries(scenes).map(([key,[name,icon,color]])=>`<button class="menu-line" ${act('scene',key)} aria-pressed="${s.scene===key}">
        <span class="ink-${color}">${ico(icon)}</span>${name}${key===s.scene?ico('check',16):''}</button>`).join('')}
      <div class="menu-foot">${btn('reset','重置本次演示','refresh','quiet small')}</div>
    </section>`;
  }
  function choices(key, items, selected) {
    return s.menu===key?`<div class="popover choices">${items.map(([value,label,sub])=>
      `<button class="menu-line" ${act(key,value)} aria-pressed="${selected===value}"><span>${label}${sub?`<small>${sub}</small>`:''}</span>${selected===value?ico('check',16):''}</button>`).join('')}</div>`:'';
  }
  function topbar() {
    const crumb = (key,icon,name,menu) => `<div class="menu-wrap ${key}-wrap"><button class="crumb" ${act('menu',key)} aria-expanded="${s.menu===key}">${ico(icon,18)}${name}${ico('chevron-down',14)}</button>${menu}</div>`;
    const context=isOps()?`<div class="context">${ico('server')}<b>运维控制台</b>${ico('chevron-right',15)}${ico('lock',16)}<span>数据访问受限</span></div>`:
      `<div class="context">
        ${crumb('dataset','database',ds().name,choices('dataset',datasets.map((d,i)=>[i,d.name,d.modality]),s.ds))}
        ${ico('chevron-right',15)}
        ${crumb('branch','git-branch',rev().branch,choices('branch',branches.map(b=>[b,b,'分支头 · '+short(Model.head(b).id)]),rev().branch))}
        ${ico('chevron-right',15)}
        <div class="menu-wrap version-wrap"><div class="snapshot-key">${ico('lock',16)}${copy(rev().id)}
          ${ib('menu','chevron-down','选择固定 Commit 快照','commit','quiet',`aria-expanded="${s.menu==='commit'}"`)}</div>
          ${choices('commit',ds().history.filter(c=>c.branch===rev().branch).reverse().map(c=>[c.key,c.tag+' · '+short(c.id),c.author+' · '+c.summary]),s.rev)}
        </div></div>`;
    return `<header class="topbar">${ib('mobile','menu-2','打开导航','','quiet mobile-only')}${context}
      <div class="top-actions">
        ${s.scene!=='normal'?btn('scene-link',scenes[s.scene][0],scenes[s.scene][1],`scenario ${scenes[s.scene][2]}`):''}
        <div class="menu-wrap">${btn('menu','<span>原型评审</span>'+ico('chevron-down',14),'adjustments-horizontal','switch-trigger '+s.scene,'switch',`aria-label="原型评审" aria-expanded="${s.menu==='switch'}" title="${roleName()} · ${scenes[s.scene][0]}"`)}
        ${s.menu==='switch'?switcher():''}</div>
        ${ib('notifications','bell','通知中心','','quiet bell '+(s.read?'':'unread'))}
      </div></header>`;
  }

  function opsContent() {
    const data = [
      ['Besu QBFT','4 / 4 节点在线','区块同步完成','green'],
      ['Signer · mTLS','双向认证正常','Nonce 围栏已启用','green'],
      ['Temporal','Worker 在线',pendingJob()?'发布任务等待处置':'任务队列正常',pendingJob()?'amber':'green'],
      ['受限影像代理','授权检查启用','仅返回已授权快照','green'],
    ];
    if(s.opTab==='audit') return table(['时间','主体','审计操作','结果'],[
      ...Array.from(s.abandonments.values()).reverse().map(r=>[r.at,r.by,
        `永久放弃 · ${r.workflow}<small class="audit-reason">${esc(r.reason)}</small>`,pill('ABANDONED','slate')]),
      ['14:32:10','ops-04','检查服务健康状态',pill('成功','green')],
      ['14:31:44','ops-04','请求未授权的数据集内容',pill('拒绝','red')],
      ['14:27:32','temporal-worker','请求机构签名',pill('已记录','indigo')],
    ]);
    if(s.opTab==='tasks') return Release.operations()+table(['Temporal 队列','任务类型','执行节点','任务状态'],[
      ['mvm-default','发布事件对账','worker-01',pendingJob()?pill(job(),'amber'):job()==='CONFIRMED'?pill('已完成','green'):pill(job()==='ABANDONED'?'ABANDONED':'尚未发起')],
      ['mvm-imaging-qc','深度像素质检','worker-02',pill('运行中','teal')],
      ['mvm-default','完整性核验','worker-01',s.scene==='tamper'?pill('告警已送达','red'):pill('已完成','green')],
    ]);
    return table(['服务','运行状态','详情'],data.map(([service,title,detail,tone])=>[service,pill(title,tone),detail]))+
      `<div class="node-strip">${[1,2,3,4].map(i=>`<span><i class="led"></i>besu-0${i} · ${i*3+11} ms</span>`).join('')}</div>`;
  }
  function locked() {
    return `${head(views[s.view][0],pill('系统管理员','slate','user-shield'))}
      <div class="panel access"><div class="lock-sign">${ico('lock-access',34)}</div>
        <h2>运维身份无默认数据访问权 · 需显式数据集授权</h2>
        <p>病例、影像、清单和实验输入均已锁止。可在下方检查服务与审计记录。</p>
        ${btn('menu','切换角色视角','users','','switch')}</div>
      <section class="panel">${bar('运维状态',pill('仅运维元数据','teal','shield-lock'))}
        ${tabs('ops-tab',[['nodes','节点与 Signer','server'],['audit','操作审计','clipboard-list'],['tasks','运维任务','activity']],s.opTab)}
        ${opsContent()}</section>`;
  }

  function paint() {
    const last=document.activeElement;
    const action=last?.dataset.act, input=last?.dataset.input, val=last?.dataset.val;
    const prevY=window.scrollY;
    const viewer=s.view===2&&!isOps();
    shell.className=`${s.mobile?'show-nav':''} ${s.compact?'compact':''}`;
    document.title=views[s.view][0]+' · MedProvenance';
    shell.innerHTML=`${sidebar()}${s.mobile?'<button class="nav-shade" data-act="mobile" aria-label="关闭导航"></button>':''}
      <div class="workspace">${topbar()}<main id="page" tabindex="-1" class="${viewer?'viewer-page':''}">${isOps()?locked():views[s.view][2].render()}</main></div>`;
    if(!isOps()) views[s.view][2].after?.();
    if(action||input) {
      const next=Array.from(shell.querySelectorAll(action?'[data-act]':'[data-input]')).find(x=>
        input?x.dataset.input===input:x.dataset.act===action&&x.dataset.val===val);
      next?.focus({preventScroll:true});
    }
    if(prevY) window.scrollTo({top:prevY,behavior:'instant'});
  }
  function go(view,solo=false) {
    close();
    el('#toast').classList.remove('show');
    if(s.view===4)Proof.stop();
    Object.assign(s,{view:Number(view),menu:'',mobile:false});
    if(s.view===2)s.solo=solo;
    paint();
    window.scrollTo(0,0);
    el('#page').focus({preventScroll:true});
  }
  function notifications() {
    s.read=true; paint();
    const items=isOps()?[['server','节点巡检完成','四个验证节点均已同步','health','']]:
      [['clipboard-list',Staging.count()?'暂存区有待审异常':'暂存检查未发现异常','查看语义门禁与分层预览','go',1],
       ['shield-check',s.scene==='tamper'?'全量核验发现内容变化':'核验报告可查看',ds().name+' · '+rev().tag,'go',4],
       ['cube',pendingJob()?'发布任务需要处置':'发布记录与签名服务','查看签名与事件对账','go',3]];
    dialog('通知中心',items.map(([icon,title,detail,a,v])=>`<button class="menu-line" ${act(a,v)}>${ico(icon,20)}
      <span>${title}<small>${detail}</small></span>${ico('chevron-right',16)}</button>`).join(''));
  }
  function scenario(value) {
    if(value==='normal') Object.assign(s,{missing:false,level:null,byteOpen:false});
    if(value==='tamper') {
      Object.assign(s,{scope:'FULL',missing:false,proof:'slice',byteOpen:false});
      chooseCase(ds().pick);
    }
    s.scene=value;
    if(value==='retry'&&!['ABANDONED','RUNNING','RECONCILE_FAILED'].includes(job()))s.releaseFaults.set(jobKey(),'RETRYABLE');
    s.read=false;
    if(isOps()) {s.opTab=value==='retry'?'tasks':'nodes';go(s.view);return;}
    go(value==='tamper'?4:value==='retry'?3:s.view);
  }
  function dispatch(action,val,node) {
    if(action==='menu') {
      s.menu=s.menu===val?'':val;
      if(val==='switch'&&s.mobile) s.mobile=false;
      paint();return;
    }
    if(action==='display-open') {
      s.menu='';s.mobile=false;paint();
      el(matchMedia('(max-width:980px)').matches?'.topbar .mobile-only':'.profile').focus({preventScroll:true});
      DisplayPreferences.open();return;
    }
    if(s.menu) { s.menu=''; if(!['role','scene','commit','branch','dataset'].includes(action)) paint(); }
    switch(action) {
      case 'display-reset':DisplayPreferences.reset();return;
      case 'go': go(val); return;
      case 'close': close(); return;
      case 'copy': UI.clipboard(val);return;
      case 'compact': s.compact=!s.compact;paint();return;
      case 'mobile': s.mobile=!s.mobile;paint();return;
      case 'notifications': notifications();return;
      case 'health':
        if(isOps()) {s.opTab='nodes';go(s.view);}
        else dialog('系统状态',kv([['审阅门户',pill('在线','green')],['影像访问','按数据集授权'],
          ['发布服务',pendingJob()?pill('有待处理任务','amber'):pill('正常','green')],
          ['当前身份',roleName()]])+'<p>节点详情、运维任务和操作审计可在系统管理员视角查看。</p>');
        return;
      case 'ops-tab': s.opTab=val;paint();return;
      case 'role':
        s.role=val;s.read=false;
        if(isOps())s.opTab=pendingJob()||job()==='ABANDONED'?'tasks':'nodes';
        go(s.view);toast('当前视角 · '+roleName());return;
      case 'scene': scenario(val);return;
      case 'scene-link': go(s.scene==='tamper'?4:3);return;
      case 'reset': dialog('重置本次演示','<p>清除本页内模拟的暂存、恢复版本、发布记录和清理工作区，返回初始视角。保留主题与字号偏好。</p>',btn('close','取消')+btn('reset-yes','重置演示','refresh','primary'));return;
      case 'reset-yes': if(location.hash) location.hash='';location.reload();return;
    }
    if(isOps()) {
      if(action.startsWith('ops-'))Release.opsClick(action,val);
      return;
    }
    switch(action) {
      case 'dataset':
        if(+val!==s.ds)pin(datasets[+val].pinned||'m3',+val);
        go(s.view,s.solo);return;
      case 'branch': pin(Model.head(val).key);go(s.view);return;
      case 'commit': pin(val);paint();return;
      case 'inspect-case': {
        const i=ds().cases.indexOf(val);
        if(i===-1)return;
        chooseCase(i);go(2);return;
      }
      case 'open-report': s.scope='FULL';s.missing=false;go(4);return;
    }
    views[s.view][2].click?.(action,val,node);
  }

  document.addEventListener('click',e=>{
    const node=e.target.closest('[data-act]');
    if(node&&!node.disabled) dispatch(node.dataset.act,node.dataset.val??'',node);
    else if(s.menu&&!e.target.closest('.popover')) {s.menu='';paint();}
  });
  document.addEventListener('change',e=>{
    const {input}=e.target.dataset;
    if(!input||isOps()) return;
    if(input==='case'&&s.view!==4) {chooseCase(Number(e.target.value)); paint();}
    else views[s.view][2].change?.(input,e.target.value,e.target);
  });
  document.addEventListener('keydown',e=>{
    if(el('#dialog').open) return;
    if(e.key==='Escape'&&(s.menu||s.mobile)) {s.menu='';s.mobile=false;paint();}
    else if(s.view===2&&!isOps()&&!e.target.matches('select,input,textarea')) Viewer.keydown(e);
  });

  function deepLink() {
    const parts=location.hash.slice(1).split('/');
    if(parts[0]!=='inspect')return false;
    if(isOps()) {go(2);return true;}
    const [,index,base,target,which,slice]=parts;
    const valid=parts.length===6&&[index,which,slice].every(n=>/^\d+$/.test(n));
    const data=valid?datasets[Number(index)]:undefined;
    const a=data?.history.find(c=>c.id===base), b=data?.history.find(c=>c.id===target);
    if(!a||!b||a===b||!data.cases[Number(which)]||!Number.isInteger(+slice)||+slice<1||+slice>data.slices) {
      close();s.menu='';s.mobile=false;paint();
      toast('定位链接无效，已保留当前快照');return true;
    }
    pin(b.key,+index);s.base=a.key;chooseCase(+which);s.slice=+slice;
    go(2);return true;
  }
  window.addEventListener('hashchange',deepLink);
  return {paint,go,start(){if(!deepLink())paint();}};
})();
App.start();
