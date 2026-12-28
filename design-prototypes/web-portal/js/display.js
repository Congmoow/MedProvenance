'use strict';

// 首屏渲染前只读取本机的显示选项。角色、病例与演示进度不写入浏览器存储。
const DisplayPreferences = (() => {
  const storageKey='medprovenance.web-portal.display.v1';
  const root=document.documentElement;
  const systemDark=window.matchMedia('(prefers-color-scheme: dark)');
  const themes=[
    ['light','浅色','sun'],['dark','深色','moon'],['system','跟随系统','device-desktop'],
  ];
  const sizes=[['14','标准'],['16','舒适'],['18','大号']];
  const defaults={theme:'light',size:'14'};
  let persistent=true;

  function read() {
    let raw;
    try { raw=localStorage.getItem(storageKey); }
    catch { persistent=false;return {...defaults}; }
    try {
      const saved=JSON.parse(raw);
      return {
        theme:themes.some(([key])=>key===saved?.theme)?saved.theme:defaults.theme,
        size:sizes.some(([key])=>key===saved?.size)?saved.size:defaults.size,
      };
    } catch { return {...defaults}; }
  }

  let current=read();
  const summary=()=>themes.find(([key])=>key===current.theme)[1]+' · '+current.size+' px';

  function apply() {
    const automatic=current.theme==='system';
    const resolved=automatic?(systemDark.matches?'dark':'light'):current.theme;
    root.dataset.theme=resolved;
    root.dataset.fontSize=current.size;
    const label=document.querySelector('[data-display-summary]');
    if(label)label.textContent=summary();
    const controls=document.getElementById('display-preferences');
    if(!controls)return;
    for(const radio of controls.querySelectorAll('input[type=radio]')) {
      radio.checked=radio.value===current[radio.name];
    }
    controls.querySelector('[data-resolved]').textContent=automatic?'当前为'+(resolved==='dark'?'深色':'浅色'):'';
    controls.querySelector('[data-save-status]').textContent=persistent?'更改即时生效，自动保存在此浏览器。':'本地存储不可用，设置仅在此页面生效。';
  }

  function save(reset=false) {
    try {
      if(reset)localStorage.removeItem(storageKey);
      else localStorage.setItem(storageKey,JSON.stringify(current));
      persistent=true;
    } catch { persistent=false; }
    apply();
  }

  function open() {
    const {ico,btn,dialog,el}=UI;
    function options(name,items) {
      return items.map(([value,label,icon])=>`<label class="preference-option">
        <input type="radio" name="${name}" value="${value}" aria-label="${label}${icon?'':' '+value+' px'}">
        <span class="option-body">
          ${icon?ico(icon,24):''}
          <b>${label}</b>
          ${icon?'':`<small>${value} px</small>`}
          <span class="option-check">${ico('circle-check-filled',16)}</span>
        </span>
      </label>`).join('');
    }
    dialog(ico('device-desktop-cog',22)+' 显示偏好',`<div id="display-preferences">
      <fieldset>
        <legend>页面主题 <small data-resolved></small></legend>
        <div class="preference-options">${options('theme',themes)}</div>
        <p>影像暗盒始终保持深色，窗宽、窗位和掩码颜色不变。</p>
      </fieldset>
      <fieldset>
        <legend>正文字号</legend>
        <div class="preference-options">${options('size',sizes)}</div>
      </fieldset>
      <div class="type-example">
        <div>${ico('text-size',17)}文字预览</div>
        <p>版本快照已冻结，支持完整性核验。</p>
        <code>Aa Bb Cc · 0123456789</code>
      </div>
      <p class="save-status" role="status" data-save-status></p>
    </div>`,btn('display-reset','恢复默认','refresh','quiet')+btn('close','完成','','primary'),'display-dialog');
    const controls=el('#display-preferences');
    controls.onchange=event=>{
      const {name,value}=event.target;
      if(name!=='theme'&&name!=='size')return;
      current[name]=value;
      save();
    };
    apply();
    controls.querySelector('input:checked').focus({preventScroll:true});
  }

  function reset() {
    current={...defaults};
    save(true);
    if(persistent)document.querySelector('[data-save-status]').textContent='已恢复默认设置，使用浅色和标准字号。';
  }

  systemDark.addEventListener('change',()=>{if(current.theme==='system')apply();});
  window.addEventListener('storage',event=>{
    if(event.key===storageKey||event.key===null){current=read();apply();}
  });
  apply();
  return {open,reset,summary};
})();
