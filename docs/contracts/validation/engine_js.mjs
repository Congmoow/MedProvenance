import { createHash } from 'node:crypto';
import { createInterface } from 'node:readline';
const sha = b => createHash('sha256').update(b).digest();
// Parse rather than JSON.parse alone: duplicate keys and fractional lexical numbers
// must remain observable before JavaScript loses that information.
function strictParse(s) {
  let i = 0;
  const ws = () => { while (/[\x20\t\r\n]/.test(s[i] ?? '!')) i++; };
  function string() {
    const start = i++;
    while (i < s.length) {
      if (s[i] === '\\') { i += 2; continue; }
      if (s[i++] === '"') return JSON.parse(s.slice(start, i));
    }
    throw Error('string');
  }
  function value() {
    ws();
    if (s[i] === '"') return string();
    if (s[i] === '{') {
      i++; ws(); const out = Object.create(null), seen = new Set();
      if (s[i] === '}') { i++; return out; }
      while (true) {
        ws(); if (s[i] !== '"') throw Error('key'); const k = string();
        if (seen.has(k)) throw Error('duplicate'); seen.add(k); ws();
        if (s[i++] !== ':') throw Error('colon'); out[k] = value(); ws();
        const c = s[i++]; if (c === '}') return out; if (c !== ',') throw Error('object');
      }
    }
    if (s[i] === '[') {
      i++; ws(); const out = []; if (s[i] === ']') { i++; return out; }
      while (true) { out.push(value()); ws(); const c = s[i++]; if (c === ']') return out; if (c !== ',') throw Error('array'); }
    }
    const m = /^(?:true|false|null|-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?)/.exec(s.slice(i));
    if (!m) throw Error('token'); i += m[0].length;
    if (/[.eE]/.test(m[0]) && !['true','false'].includes(m[0])) throw Error('float');
    return JSON.parse(m[0]);
  }
  const out = value(); ws(); if (i !== s.length) throw Error('trailing'); return out;
}
function quote(s) {
  for (let i = 0; i < s.length; i++) {
    const c = s.charCodeAt(i);
    if (c >= 0xd800 && c <= 0xdbff) {
      const d = s.charCodeAt(++i); if (!(d >= 0xdc00 && d <= 0xdfff)) throw Error('surrogate');
    } else if (c >= 0xdc00 && c <= 0xdfff) throw Error('surrogate');
  }
  return JSON.stringify(s);
}
function canonical(v) {
  if (v === null) return 'null';
  if (typeof v === 'boolean') return String(v);
  if (typeof v === 'number') { if (!Number.isSafeInteger(v)) throw Error('number'); return String(v); }
  if (typeof v === 'string') return quote(v);
  if (Array.isArray(v)) return '[' + v.map(canonical).join(',') + ']';
  return '{' + Object.keys(v).sort().map(k => quote(k) + ':' + canonical(v[k])).join(',') + '}';
}
function execute(r) {
  const v = strictParse(r.json);
  if (r.op === 'canonical') { const b = Buffer.from(canonical(v)); return {hex:b.toString('hex'), sha256:sha(b).toString('hex')}; }
  if (r.op !== 'merkle') throw Error('op');
  const ids = v.map(e => e.object_id); if (new Set(ids).size !== ids.length) throw Error('duplicate');
  let level = [...v].sort((a,b) => a.object_id < b.object_id ? -1 : a.object_id > b.object_id ? 1 : 0)
    .map(e => sha(Buffer.concat([Buffer.from([0]), Buffer.from(canonical(e))])));
  if (!level.length) return {root:sha(Buffer.from('\x02MVM-MERKLE-V1-EMPTY')).toString('hex')};
  while (level.length > 1) {
    if (level.length % 2) level.push(level.at(-1));
    const next = []; for (let i=0;i<level.length;i+=2) next.push(sha(Buffer.concat([Buffer.from([1]),level[i],level[i+1]]))); level=next;
  }
  return {root:level[0].toString('hex')};
}
for await (const line of createInterface({input:process.stdin})) {
  try { console.log(JSON.stringify(execute(JSON.parse(line)))); }
  catch { console.log(JSON.stringify({error:'REJECTED'})); }
}
