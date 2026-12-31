"use client";
import { useEffect, useState } from "react";
import { Button, Icon, Modal } from "./components";

const settingsKey = "medprovenance.web-portal.display.v1";
const themes = [["light","浅色","sun"],["dark","深色","moon"],["system","跟随系统","device-desktop"]] as const;
const sizes = [["12","小号"],["14","标准"],["16","大号"]] as const;
const defaults = { theme:"light", size:"14" };
function read() {
  try {
    const values=JSON.parse(localStorage.getItem(settingsKey)||"{}");
    // 旧版的大号为 18 px，沿用最大档。其他已支持的数值保持原样。
    const size=values?.size==="18"?"16":values?.size;
    return { theme: themes.some(t=>t[0]===values?.theme)?String(values.theme):defaults.theme,
      size:sizes.some(s=>s[0]===size)?String(size):defaults.size };
  } catch {return defaults;}
}

export function useDisplay() {
  const [values,set]=useState(read);
  const [persistent,save]=useState(true);
  useEffect(()=>{
    const system=matchMedia("(prefers-color-scheme: dark)");
    const apply=()=>{
      const root=document.documentElement;
      root.dataset.theme=values.theme==="system"?(system.matches?"dark":"light"):values.theme;
      root.dataset.fontSize=values.size;
    };
    const changed=(event:StorageEvent)=>{
      if(event.key===settingsKey||event.key===null)set(read());
    };
    apply();
    system.addEventListener("change",apply);
    window.addEventListener("storage",changed);
    return ()=>{system.removeEventListener("change",apply);window.removeEventListener("storage",changed);};
  },[values]);
  function change(value=defaults){
    set(value);
    try {
      if (value===defaults) localStorage.removeItem(settingsKey);
      else localStorage.setItem(settingsKey,JSON.stringify(value));
      save(true);
    } catch {save(false);}
  }
  return {values,persistent,change};
}

export function Preferences({display,close}:{display:ReturnType<typeof useDisplay>;close:()=>void}) {
  const {values,persistent,change}=display;
  return <Modal title="显示偏好" close={close} styleName="display-dialog" actions={<>
    <Button className="quiet" icon="restore" onClick={()=>change()}>恢复默认</Button>
    <Button className="primary" onClick={close}>完成</Button>
  </>}>
    <div id="display-preferences">
      <fieldset><legend><Icon name="sun"/>界面主题</legend>
        <div className="preference-options">{themes.map(([id,title,icon])=>
          <label key={id} className="preference-option">
            <input type="radio" name="theme" value={id} checked={values.theme===id} onChange={()=>change({...values,theme:id})}/>
            <span className="option-body"><Icon name={icon} size={22}/><b>{title}</b>
              <span className="option-check"><Icon name="circle-check-filled" size={16}/></span></span>
          </label>)}</div>
        <p>影像暗盒始终保持深色，不影响窗宽、窗位和掩码颜色。</p>
      </fieldset>
      <fieldset><legend><Icon name="text-size"/>正文字号</legend>
        <div className="preference-options">{sizes.map(([id,title])=>
          <label key={id} className="preference-option">
            <input type="radio" name="size" value={id} checked={values.size===id} onChange={()=>change({...values,size:id})}/>
            <span className="option-body"><b>{title}</b><small>{id} px</small>
              <span className="option-check"><Icon name="circle-check-filled" size={16}/></span></span>
          </label>)}</div>
      </fieldset>
      <p className="save-status">{persistent?"自动保存于此浏览器，同源标签页同步。":"无法访问浏览器存储，本次设置仅在当前页面有效。"}</p>
    </div>
  </Modal>;
}
