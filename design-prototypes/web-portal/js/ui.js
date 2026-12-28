'use strict';

const UI = (() => {
  const {s,state} = Model;
  const el = q => document.querySelector(q);
  const esc = value => String(value).replace(/[&<>"']/g, c =>
    ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]));
  function ico(name, size=18) {
    if (!name) return '';
    const style = name.endsWith('-filled') ? 'fill="currentColor"' :
      'fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.75"';
    return `<svg aria-hidden="true" class="icon" width="${size}" height="${size}" viewBox="0 0 24 24" ${style}>${Glyphs[name].map(d=>`<path d="${d}"/>`).join('')}</svg>`;
  }
  const act = (action,val='') => `data-act="${action}" data-val="${esc(val)}"`;
  const btn = (action,label,icon='',css='',val='',extra='') =>
    `<button type="button" ${act(action,val)} class="btn ${css}" ${extra}>${ico(icon)}${label}</button>`;
  const ib = (action,icon,title,val='',css='',extra='') =>
    btn(action,'',icon,`icon-btn ${css}`,val,`title="${esc(title)}" aria-label="${esc(title)}" ${extra}`);
  const short = (value,left=7,right=4) => value.length <= left+right+1 ? value :
    value.slice(0,left) + '…' + value.slice(-right);
  function copy(value, left=7, right=4, label='') {
    return `<button type="button" class="copy" ${act('copy',value)} title="复制完整值 · ${esc(value)}" aria-label="复制 ${esc(value)}"><code>${esc(label||short(value,left,right))}</code>${ico('copy',14)}</button>`;
  }
  const pill = (label,color='slate',icon='') =>
    `<span class="pill ${color}">${ico(icon,14)}${label}</span>`;
  const status = c => {
    const key=state(c);
    return pill(key,...({RELEASED:['indigo','link'],RESTORED:['amber','restore'],COMMITTED:['slate','lock']})[key]);
  };
  const kv = (items,css='') => `<dl class="pairs ${css}">${items.filter(Boolean).map(([key,val]) =>
    `<div><dt>${key}</dt><dd>${val}</dd></div>`).join('')}</dl>`;
  const head = (title,actions='',desc='') =>
    `<div class="page-head"><div><h1>${title}</h1>${desc?`<p>${desc}</p>`:''}</div><div class="actions">${actions}</div></div>`;
  const bar = (title,actions='',desc='') => `<div class="section-head"><div><h2>${title}</h2>${desc?`<p>${desc}</p>`:''}</div><div class="actions">${actions}</div></div>`;
  const note = (tone,title,body='',actions='') => `<div class="notice ${tone}">${ico(({red:'alert-circle',amber:'alert-triangle',green:'circle-check',indigo:'link'})[tone]||'info-circle',19)}<div><strong>${title}</strong>${body?`<p>${body}</p>`:''}</div>${actions?`<div class="actions">${actions}</div>`:''}</div>`;
  const boundary = `<p class="boundary">${ico('shield-check',16)}证明数据一致性，不担保标注临床真值</p>`;
  const select = (name,label,items,current,css='') =>
    `<label class="select ${css}"><select aria-label="${label}" title="${label}" data-input="${name}">${items.map(([v,t]) =>
    `<option value="${esc(v)}" ${String(current)===String(v)?'selected':''}>${esc(t)}</option>`).join('')}</select>${ico('chevron-down',15)}</label>`;
  const caseSelect = (key='case',label='选择病例') =>
    select(key,label,Model.ds().cases.map((name,i)=>[i,name]),s.caseIndex,'mono');
  const seg = (action,items,active,label,css='') =>
    `<div class="segments ${css}" role="group" aria-label="${label}">${items.map(([v,t,i]) =>
      btn(action,t,i,'',v,`aria-pressed="${active===v}"`)).join('')}</div>`;
  const tabs = (action,items,active) =>
    `<div class="tabs">${items.map(([v,t,i])=>btn(action,t,i,'',v,`aria-pressed="${active===v}"`)).join('')}</div>`;
  const table = (headers, rows, css='') =>
    `<div class="table-scroll"><table class="${css}"><thead><tr>${headers.map(t=>`<th>${t}</th>`).join('')}</tr></thead>
    <tbody>${rows.map(cells=>`<tr>${cells.map(t=>`<td>${t}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`;
  const empty = (title,desc='',action='') => `<div class="empty">${ico('file-search',30)}<h3>${title}</h3><p>${desc}</p>${action}</div>`;

  let toastTimer;
  function toast(msg) {
    const target=el('#toast');
    target.textContent=msg;
    target.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer=setTimeout(()=>target.classList.remove('show'),2400);
  }
  const modal = document.getElementById('dialog');
  function dialog(title,main,footer='',type='') {
    modal.className=type;
    modal.innerHTML=`<div class="dialog-head"><h2 id="dialog-title">${title}</h2>${ib('close','x','关闭','','quiet')}</div>
      <div class="dialog-body">${main}</div>${footer?`<div class="dialog-actions">${footer}</div>`:''}`;
    if(!modal.open) modal.showModal();
    modal.querySelector('.dialog-body').scrollTop=0;
  }
  function close() { modal.close(); modal.replaceChildren(); }
  modal.addEventListener('click',e=>{
    if (e.target!==modal) return;
    const rect=modal.getBoundingClientRect();
    if (e.clientX<rect.left||e.clientX>rect.right||e.clientY<rect.top||e.clientY>rect.bottom) close();
  });
  modal.addEventListener('cancel', e=>{e.preventDefault();close();});

  async function clipboard(text) {
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      const input=document.createElement('textarea');
      input.value=text;
      (modal.open?modal:document.body).append(input);
      input.select();
      const ok = document.execCommand('copy');
      input.remove();
      if(!ok) {
        dialog('复制完整值',`<textarea class="manual-copy" readonly>${esc(text)}</textarea>`);
        el('.manual-copy').select();
        return;
      }
    }
    if(modal.open) {
      const hint=modal.querySelector('.dialog-head');
      hint.classList.add('copied');
      setTimeout(()=>hint.classList.remove('copied'),1600);
    } else toast('已复制完整值');
  }
  function download(name,data) {
    const blob = new Blob([JSON.stringify(data,null,2)],{type:'application/json;charset=utf-8'});
    const a=document.createElement('a');
    a.href=URL.createObjectURL(blob);
    a.download=name;
    a.click();
    setTimeout(()=>URL.revokeObjectURL(a.href),1000);
    toast('已导出模拟证据包 · '+name);
  }
  // 锁止态不挂业务动作。角色切换只通过原型评审控件进行。
  const lockedButton=(label,reason,css='')=>
    `<button type="button" class="btn locked-action ${css}" disabled title="${esc(reason)}" aria-label="${esc(label+' · '+reason)}">${ico('lock',16)}${label}</button>`;
  const draw = () => App.paint();
  const go = (view,solo=false) => App.go(view,solo);
  return {el,esc,ico,act,btn,ib,short,copy,pill,status,kv,head,bar,note,boundary,select,caseSelect,
    seg,tabs,table,empty,toast,dialog,close,clipboard,download,lockedButton,draw,go};
})();
