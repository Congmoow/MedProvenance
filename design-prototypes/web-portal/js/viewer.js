'use strict';

const Viewer = (() => {
  const {s,ds,datasets,rev,caseName,path,sample,pad,middle,study,imageHash} = Model;
  const {ico,btn,ib,copy,short,kv,bar,note,pill,select,caseSelect,seg,dialog,draw,table,el} = UI;
  const images = new Map();
  function load(name) {
    if(!images.has(name)) {
      const image=new Image();
      images.set(name,image);
      image.src='assets/'+name+'.jpg';
    }
    return images.get(name);
  }
  function ready(names,canvas,paint) {
    const needed=names.map(load);
    if (needed.every(image=>image.complete&&image.naturalWidth)) paint();
    else Promise.all(needed.map(image=>image.decode())).then(()=>{
      if(canvas.isConnected)paint();
    }).catch(()=>{if(canvas.isConnected)UI.toast('本地影像资源未能加载，请保持 assets 与入口文件在同一目录');});
  }

  // 四张相邻断面是模拟序列的关键帧。MPR 的冠状和矢状面分别来自独立的合成图。
  function frame(ctx,source,cell,x,y,size) {
    const image=load(source);
    const n=image.naturalWidth/2;
    ctx.drawImage(image,(cell%2)*n+4,Math.floor(cell/2)*n+4,n-8,n-8,x,y,size,size);
  }
  const masks=[
    [[.454,.511,.057,.051],[.46,.584,.049,.046],[.462,.59,.052,.04]],
    [[.746,.536,.041,.038],[.735,.43,.048,.041],[.561,.42,.047,.036]],
    [[.294,.596,.095,.058],[.349,.441,.072,.073],[.544,.482,.056,.058]],
    [[.269,.45,.092,.082],[.233,.334,.059,.047],[.353,.36,.083,.072]],
  ];
  function contour(ctx,index,plane,variant,color,t,scale=1) {
    const [x,y,rx,ry]=masks[index][plane];
    const factor=scale*(.86+.28*variant)*Math.sqrt(Math.max(.05,1-3.78*(t-.5)**2));
    ctx.beginPath();
    for(let k=0;k<=80;k++) {
      const a=2*Math.PI*k/80;
      const r=factor*(1+.1*Math.sin(3*a+.8)+.057*Math.cos(5*a+t)+.032*Math.sin(9*a+variant)+variant*.085*Math.cos(a));
      const px=x+rx*r*Math.cos(a)+.02*(t-.5);
      const py=y+ry*r*Math.sin(a)+.011*variant;
      if(k===0)ctx.moveTo(px,py);else ctx.lineTo(px,py);
    }
    ctx.closePath();
    ctx.fillStyle=color+'61';ctx.strokeStyle=color;ctx.lineWidth=.0033;
    ctx.fill();ctx.stroke();
  }
  function thumbnail(canvas,index) {
    const source=index===2?'coronal':datasets[index].scan;
    ready([source],canvas,()=>{
      const box=canvas.getBoundingClientRect();
      if(!box.width)return;
      const ratio=box.width/box.height;
      canvas.width=680;canvas.height=Math.round(680/ratio);
      const ctx=canvas.getContext('2d');
      const size=canvas.height*[1.11,1.19,1.19,1.19][index];
      ctx.fillStyle='#06080a';ctx.fillRect(0,0,680,canvas.height);
      ctx.translate((680-size)/2,(canvas.height-size)/2);
      ctx.scale(size,size);
      ctx.filter=['brightness(.92) contrast(1.1)','contrast(1.1)','brightness(.96)','contrast(1.1)'][index];
      frame(ctx,source,index===2?2:1,0,0,1);
      ctx.filter='none';
      if(index===0||index===3)contour(ctx,index,0,1,index===0?'#31e1ca':'#ffab47',.5,1.13);
    });
  }
  const presets = () => s.ds===0 ? [
    ['T2 标准',800,400,1,1],['高对比',520,300,1.45,1.14],['宽窗',1250,580,.72,1.11],['低窗位',720,265,1.08,1.34],
  ] : [
    s.ds===1?['肺窗',1500,-600,1,1]:['软组织',400,40,1,1],
    ['骨窗',1800,450,.76,.8],['肝窗',160,60,1.68,1.13],
    s.ds===1?['纵隔窗',350,50,1.42,.86]:['肺窗',1500,-600,.84,1.43],
  ];

  // 掩码轮廓、体积、对象和矩阵均读取所属快照；恢复版继承内容来源。
  const contours={
    baseline:{shape:0,volume:1.86}, reviewed:{shape:1,volume:2.14},
    candidate:{shape:-.29,volume:1.78}, edited:{shape:.54,volume:2.01},
  };
  const maskFor=c=>contours[study(c).seg];
  const hasMask=()=>!!(maskFor(rev())||(!s.solo&&maskFor(rev(s.base))));
  const sameMask=()=>study(rev(s.base)).seg===study(rev()).seg;
  const series=c=>study(c).series;
  const thickness=c=>(Number(ds().spacing)+(series(c)===1 ? 0.5 : 0)).toFixed(1);
  const position=c=>series(c)===1?'-102.5':'-101.0';
  const qform=c=>series(c)===1?'0':'1';
  const sform=c=>String(series(c));
  const compared=(a,b,entries)=>entries.map(([name,read])=>[name,read(a),read(b)]);

  // 在单位方形平面上绘制灰阶、窗预设、掩码和定位线。所有控件只修改浏览状态。
  function plane(ctx,axis,side,t,cross=false) {
    const [, , ,contrast,brightness]=presets()[s.preset];
    const delta=(s.caseIndex-ds().pick)%5;
    ctx.save();
    ctx.beginPath();ctx.rect(0,0,1,1);ctx.clip();
    ctx.fillStyle='#030507';ctx.fillRect(0,0,1,1);
    ctx.filter=`contrast(${contrast}) brightness(${brightness+delta*.018})`;
    if(axis===0) {
      const f=t*3,a=Math.floor(f);
      frame(ctx,ds().scan,a,0,0,1);
      if(f!==a) {
        ctx.globalAlpha=f-a;
        frame(ctx,ds().scan,a+1,0,0,1);
        ctx.globalAlpha=1;
      }
    } else frame(ctx,axis===1?'coronal':'sagittal',s.ds,0,0,1);
    ctx.filter='none';
    const mask=maskFor(rev(side?s.rev:s.base));
    if(s.mask&&mask)contour(ctx,s.ds,axis,mask.shape,side||sameMask()?'#25e5c3':'#ffb04f',t);
    if(cross) {
      const [x,y]=masks[s.ds][axis];
      const slicePos=axis?1-t:y;
      ctx.strokeStyle='#54ceead0';ctx.lineWidth=.0015;
      ctx.beginPath();ctx.moveTo(0,slicePos);ctx.lineTo(1,slicePos);ctx.stroke();
      ctx.strokeStyle='#ffbf61bc';ctx.beginPath();ctx.moveTo(x,0);ctx.lineTo(x,1);ctx.stroke();
    }
    ctx.restore();
  }
  // 三个正交切面按观察角度投影，按深度绘制前后半平面，拖动时两侧共用旋转角。
  function volume(ctx,w,h,t,side) {
    const angle=s.angle*Math.PI/180, cos=Math.cos(angle), sin=Math.sin(angle);
    const tilt=.39, height=Math.sqrt(1-tilt*tilt), size=Math.min(w,h)*.64*s.zoom;
    function project(x,y,z) {
      return [w/2+size*(cos*x-sin*y),h/2+size*(tilt*(sin*x+cos*y)+height*z)];
    }
    const z=(.5-t)*.88;
    const surfaces=[
      {p:[-.5,-.5,z],dx:[1,0,0],dy:[0,1,0]},
      {p:[-.5,0,-.5],dx:[1,0,0],dy:[0,0,1]},
      {p:[0,-.5,-.5],dx:[0,1,0],dy:[0,0,1]},
    ];
    ctx.save();
    for(const y of [-.5,.5]) for(const x of [-.5,.5]) {
      ctx.strokeStyle='#314150';ctx.lineWidth=1;ctx.beginPath();
      ctx.moveTo(...project(x,y,-.5));ctx.lineTo(...project(x,y,.5));ctx.stroke();
    }
    const patches=[];
    surfaces.forEach(({p,dx,dy},axis)=>{
      const point=(u,v)=>p.map((n,i)=>n+dx[i]*u+dy[i]*v);
      const [x0,y0]=project(...p),[x1,y1]=project(...point(1,0)),[x2,y2]=project(...point(0,1));
      const texture=document.createElement('canvas');
      texture.width=texture.height=512;
      const tc=texture.getContext('2d');tc.scale(512,512);plane(tc,axis,side,t,true);
      const mid=axis?z+.5:.5;
      for(const u of [0,.5]) for(const [v,vh] of [[0,mid],[mid,1-mid]]) {
        const [x,y,depth]=point(u+.25,v+vh/2);
        patches.push({order:height*(x*sin+y*cos)-depth*tilt,paint(){
          ctx.save();
          ctx.setTransform(x1-x0,y1-y0,x2-x0,y2-y0,x0,y0);
          ctx.drawImage(texture,u*512,v*512,256,vh*512,u,v,.5,vh);
          ctx.lineWidth=.0022;ctx.strokeStyle=['#47b3cb','#e4bc68','#9576dc'][axis];ctx.strokeRect(u,v,.5,vh);
          ctx.restore();
        }});
      }
    });
    patches.sort((a,b)=>a.order-b.order).forEach(p=>p.paint());
    ctx.restore();
  }
  function drawStudy(canvas) {
    const mode=s.mode,source=ds().scan;
    ready(mode==='axial'?[source]:[source,'coronal','sagittal'],canvas,()=>{
      const rect=canvas.getBoundingClientRect();
      if(!rect.width)return;
      const ratio=Math.min(devicePixelRatio||1,2);
      const w=canvas.width=Math.round(rect.width*ratio),h=canvas.height=Math.round(rect.height*ratio);
      const ctx=canvas.getContext('2d');
      const side=Number(canvas.dataset.study);
      const t=(s.slice-1)/(ds().slices-1);
      ctx.fillStyle='#030507';ctx.fillRect(0,0,w,h);
      function view(x,y,width,height,axis) {
        const k=Math.min(width,height)*(axis?1:.99)*s.zoom;
        ctx.save();ctx.beginPath();ctx.rect(x,y,width,height);ctx.clip();
        ctx.translate(x+(width-k)/2,y+(height-k)/2);ctx.scale(k,k);
        plane(ctx,axis,side,t,s.cross||mode==='mpr');
        ctx.restore();
      }
      if(mode==='3d')volume(ctx,w,h,t,side);
      else if(mode==='mpr') {
        const split=Math.floor(w*.661);
        view(0,0,split,h,0);view(split+1,0,w-split-1,h/2,1);view(split+1,h/2,w-split-1,h/2,2);
        ctx.strokeStyle='#415364';ctx.lineWidth=ratio;ctx.beginPath();
        ctx.moveTo(split,0);ctx.lineTo(split,h);ctx.moveTo(split,h/2);ctx.lineTo(w,h/2);ctx.stroke();
      } else view(0,0,w,h,0);
    });
  }
  function refresh() {
    document.querySelectorAll('[data-study]').forEach(drawStudy);
    document.querySelectorAll('[data-slice]').forEach(x=>x.textContent=pad(s.slice,3));
    document.querySelectorAll('[data-angle]').forEach(x=>x.textContent=s.angle+'°');
    document.querySelectorAll('[data-path]').forEach(x=>x.textContent=path());
    if(el('[data-uid]'))el('[data-uid]').innerHTML=copy(uid(),9,5);
    const slider=el('#slice');
    if(slider) {
      slider.value=s.slice;
      slider.style.setProperty('--progress',((s.slice-1)/(ds().slices-1)*100)+'%');
    }
    if(el('#differences'))el('#differences').innerHTML=diff();
  }
  function slide(n) {s.slice=Math.max(1,Math.min(ds().slices,n));s.level=null;refresh();}
  function viewport(side) {
    const c=rev(side?s.rev:s.base);
    const [,ww,wl]=presets()[s.preset];
    return `<article class="viewport">
      <div class="film-head"><span class="film-version ${side?'right':'left'}">${c.tag}</span>
        <strong>${side?'固定快照':'基准版本'}</strong>${copy(c.id,6,4)}
        <span class="film-author">${c.author} · ${c.at.slice(5,10)}</span></div>
      <div class="screen">
        <canvas data-study="${side}" aria-label="${c.tag} · ${caseName()} · 合成${ds().kind} 切片"></canvas>
        <span class="film-tl">${caseName()}<br>${ds().series}<br>WW ${ww} / WL ${wl}</span>
        <span class="film-tr">${s.mode==='3d'?'旋转 <b data-angle>'+s.angle+'°</b>':s.mode==='mpr'?'COR':'AX'}<br>${Math.round(s.zoom*100)}%</span>
        <span class="film-r">R</span><span class="film-l">${s.mode==='mpr'?'SAG':'L'}</span>
        <span class="film-bl">IM <b data-slice>${pad(s.slice,3)}</b> / ${pad(ds().slices,3)}<br>${thickness(c)} mm</span>
        ${!maskFor(c)?'<span class="film-br">无分割对象</span>':s.mask?`<span class="film-br ${side||sameMask()?'right':'left'}">● ${s.ds===2?'Mask':'SEG'} 01</span>`:''}
      </div>
    </article>`;
  }
  function objects(c) {
    const data=study(c);
    const catalogue=new Map();
    const add=(id,file,version)=>catalogue.set(id,{
      path:caseName()+'/'+file,hash:sample([ds().name,caseName(),id,version].join('|')),
    });
    if(data.seg)add('seg',s.ds===2?'labels.nii.gz':'SEG-001.dcm',data.seg);
    catalogue.set('image',{path:path(),hash:imageHash(c,path())});
    if(data.report!=='import') {
      const folder=data.report==='final'?'curated':'metadata/draft';
      add('report',folder+'/'+(s.ds===2?'roi.json':'SR-002.dcm'),data.report);
    }
    if(data.draft)add('draft','draft.json','draft');
    if(data.qc)add('qc','curation/qc.json','checked');
    if(data.split)add('split','curation/split.json','work');
    return catalogue;
  }
  const objectTypes={
    ADDED:['green','新增对象'],DELETED:['red','移除对象'],MODIFIED:['amber','文件字节已改变'],
    MOVED:['slate','仅路径变化'],MOVED_AND_MODIFIED:['indigo','路径和内容均变化'],
  };
  function byteRows() {
    const before=objects(rev(s.base)), after=objects(rev());
    const rows=[];
    for(const id of new Set([...before.keys(),...after.keys()])) {
      const a=before.get(id),b=after.get(id);
      let type;
      if(!a)type='ADDED';
      else if(!b)type='DELETED';
      else if(a.path!==b.path)type=a.hash===b.hash?'MOVED':'MOVED_AND_MODIFIED';
      else if(a.hash!==b.hash)type='MODIFIED';
      else continue;
      const [tone,description]=objectTypes[type];
      rows.push({type,tone,description,file:(b||a).path.split('/').at(-1),a,b});
    }
    return rows;
  }
  function diff() {
    const a=rev(s.base),b=rev();
    if(a.root===b.root)return note('green','两个快照的清单和 Merkle Root 一致','当前病例没有字节或医学语义变化。');
    const rows=byteRows();
    const nifti=s.ds===2;
    const metadata=nifti?[
      ['qform_code',qform],['sform_code',sform],['sform [2,3]',c=>position(c)+' mm'],
    ]:[
      ['层厚 SliceThickness',c=>thickness(c)+' mm'],
      ['像素间距 PixelSpacing',c=>series(c)===1?'0.625 × 0.625':'0.500 × 0.500'],
      ['序列标签 SeriesDescription',c=>ds().seriesId+(series(c)===1?'':'_CORR')],
    ];
    const changes=compared(a,b,[...metadata,
      [nifti?'掩码体积':'病灶标注体积',c=>maskFor(c)?maskFor(c).volume.toFixed(2)+' cm³':'无分割对象'],
    ]).filter(([,x,y])=>x!==y);
    const same=rows.length?'仅清单或分组信息有变，影像参数和分割对象未变化。':'此病例在两版中的引用相同。';
    return `<div class="diff-grid">
      <section class="panel">${bar('字节级对象变更',pill(rows.length+' 个对象'))}
        ${rows.length?table(['类型','对象',''],rows.map(({type,tone,file},i)=>[
          pill(type,tone),`<code>${file}</code>`,ib('object','chevron-right','查看 '+file+' 字节变化',i,'quiet')])):
          '<p class="diff-empty">当前病例没有对象变更。</p>'}
      </section>
      <section class="panel">${bar('医学语义差异',btn('affine','qform / sform','box','link small'),
        nifti?'当前病例空间方向 · '+(s.caseIndex<3?'LAS':'RAS'):'')}
        ${changes.length?table(['属性',a.tag,b.tag],changes.map(([name,x,y])=>[name,x,`<span class="changed">${y}</span>`])):
          `<p class="diff-empty"><b>无医学语义差异</b>${same}</p>`}
      </section></div>`;
  }
  function render() {
    const modes=[['axial','轴位','photo'],['mpr',s.ds===2?'NIfTI MPR':'DICOM MPR','layout-sidebar-left-expand'],['3d','NiiVue 3D','box']];
    return `<div class="viewer-heading"><div class="row"><h1>${s.solo?'影像检视':'影像对比'}</h1>${caseSelect()}
      <span class="restriction">${ico('lock',14)}受限代理访问</span></div>
      <div class="row"><span class="research">研究级浏览 · 非临床诊断</span>${btn('deeplink','Avalonia 深度链接','link','small')}</div></div>
      <div class="instrument">
        <div class="tools">
          ${seg('mode',modes,s.mode,'影像模式')}
          ${select('preset','窗宽 / 窗位预设',presets().map(([name,ww,wl],i)=>[i,`${name}  ${ww} / ${wl}`]),s.preset)}
          ${btn('mask','SEG 掩码',s.mask&&hasMask()?'eye':'eye-off','', '',`aria-pressed="${s.mask&&hasMask()}" ${hasMask()?'':'disabled'}`)}
          <div class="view-actions">
          <div class="tool-box">${ib('zoom','zoom-out','缩小',-1,'quiet')}<code>${Math.round(s.zoom*100)}%</code>${ib('zoom','zoom-in','放大',1,'quiet')}</div>
          ${s.mode==='3d'?ib('rotate','rotate-clockwise','旋转 15°','','quiet'):ib('cross','crosshair','定位十字线','','quiet',`aria-pressed="${s.cross||s.mode==='mpr'}" ${s.mode==='mpr'?'disabled':''}`)}
          ${ib('reset-view','refresh','重置视图','','quiet')}
          <div class="tool-end">${btn('solo',s.solo?'双版对比':'仅看快照',s.solo?'arrows-diff':'scan','small')}</div>
          </div>
        </div>
        <div class="screens ${s.solo?'solo':''}">${s.solo?'':viewport(0)}${viewport(1)}</div>
        <div class="scrubber"><span class="sync">${ico(s.solo?'stack':'link',16)}${s.solo?'切片':'同步切片'}</span>
          ${ib('step','chevron-left','上一切片',-1,'quiet')}
          <input id="slice" type="range" min="1" max="${ds().slices}" aria-label="切片进度" value="${s.slice}" style="--progress:${100*(s.slice-1)/(ds().slices-1)}%">
          ${ib('step','chevron-right','下一切片',1,'quiet')}
          <code><b data-slice>${pad(s.slice,3)}</b> / ${pad(ds().slices,3)}</code>
          ${btn('center','定位标注','target','small','',hasMask()?'':'disabled')}
        </div>
      </div>
      <div class="film-info"><span class="mono" data-path>${path()}</span>
        <span>${s.ds===2?'NIfTI-1':'DICOM UID <span data-uid>'+copy(uid(),9,5)+'</span>'}</span>
        <span>${s.ds===2||s.mode==='3d'?'NiiVue':'OHIF'} · 模拟${s.mode==='3d'?'三维切面 · 拖动旋转':s.mode==='mpr'?'多平面重建':'序列 · 滚轮翻片'}</span></div>
      ${caseName()==='HCC_001'&&hasMask()?note('amber','空间配对待复核','CT 和 SEG 的帧数不一致。此处掩码仅演示叠加效果。'):''}
      ${s.solo?`<section class="panel single-info">${bar('影像元数据',btn('solo','与基准版本对比','arrows-diff','small'))}
        <div class="section-body">${ds().summary} · ${caseName()} · ${ds().series} · ${rev().branch} ${copy(rev().id)}</div></section>`:
        `<div class="comparison-head"><h2>版本差异</h2>
        ${select('base','基准版本',ds().history.filter(c=>c.key!==s.rev).map(c=>[c.key,'基准 '+c.tag+' · '+short(c.id,5,3)]),s.base)}
        ${ico('arrow-right',16)}<span>${rev().tag} · ${rev().author}</span></div>
        <div id="differences">${diff()}</div>`}`;
  }
  function uid() {
    return `1.2.826.0.1.3680043.10.974.${s.ds+1}.${s.caseIndex+1}.${s.slice}.${series(rev())}`;
  }
  function click(a,v) {
    switch(a) {
      case 'mode':s.mode=v;break;
      case 'mask':s.mask=!s.mask;break;
      case 'zoom':s.zoom=Math.min(2.5,Math.max(.5,s.zoom+Number(v)*.25));break;
      case 'step':slide(s.slice+Number(v));return;
      case 'cross':s.cross=!s.cross;break;
      case 'rotate':s.angle=(s.angle+15)%360;break;
      case 'solo':s.solo=!s.solo;break;
      case 'center':s.mask=true;s.slice=middle();s.level=null;break;
      case 'reset-view':Object.assign(s,{zoom:1,preset:0,mask:true,cross:false,angle:32,slice:middle(),level:null});break;
      case 'object': {
        const {type,tone,description,a:before,b:after}=byteRows()[+v];
        dialog('字节级对象变更',`<div class="row">${pill(type,tone)}${description}</div>`+
          kv([['基准 SHA-256',before?copy(before.hash,10,6):'无此对象'],
            ['快照 SHA-256',after?copy(after.hash,10,6):'已移除'],
            before&&['原路径',`<code>${before.path}</code>`],
            after&&['新路径',`<code>${after.path}</code>`]])+
          note('teal','字节与语义分开审阅','文件内容变化不直接等同于标注结论变化。'));return;
      }
      case 'affine': {
        const sign=s.ds===2&&s.caseIndex<3?'-':'';
        dialog('NIfTI · qform / sform',`<p>${s.ds===2?caseName()+' · 当前影像和掩码配对':'同病例派生体数据 · 模拟 NIfTI 空间变换'} · ${sign?'LAS':'RAS'}</p>
          ${table(['矩阵项',rev(s.base).tag,rev().tag],compared(rev(s.base),rev(),[
            ['qform_code',qform],['sform_code',sform],['[0, 0]',()=>sign+'0.9766'],
            ['[2, 3]',c=>position(c)+' mm'],
          ]))}
          <pre>${sign}0.9766     0       0      128.0\n     0   0.9766    0     -128.0\n     0     0     ${thickness(rev())}00   ${position(rev())}\n     0     0       0        1.0</pre>
          ${note('teal',qform(rev())==='1'?'目标版本 · qform 与 sform 一致':'目标版本 · qform 未定义，参照 sform','按病例核对方向与参考坐标。')}`);return;
      }
      case 'deeplink': {
        const url=location.href.split('#')[0]+`#inspect/${s.ds}/${rev(s.base).id}/${rev().id}/${s.caseIndex}/${s.slice}`;
        const transient=[s.rev,s.base].some(key=>key.startsWith('r'));
        dialog('Avalonia 桌面端深度链接',`<p>支持由 Avalonia 桌面端深度链接定位。此处用本地链接模拟授权后的跳转，不启动桌面程序。</p>
          ${kv([['数据集',ds().name],['基准版本',copy(rev(s.base).id)],['固定快照',copy(rev().id)],['病例',caseName()],['切片',s.slice]])}
          <label class="field">完整定位链接<textarea class="deep-link mono" readonly rows="4">${UI.esc(url)}</textarea></label>
          ${transient?note('amber','临时版本仅在本页有效','请切换到预置 Commit 后复制演示链接。'):note('teal','仅限当前预览位置','链接不含凭证，生产环境仍需检查数据集授权。')}`,
          transient?btn('close','知道了'):btn('copy','复制定位链接','link','primary',url));return;
      }
      default:return;
    }
    draw();
  }
  const observer=new ResizeObserver(entries=>entries.forEach(e=>{if(e.target.isConnected)drawStudy(e.target);}));
  function after() {
    observer.disconnect();
    document.querySelectorAll('[data-study]').forEach(canvas=>{
      observer.observe(canvas);
      canvas.addEventListener('wheel',e=>{
        e.preventDefault();slide(s.slice+Math.sign(e.deltaY));
      },{passive:false});
      if(s.mode==='3d') {
        canvas.classList.add('rotatable');
        let start;
        canvas.onpointerdown=e=>{start=[e.clientX,s.angle];canvas.setPointerCapture(e.pointerId);};
        canvas.onpointermove=e=>{
          if(canvas.hasPointerCapture(e.pointerId)) {
            s.angle=(Math.round(start[1]+e.clientX-start[0])+3600)%360;
            document.querySelectorAll('[data-study]').forEach(drawStudy);
            document.querySelectorAll('[data-angle]').forEach(x=>x.textContent=s.angle+'°');
          }
        };
      }
    });
    el('#slice').oninput=e=>slide(+e.target.value);
  }
  return {render,click,thumbnail,after,
    change(name,v) {if(name==='preset')s.preset=+v;else if(name==='base')s.base=v;else return;draw();},
    keydown(e) {if(['ArrowRight','ArrowLeft'].includes(e.key)) {e.preventDefault();slide(s.slice+(e.key==='ArrowRight'?1:-1));}},
  };
})();
