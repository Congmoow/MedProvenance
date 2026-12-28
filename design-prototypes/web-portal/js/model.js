'use strict';

// 这些值只用于界面演示。每个标识符稳定地映射到一段样例文本，不执行真实签名或摘要计算。
const Model = (() => {
  const fmt = n => n.toLocaleString('en-US');
  const pad = (n, width = 4) => String(n).padStart(width, '0');
  function sample(seed, length = 64) {
    let value = 16127;
    for (const c of seed) value = Math.imul(value ^ c.charCodeAt(0), 16777619);
    let output = '';
    while (output.length < length) {
      value = (Math.imul(value, 1664525) + 1013904223) >>> 0;
      output += value.toString(16).padStart(8, '0');
    }
    return output.slice(0, length);
  }

  const datasets = [
    {
      name: 'PROSTATEx-100K', kind: 'MR', scan: 'pelvis', modality: 'MR · SEG · SR', series: 'T2 TSE · AX',
      cases: Array.from({length:111}, (_, i) => 'ProstateX-' + pad(i)), pick:42,
      files:100633, size:'4.59 GiB', manifest:'24.8 KB', slices:36, seriesId:'T2_AX', spacing:'3.0',
      summary:'100,402 份 MR · 120 份 SEG · 111 份 SR', change:'复核前列腺病灶边界与标注', tag:'V2',
    },
    {
      name:'LUNG-PET-CT-DX', kind:'CT', scan:'chest', modality:'CT · PT · SEG · SR', series:'CT · LUNG',
      cases:['Lung_Dx-A0001','Lung_Dx-A0002'], pick:0,
      files:2143, size:'922.7 MiB', manifest:'1.1 KB', slices:186, seriesId:'CT_LUNG', spacing:'1.0',
      summary:'1,454 份 CT（含 468 张 RGB Secondary Capture）· 680 份 PT · 2 份 SEG · 7 份 SR',
      change:'补全 PET 与 CT 序列配对', tag:'V1.3',
    },
    {
      name:'CT-ORG-3D', kind:'CT', scan:'abdominal', modality:'NIfTI · Mask', series:'CT · NIfTI',
      cases:Array.from({length:6}, (_, i) => 'CT-ORG-' + pad(i+1,3)), pick:0,
      files:12, size:'179.6 MiB', manifest:'1.9 KB', slices:144, seriesId:'volume', spacing:'1.5',
      summary:'6 组三维 CT 与多器官掩码 · 12 份 .nii.gz · LAS / RAS 各 3 例',
      change:'核对 LAS / RAS 方向与配准', tag:'V1.2',
    },
    {
      name:'HCC-TACE-Seg', kind:'CT', scan:'liver', modality:'CT · SEG', series:'CT · PORTAL',
      cases:['HCC_001','HCC_002'], pick:0,
      files:699, size:'378.0 MiB', manifest:'1.0 KB', slices:168, seriesId:'CT_PORTAL', spacing:'2.5',
      summary:'690 份 CT · 9 份多帧 SEG · HCC_001 包含尺寸差异样本',
      change:'复核肝脏分割引用关系', tag:'V1.1',
    },
  ];

  const roles = {
    research:['研究人员','林知远','LZ','user','暂存、提交版本、发起发布与追溯实验'],
    steward:['数据管理员','陈昕','CX','user-cog','管理数据集、发起发布与合规清理'],
    review:['审核人员','周宁','ZN','user-check','只读暂存，发起发布与复核存证结果'],
    ops:['系统管理员','吴越','WY','user-shield','运维、审计及有条件地永久放弃发布'],
  };
  const scenes = {
    normal:['正常流转态','circle-check','green'],
    tamper:['篡改检出告警态','shield-exclamation','red'],
    retry:['链上发布故障重试态','refresh-alert','amber'],
  };
  const branches = ['main','WORK/seg','WORK/val'];
  function buildHistory(d, i) {
    // 每个版本只有一个 parent。恢复来源只记录数据出处，不参与父子连线。
    const rows = [
      ['m0',null,0,'V0','COMMITTED','林知远','导入脱敏影像与病例清单','02 09:16','a1c3d2e'],
      ['m1','m0',0,'V1','RELEASED','王昊','冻结基准影像与标注','05 14:22','4f9b76c'],
      ['m2','m1',0,'V1.0.1','COMMITTED','周宁','更新病例元数据与质检记录','14 11:08','6e2d9a1'],
      ['m3','m2',0,d.tag,'RELEASED','陈昕',d.change,'20 10:24','8d4f9a2'],
      ['s1','m1',1,'S1','COMMITTED','赵航','导入模型分割候选','09 16:35','b7e1c4d'],
      ['s2','s1',1,'S2','COMMITTED','李婧','修订分割掩码轮廓','17 13:28','c9f4e8a'],
      ['q1','m0',2,'Q1','COMMITTED','陈昕','检查训练与测试集划分','06 15:47','d2a1f0b'],
      ['q2','q1',2,'Q2','RESTORED','林知远','恢复导入时的划分配置','12 09:40','e8c7d6f','m0'],
    ];
    return rows.map(([key,parent,lane,tag,status,author,summary,at,hash,source]) => {
      const seed = d.name + key;
      let id = sample(seed,40);
      if (!i) id = hash + id.slice(7,-4) + (key === 'm3' ? 'c31b' : id.slice(-4));
      const dataSeed = d.name + (source || key);
      return {key,parent,branch:branches[lane],tag,status,author,summary,at:'2026-12-' + at,
        id,source,root:sample('root'+dataSeed),manifest:sample('manifest'+dataSeed)};
    });
  }
  datasets.forEach((d,i) => { d.history = buildHistory(d,i); });

  const s = {
    view:0, ds:0, rev:'m3', base:'m1', role:'research', scene:'normal',
    menu:'', mobile:false, compact:false, read:false, list:false, wide:false,
    caseIndex:42, slice:18, mode:'axial', preset:0, mask:true, zoom:1, angle:32, cross:false, solo:false,
    source:'all', layer:'all', expanded:false, casePage:0, selected:new Set(), openIssues:new Set(),
    jobs:new Map(), releaseFaults:new Map(), abandonments:new Map(), publishers:new Map(),
    scope:'FULL', missing:false, byteOpen:false, proof:'slice', level:null,
    govTab:0, workspaces:new Map(), impact:'', opTab:'nodes',
  };
  // 三个业务视角已获四个示例库的成员授权，运维身份无数据集授权。
  const permissions={
    commit:['research','steward'], release:['research','steward','review'],
    redact:['steward'], abandon:['ops'],
  };
  const can=operation=>permissions[operation].includes(s.role);
  const ds = () => datasets[s.ds];
  const rev = (key=s.rev) => ds().history.find(c => c.key === key);
  const head = (branch=rev().branch) => ds().history.filter(c=>c.branch===branch).at(-1);
  const caseName = () => ds().cases[s.caseIndex];
  const path = (name=caseName(), slice=s.slice) => s.ds===2 ? `${name}/volume.nii.gz` :
    `${name}/${ds().seriesId}/IM-${pad(slice)}.dcm`;
  const middle = () => Math.round(ds().slices / 2);
  const defectPath = () => path(ds().cases[ds().pick],middle());
  // 发布任务和发起人跟随固定快照，只有模拟故障随场景切换。
  const jobKey = (c=rev(), index=s.ds) => `${index}:${c.id}`;
  function job(c=rev(), index=s.ds) {
    if(s.abandonments.has(c.id))return 'ABANDONED';
    const key=jobKey(c,index);
    if(s.scene==='retry'&&s.releaseFaults.has(key))return s.releaseFaults.get(key);
    return s.jobs.get(key) || (c.status==='RELEASED' ? 'CONFIRMED' : 'FROZEN');
  }
  const pendingJob=(c=rev(),index=s.ds)=>['RUNNING','RETRYABLE','RECONCILE_FAILED'].includes(job(c,index));
  function state(c=rev(), index=s.ds) {
    if (job(c,index)==='CONFIRMED') return 'RELEASED';
    return c.source ? 'RESTORED' : 'COMMITTED';
  }
  const released = (c=rev(), index=s.ds) => state(c,index)==='RELEASED';
  const block = () => String(18426031 + s.ds*101 + ds().history.indexOf(rev())*7);
  const commitment = () => '0x' + sample('commitment'+rev().id);
  const tx = () => '0x' + sample('transaction'+rev().id);
  const trustBasis=()=>released()?'CHAIN_ANCHOR':'LOCAL_SNAPSHOT';
  const checkId = () => 'VR-' + (s.scope==='FULL'?'F':'R') + '-' + sample(rev().id+s.scene+trustBasis()+String(s.missing),8).toUpperCase();
  const observedRoot = () => s.scene==='tamper' && s.scope==='FULL' ? sample('delta'+rev().root) : rev().root;
  // 结果仅适用于本次范围。已实测的不匹配与缺证并存时保留不匹配。
  const verdict = () => observedRoot()!==rev().root ? 'MISMATCH' : s.missing?'INCOMPLETE':'PASS';
  function chooseCase(i) {
    s.caseIndex = i; s.slice = middle(); s.level = null; s.impact = ''; s.zoom = 1;
  }
  function pin(key, index=s.ds) {
    const changed = s.ds !== index;
    if (!changed && key===s.rev) return;
    if (changed) {
      ds().pinned=s.rev;
      s.ds=index;
      chooseCase(ds().pick);
      Object.assign(s,{mode:index===2?'mpr':'axial',preset:0,mask:true,angle:32,cross:false});
    }
    Object.assign(s,{rev:key, base:key==='m1'||key==='m0'?'m3':'m1', byteOpen:false, level:null, missing:false,
      expanded:false, source:'all', layer:'all', casePage:0, solo:false});
    s.openIssues.clear(); s.selected.clear();
  }
  const contentOf = c => c.contentKey?rev(c.contentKey):c.source?contentOf(rev(c.source)):c;
  // 同一对象的模拟内容标识可以跨快照复用。更新报告或划分不会改变影像字节。
  const studies={
    m0:{series:1,seg:null,report:'import',draft:true},
    m1:{series:1,seg:'baseline',report:'baseline',draft:true},
    m2:{series:2,seg:'baseline',report:'checked',draft:true,qc:true},
    m3:{series:2,seg:'reviewed',report:'final',qc:true},
    s1:{series:1,seg:'candidate',report:'baseline',draft:true},
    s2:{series:1,seg:'edited',report:'baseline',draft:true},
    q1:{series:1,seg:null,report:'import',draft:true,split:true},
  };
  const study=c=>studies[contentOf(c).key];
  const imageHash=(c,objectPath)=>sample([ds().name,objectPath,study(c).series].join('|'));
  function commitFrom(sourceKey,restore=true) {
    if(!can('commit'))return;
    const source = rev(sourceKey);
    const parent = head();
    const serial = ds().history.length - 7;
    const item = {key:'r'+serial,id:sample(parent.id+source.id,40),tag:(restore?'R':'C')+serial,
      status:restore?'RESTORED':'COMMITTED',parent:parent.key,branch:parent.branch,
      contentKey:contentOf(source).key,source:restore?source.key:null,root:source.root,manifest:source.manifest,
      author:roles[s.role][1],summary:restore?'恢复 '+source.tag+' 的快照内容':'重新冻结 '+source.tag+' 的快照内容',
      at:'2026-12-27 14:'+pad(serial%60,2)};
    ds().history.push(item);
    pin(item.key);
  }
  return {s,ds,rev,head,datasets,roles,scenes,branches,caseName,path,defectPath,middle,jobKey,job,state,
    released,block,commitment,tx,can,pendingJob,trustBasis,checkId,observedRoot,verdict,chooseCase,pin,commitFrom,contentOf,study,imageHash,fmt,pad,sample};
})();
