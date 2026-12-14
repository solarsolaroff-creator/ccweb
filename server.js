#!/usr/bin/env node
/**
 * ccweb — backend на Node.js (без зависимостей).
 * Запуск: node server.js
 */
const http = require('http');
const fs = require('fs');
const path = require('path');
const os = require('os');
const { spawnSync } = require('child_process');
const { randomUUID, randomBytes } = require('crypto');
const { URL } = require('url');

const ROOT = __dirname;
const WEB = path.join(ROOT, 'web');
const HOME = process.env.CCWEB_HOME || (fs.existsSync('/data/user/0/cat.narezany.margycode/files/home') ? '/data/user/0/cat.narezany.margycode/files/home' : os.homedir());
const STORE = process.env.CCWEB_STORE || path.join(HOME, '.ccweb');
const SESSIONS = path.join(STORE, 'sessions');
const CONFIG_FILE = path.join(STORE, 'config.json');
const KEYS_FILE = path.join(STORE, 'api_keys.json');
const PROVIDERS_FILE = path.join(STORE, 'providers.json');
fs.mkdirSync(SESSIONS, { recursive: true });

function loadJSON(file, fallback) {
  try { return JSON.parse(fs.readFileSync(file, 'utf8')); } catch { return fallback; }
}
function saveJSON(file, data) {
  fs.writeFileSync(file, JSON.stringify(data, null, 2));
  try { fs.chmodSync(file, 0o600); } catch {}
}

let saved = loadJSON(CONFIG_FILE, {});
let API_BASE = (process.env.CCWEB_API_BASE || saved.base || 'https://openrouter.ai/api/v1').replace(/\/$/, '');
let API_KEY = process.env.CCWEB_API_KEY || saved.key || '';
let MODEL = process.env.CCWEB_MODEL || saved.model || 'openai-fast';
let ACTIVE_ID = process.env.CCWEB_PROVIDER || saved.provider || 'ccweb';
const PORT = parseInt(process.env.PORT || process.env.CCWEB_PORT || '8777', 10);
const HOST = process.env.CCWEB_HOST || (process.env.PORT ? '0.0.0.0' : '127.0.0.1');
const TOKEN = process.env.CCWEB_TOKEN || '';
const WORKDIR = path.resolve(process.env.CCWEB_WORKDIR || process.cwd());
const SANDBOX = process.env.CCWEB_SANDBOX === '1';
const MAX_STEPS = parseInt(process.env.CCWEB_MAX_STEPS || '30', 10);
const MAX_TOOL_OUTPUT = 30000;
const SYSTEM_PROMPT = `Ты — ccweb, агент-программист в папке проекта пользователя.
Действуй сам: читай файлы, правь точечно (edit), запускай команды, проверяй результат.
Не выдумывай содержимое файлов. Ошибки читай целиком и чини причину.
Отвечай кратко, на языке пользователя. В конце скажи что сделано и как проверить.`;

const TOOLS = [
  {type:'function',function:{name:'bash',description:'Выполнить shell-команду в папке проекта.',parameters:{type:'object',properties:{command:{type:'string'}},required:['command']}}},
  {type:'function',function:{name:'read',description:'Прочитать файл (с номерами строк).',parameters:{type:'object',properties:{path:{type:'string'},offset:{type:'integer'},limit:{type:'integer'}},required:['path']}}},
  {type:'function',function:{name:'write',description:'Создать/перезаписать файл целиком.',parameters:{type:'object',properties:{path:{type:'string'},content:{type:'string'}},required:['path','content']}}},
  {type:'function',function:{name:'edit',description:'Точная замена old->new в файле (old должен встретиться 1 раз).',parameters:{type:'object',properties:{path:{type:'string'},old:{type:'string'},new:{type:'string'}},required:['path','old','new']}}},
  {type:'function',function:{name:'grep',description:'Поиск по regex в файлах.',parameters:{type:'object',properties:{pattern:{type:'string'},path:{type:'string'}},required:['pattern']}}},
  {type:'function',function:{name:'glob',description:'Найти файлы по glob-паттерну.',parameters:{type:'object',properties:{pattern:{type:'string'}},required:['pattern']}}},
];

const KEYLESS = [
  {id:'ccweb-engine', name:'ccweb engine', endpoint:'https://text.pollinations.ai/openai', key:'', models:['openai-fast'], keyless:true},
];

function nowMs(){ return Date.now(); }
function loadApiKeys(){ return loadJSON(KEYS_FILE, []); }
function saveApiKeys(keys){ saveJSON(KEYS_FILE, keys); }
function keyNotExpired(item, now=nowMs()){ return item.expires_at == null || Number(item.expires_at) > now; }
function matchApiKey(token){ if(!token) return null; const now=nowMs(); return loadApiKeys().find(k=>k.key===token && keyNotExpired(k,now)) || null; }
function issueApiKey(name, days){
  const now=nowMs();
  let expires_at=null, daysVal=null;
  if(days==null || days==='' || days==='never') { expires_at=null; daysVal=null; }
  else { daysVal=parseInt(days,10); expires_at=now + daysVal*24*60*60*1000; }
  const item={id:randomBytes(6).toString('hex'), name:(name||'ключ').slice(0,60), key:'ccw_'+randomBytes(20).toString('hex'), created_at:now, expires_at, days:daysVal};
  const keys=loadApiKeys(); keys.push(item); saveApiKeys(keys); return item;
}
function publicKey(item, now=nowMs()){
  const exp=item.expires_at;
  let status='active', left=null;
  if(exp==null){ status='active'; left=null; }
  else if(Number(exp)>now){ status='active'; left=Math.max(0,Math.floor((Number(exp)-now)/1000)); }
  else { status='expired'; left=0; }
  const k=item.key||'';
  return {id:item.id,name:item.name,preview:k.length>12?(k.slice(0,8)+'…'+k.slice(-4)):'***',created_at:item.created_at,expires_at:exp,days:item.days,status,expires_in_seconds:left};
}

function loadSavedProviders(){ return loadJSON(PROVIDERS_FILE, []); }
function saveSavedProviders(items){ saveJSON(PROVIDERS_FILE, items); }
function upsertSavedProvider(name, base, key, model){
  base=(base||'').replace(/\/$/,''); key=(key||'').trim(); model=(model||'').trim();
  if(!base || !key) return null;
  const items=loadSavedProviders();
  let found=items.find(it => (it.base||'').replace(/\/$/,'')===base && (it.key===key || it.model===model));
  if(found){ found.name=name||found.name||'свой ключ'; found.base=base; found.key=key; found.model=model||found.model||'default'; found.updated_at=nowMs(); saveSavedProviders(items); return found; }
  const item={id:'user-'+randomBytes(5).toString('hex'), name:name||'свой ключ', base, key, model:model||'default', created_at:nowMs(), updated_at:nowMs()};
  items.push(item); saveSavedProviders(items); return item;
}
function savedProviderSources(){
  return loadSavedProviders().filter(it=>it.base && it.key).map(it=>({id:it.id,name:it.name||'свой ключ',base:(it.base||'').replace(/\/$/,''),endpoint:(it.base||'').replace(/\/$/,'')+'/chat/completions',key:it.key,models:[it.model||'default'],model:it.model||'default',keyless:false}));
}
function customSource(){
  if(API_KEY && API_BASE) return {id:'custom',name:'своя модель',base:API_BASE,endpoint:API_BASE+'/chat/completions',key:API_KEY,models:[MODEL],model:MODEL,keyless:false};
  return null;
}
function allSources(){
  const items=[...savedProviderSources()];
  const cs=customSource();
  if(cs && !items.find(x=>x.key===cs.key && x.base===cs.base)) items.push(cs);
  for(const k of KEYLESS) items.push(k);
  return items;
}
function findSource(id){
  if(id==='ccweb') return {id:'ccweb',name:'ccweb (авто)',base:'',endpoint:'',key:'',models:['auto'],keyless:true,builtin:true};
  if(id==='custom') return customSource();
  return allSources().find(s=>s.id===id) || null;
}
function providerChain(){
  const chain=[]; const seen=new Set();
  const add=(item)=>{ if(!item||item.builtin) return; const sig=(item.endpoint||item.base||'')+'|'+(item.key||''); if(item.key && chain.find(x=>((x.endpoint||x.base||'')+'|'+(x.key||''))===sig)) return; if(seen.has(item.id)) return; seen.add(item.id); chain.push(item); };
  const selected=findSource(ACTIVE_ID); if(selected) add(selected);
  for(const it of savedProviderSources()) add(it);
  add(customSource());
  for(const it of KEYLESS) add(it);
  return chain;
}
function safePath(raw){
  const p = path.isAbsolute(raw) ? path.resolve(raw) : path.resolve(WORKDIR, raw);
  if(SANDBOX){ const rel=path.relative(WORKDIR,p); if(rel.startsWith('..') || path.isAbsolute(rel)) throw new Error('путь вне папки проекта: '+raw); }
  return p;
}
function truncate(s,limit=MAX_TOOL_OUTPUT){ s=String(s??''); return s.length<=limit?s:s.slice(0,limit)+`\n... обрезано, всего ${s.length} символов`; }

function toolBash(args){
  const cmd=args.command||'';
  const r=spawnSync('sh',['-c',cmd],{cwd:WORKDIR,encoding:'utf8',timeout:120000,maxBuffer:2*1024*1024});
  let out=(r.stdout||'') + (r.stderr ? (out=>out?'\n':'')((r.stdout||''))+r.stderr : '');
  if(r.error) out += `\nошибка: ${r.error.message}`;
  if(r.status) out += `\nкод выхода: ${r.status}`;
  return truncate(out.trim() || '(пусто)');
}
function toolRead(args){
  const p=safePath(args.path||'.');
  if(!fs.existsSync(p)) return `ошибка: не найдено: ${args.path}`;
  const st=fs.statSync(p);
  if(st.isDirectory()) return fs.readdirSync(p).slice(0,500).join('\n') || '(пусто)';
  const lines=fs.readFileSync(p,'utf8').split(/\r?\n/);
  const off=Math.max(0,(parseInt(args.offset||1,10)-1));
  const lim=Math.min(2000, parseInt(args.limit||2000,10));
  return lines.slice(off, off+lim).map((l,i)=>`${String(off+i+1).padStart(5)}  ${l}`).join('\n') || '(пусто)';
}
function toolWrite(args){
  const p=safePath(args.path||''); fs.mkdirSync(path.dirname(p),{recursive:true});
  const content=args.content??''; fs.writeFileSync(p,content,'utf8'); return `записано ${Buffer.byteLength(content,'utf8')} байт в ${args.path}`;
}
function toolEdit(args){
  const p=safePath(args.path||''); const src=fs.readFileSync(p,'utf8');
  const oldS=args.old??'', neu=args.new??'';
  if(oldS===neu) return 'ошибка: old и new одинаковые';
  let n=0, pos=0; while(true){ const i=src.indexOf(oldS,pos); if(i===-1) break; n++; pos=i+oldS.length; }
  if(n===0) return 'ошибка: фрагмент не найден (проверь точное совпадение)';
  if(n>1) return `ошибка: фрагмент встречается ${n} раз, сделай old уникальнее`;
  fs.writeFileSync(p, src.replace(oldS, neu), 'utf8'); return `готово: ${args.path}`;
}
function toolGrep(args){
  const root=args.path?safePath(args.path):WORKDIR; let rx;
  try{ rx=new RegExp(args.pattern||'', 'm'); }catch(e){ return 'ошибка regex: '+e.message; }
  const hits=[];
  function walk(d){ let entries=[]; try{entries=fs.readdirSync(d,{withFileTypes:true});}catch{return;} for(const e of entries){ if(e.name==='.git'||e.name==='node_modules'||e.name==='__pycache__') continue; const full=path.join(d,e.name); if(e.isDirectory()) walk(full); else if(e.isFile()){ try{ if(fs.statSync(full).size>2_000_000) continue; const lines=fs.readFileSync(full,'utf8').split(/\r?\n/); lines.forEach((line,i)=>{ if(rx.test(line)){ hits.push(`${path.relative(WORKDIR,full)}:${i+1}: ${line.slice(0,200)}`); } }); }catch{} } if(hits.length>=200) return; } }
  if(fs.existsSync(root) && fs.statSync(root).isFile()){
    const lines=fs.readFileSync(root,'utf8').split(/\r?\n/);
    lines.forEach((line,i)=>{ if(rx.test(line)) hits.push(`${path.relative(WORKDIR,root)}:${i+1}: ${line.slice(0,200)}`); });
  } else walk(root);
  return hits.slice(0,200).join('\n') || '(ничего не найдено)';
}
function toolGlob(args){
  const pat=args.pattern||'*';
  // простой glob: поддержка ** и *
  const re=new RegExp('^'+pat.split(/(\*\*\/|\*|\?)/).map(x=>x==='**/'?'(.*/)?':x==='*'?'[^/]*':x==='?'?'[^/]':x.replace(/[.+^${}()|[\]\\]/g,'\\$&')).join('')+'$');
  const out=[];
  function walk(d){ let entries=[]; try{entries=fs.readdirSync(d,{withFileTypes:true});}catch{return;} for(const e of entries){ if(e.name==='.git'||e.name==='node_modules') continue; const full=path.join(d,e.name); const rel=path.relative(WORKDIR,full).replace(/\\/g,'/'); if(e.isDirectory()) walk(full); else if(e.isFile() && re.test(rel)) out.push(rel); if(out.length>=500) return; } }
  walk(WORKDIR); return out.slice(0,500).join('\n') || '(ничего не найдено)';
}
const HANDLERS={bash:toolBash,read:toolRead,write:toolWrite,edit:toolEdit,grep:toolGrep,glob:toolGlob};
function runTool(name,args,onEvent){
  onEvent({type:'tool',name,args});
  const h=HANDLERS[name]; if(!h){ const t=`неизвестный инструмент: ${name}`; onEvent({type:'tool_result',name,text:t}); return t; }
  try{ const r=h(args,onEvent); const t=typeof r==='string'?r:JSON.stringify(r); onEvent({type:'tool_result',name,text:truncate(t,2000)}); return t; }
  catch(e){ const t=`ошибка: ${e.message}`; onEvent({type:'tool_result',name,text:t}); return t; }
}
const LIMITS = {};

function humanEta(sec){ sec=Math.max(0,Math.floor(sec)); if(sec<60) return sec+' с'; const m=Math.floor(sec/60); if(m<60) return m+' мин'; return Math.floor(m/60)+' ч '+(m%60)+' мин'; }
function waitSeconds(e, body){
  const ra = e && e.headers && (e.headers.get?e.headers.get('retry-after'):e.headers['retry-after']);
  if(ra){ const n=parseFloat(ra); if(!Number.isNaN(n)) return n; }
  const code = e && e.status;
  if(![402,429,503].includes(code)) return null;
  const m = (body||'').match(/(\d+(?:[.,]\d+)?)\s*(?:seconds|secs|сек)/i);
  if(m) return parseFloat(m[1].replace(',','.'))+1;
  const low=(body||'').toLowerCase();
  if(low.includes('free_limit')||low.includes('free limit')||low.includes('rate limit')) return 46;
  return null;
}
function shortError(body){ try{ const d=JSON.parse(body); let v=d.error||d.message; if(v && typeof v==='object') v=v.message||JSON.stringify(v); if(typeof v==='string') return v.slice(0,220); }catch{} return String(body||'').trim().slice(0,220)||'пусто'; }

function plainMessages(messages){
  const out=[];
  for(const m of messages){
    const role=m.role;
    if(role==='tool'){ out.push({role:'user',content:`[результат инструмента]\n${String(m.content||'').slice(0,2000)}`}); continue; }
    if(role==='assistant' && m.tool_calls){ const text=m.content||''; const names=(m.tool_calls||[]).map(tc=>(tc.function||{}).name||'?').join(', '); out.push({role:'assistant',content:(text+`\n[вызваны инструменты: ${names}]`).trim()}); continue; }
    out.push({role, content:m.content||''});
  }
  return out;
}
function shrinkMessages(messages, limitChars=12000){
  const sys=messages.filter(m=>m.role==='system').slice(0,1);
  const rest=messages.filter(m=>m.role!=='system');
  const kept=[]; let total=sys.reduce((a,m)=>a+JSON.stringify(m).length,0);
  for(let i=rest.length-1;i>=0;i--){ let m=rest[i]; let s=JSON.stringify(m); if(s.length>4000){ m={...m}; if(typeof m.content==='string') m.content=m.content.slice(0,3000)+'\n...(обрезано)'; s=JSON.stringify(m); }
    if(kept.length && total+s.length>limitChars) continue; kept.push(m); total+=s.length; }
  kept.reverse(); return [...sys,...kept];
}
function isTooLong(code, body){ const b=(body||'').toLowerCase(); return code===413 || b.includes('too long') || b.includes('prompt too'); }
function isToolError(code, body){ const b=(body||'').toLowerCase(); return code===400 && (b.includes('tool')||b.includes('function call')||b.includes('tool_calls')); }

async function postChat(endpoint, headers, payload){
  const r = await fetch(endpoint, {method:'POST', headers, body: JSON.stringify(payload)});
  const text = await r.text();
  if(!r.ok){ const err=new Error(`HTTP ${r.status}`); err.status=r.status; err.body=text; err.headers=r.headers; throw err; }
  return JSON.parse(text);
}

async function requestModel(p, messages){
  const model=p.model || (p.models&&p.models[0]) || MODEL;
  const full=[{role:'system',content:SYSTEM_PROMPT}, ...messages];
  const basePayload={model, messages:full, tools:TOOLS};
  const headers={'Content-Type':'application/json','User-Agent':'Mozilla/5.0','HTTP-Referer':'http://localhost','X-Title':'ccweb'};
  if(p.key) headers['Authorization']='Bearer '+p.key;
  let data;
  try{
    data = await postChat(p.endpoint, headers, basePayload);
  }catch(e){
    const body=e.body||'';
    if(isTooLong(e.status, body)){
      try{
        data = await postChat(p.endpoint, headers, {...basePayload, messages:shrinkMessages(full,10000)});
      }catch(e2){
        const body2=e2.body||'';
        if(isTooLong(e2.status,body2) || isToolError(e2.status,body2)){
          data = await postChat(p.endpoint, headers, {model, messages:shrinkMessages(plainMessages(full),6000)});
        } else { throw e2; }
      }
    } else if(isToolError(e.status, body)){
      data = await postChat(p.endpoint, headers, {model, messages:shrinkMessages(plainMessages(full),10000)});
    } else {
      throw e;
    }
  }
  const msg = (((data||{}).choices||[])[0]||{}).message || {};
  if(!msg.role) msg.role='assistant';
  return msg;
}

async function requestProxy(p, payload, modelOverride){
  const model = modelOverride || p.model || (p.models&&p.models[0]) || MODEL;
  const body={...payload, model}; delete body.stream;
  const headers={'Content-Type':'application/json','User-Agent':'Mozilla/5.0','HTTP-Referer':'http://localhost','X-Title':'ccweb'};
  if(p.key) headers['Authorization']='Bearer '+p.key;
  const data = await postChat(p.endpoint, headers, body);
  data.ccweb_provider = p.name; data.ccweb_model = model; return data;
}

async function callModel(messages, emit){
  const problems=[]; const now=Date.now();
  for(const p of providerChain()){
    const until=LIMITS[p.id]||0;
    if(until>now){ problems.push(`${p.name}: лимит, ещё ${humanEta((until-now)/1000)}`); continue; }
    for(let attempt=0; attempt<3; attempt++){
      try{ return await requestModel(p, messages); }
      catch(e){
        const body=e.body||String(e.message||e);
        const wait=waitSeconds(e, body);
        if(wait && wait<=90){ if(emit) emit({type:'status',text:`${p.name}: лимит, жду ${humanEta(wait)}`}); await new Promise(r=>setTimeout(r,(wait+1)*1000)); continue; }
        if(wait){ LIMITS[p.id]=Date.now()+wait*1000; problems.push(`${p.name}: лимит, ещё ${humanEta(wait)}`); }
        else { problems.push(`${p.name}: ${e.status?('API '+e.status):e.name||'ошибка'} — ${shortError(body)}`); }
        break;
      }
    }
  }
  throw new Error('не удалось получить ответ ни от одного провайдера:\n'+problems.join('\n'));
}

async function proxyChat(payload){
  const want=(payload.model||'').trim();
  const modelOverride = (!want || want==='auto' || want==='ccweb' || want==='default') ? null : want;
  const problems=[]; const now=Date.now();
  for(const p of providerChain()){
    const until=LIMITS[p.id]||0;
    if(until>now){ problems.push(`${p.name}: лимит, ещё ${humanEta((until-now)/1000)}`); continue; }
    for(let attempt=0; attempt<3; attempt++){
      try{ return await requestProxy(p, payload, modelOverride); }
      catch(e){
        const body=e.body||String(e.message||e);
        const wait=waitSeconds(e, body);
        if(wait && wait<=90){ await new Promise(r=>setTimeout(r,(wait+1)*1000)); continue; }
        if(wait){ LIMITS[p.id]=Date.now()+wait*1000; problems.push(`${p.name}: лимит, ещё ${humanEta(wait)}`); }
        else { problems.push(`${p.name}: ${e.status?('API '+e.status):e.name||'ошибка'} — ${shortError(body)}`); }
        break;
      }
    }
  }
  throw new Error('не удалось получить ответ ни от одного провайдера:\n'+problems.join('\n'));
}
const sessions = new Map();
function getSession(id){
  if(!sessions.has(id)){
    const file=path.join(SESSIONS, id.replace(/[^a-zA-Z0-9._-]/g,'_')+'.json');
    let messages=[]; try{ messages=JSON.parse(fs.readFileSync(file,'utf8')).messages||[]; }catch{}
    sessions.set(id,{id,messages,file,stop:false});
  }
  return sessions.get(id);
}
function saveSession(s){ try{ fs.writeFileSync(s.file, JSON.stringify({id:s.id,messages:s.messages},null,2)); }catch{} }

async function runAgent(session, userText, emit){
  session.stop=false;
  session.messages.push({role:'user',content:userText});
  emit({type:'status',text:'думаю'});
  try{
    for(let step=0; step<MAX_STEPS; step++){
      if(session.stop){ emit({type:'error',text:'остановлено'}); return; }
      const msg = await callModel(session.messages, emit);
      const toolCalls = msg.tool_calls || [];
      session.messages.push(msg);
      if(msg.content) emit({type:'text', text: msg.content});
      if(!toolCalls.length) { emit({type:'done'}); return; }
      for(const call of toolCalls){
        if(session.stop){ emit({type:'error',text:'остановлено'}); return; }
        const name=((call.function||{}).name)||'';
        let args={}; try{ args=JSON.parse((call.function||{}).arguments||'{}'); }catch{ args={}; }
        const result = runTool(name, args, emit);
        session.messages.push({role:'tool', tool_call_id: call.id, content: String(result)});
      }
      emit({type:'status',text:'думаю'});
    }
    emit({type:'error',text:`лимит шагов (${MAX_STEPS})`});
  } finally { saveSession(session); }
}

function json(res, code, data){
  const body=Buffer.from(JSON.stringify(data));
  res.writeHead(code, {'Content-Type':'application/json; charset=utf-8','Content-Length':body.length});
  res.end(body);
}
function readBody(req){ return new Promise((resolve,reject)=>{ let b=''; req.on('data',c=>{ b+=c; if(b.length>5_000_000) req.destroy(); }); req.on('end',()=>{ try{ resolve(b?JSON.parse(b):{}); }catch(e){ resolve({}); } }); req.on('error',reject); }); }

function authorized(req, url){
  if(!TOKEN) return true;
  const cookie=req.headers.cookie||'';
  if(cookie.includes('ccweb_token='+TOKEN)) return true;
  if(url.searchParams.get('t')===TOKEN) return true;
  const auth=req.headers.authorization||'';
  if(auth==='Bearer '+TOKEN) return true;
  const bearer=auth.startsWith('Bearer ')?auth.slice(7).trim():'';
  if(bearer && matchApiKey(bearer)) return true;
  const t=url.searchParams.get('t'); if(t && matchApiKey(t)) return true;
  return false;
}
function deny(res){
  const page=Buffer.from("<!doctype html><meta charset='utf-8'><title>ccweb</title><body style='font-family:system-ui;padding:40px;background:#141218;color:#e6e0e9'><h1>ccweb</h1><p>Нужен ключ доступа: открой адрес с <code>?t=КЛЮЧ</code>.</p></body>");
  res.writeHead(401, {'Content-Type':'text/html; charset=utf-8','Content-Length':page.length}); res.end(page);
}

function statusPayload(){
  const now=Date.now();
  const providers=allSources().map(s=>{ const until=LIMITS[s.id]||0; return {id:s.id,name:s.name,keyless:!!s.keyless,models:(s.models||[]).slice(0,6),status:until>now?'limited':'ready',retry_in_seconds:until>now?Math.floor((until-now)/1000):0,retry_human:until>now?humanEta((until-now)/1000):''}; });
  const keys=loadApiKeys().map(k=>publicKey(k));
  return {ok:true,name:'ccweb',provider:(findSource(ACTIVE_ID)||customSource()||{}).name||'ccweb (авто)',workdir:WORKDIR,providers,keys:{total:keys.length,active:keys.filter(k=>k.status==='active').length,expired:keys.filter(k=>k.status==='expired').length}};
}

function serveStatic(req,res,url){
  let rel = decodeURIComponent(url.pathname);
  if(rel==='/' ) rel='/index.html';
  rel = rel.replace(/^\/+/, '');
  let p = path.resolve(WEB, rel);
  if(!p.startsWith(WEB) || !fs.existsSync(p) || fs.statSync(p).isDirectory()) p = path.join(WEB,'index.html');
  const ext=path.extname(p).toLowerCase();
  const types={'.html':'text/html; charset=utf-8','.css':'text/css; charset=utf-8','.js':'text/javascript; charset=utf-8','.json':'application/json; charset=utf-8','.webmanifest':'application/manifest+json; charset=utf-8','.svg':'image/svg+xml','.png':'image/png','.gif':'image/gif','.webp':'image/webp','.ico':'image/x-icon'};
  const data=fs.readFileSync(p);
  const headers={'Content-Type':types[ext]||'application/octet-stream','Content-Length':data.length};
  if(path.basename(p)==='sw.js'){ headers['Cache-Control']='no-cache'; headers['Service-Worker-Allowed']='/'; }
  if(TOKEN && url.searchParams.get('t')===TOKEN){ headers['Set-Cookie']=`ccweb_token=${TOKEN}; Path=/; Max-Age=31536000; SameSite=Lax`; }
  res.writeHead(200, headers); res.end(data);
}

const server = http.createServer(async (req,res)=>{
  try{
    const url=new URL(req.url, `http://${req.headers.host||'localhost'}`);
    if(url.pathname==='/health') return json(res,200,{ok:true});
    if(url.pathname==='/status') {
      const s=statusPayload();
      const rows=s.providers.map(p=>`<tr><td><span style="color:${p.status==='ready'?'#7bd88f':'#f2b8b5'};font-weight:600">●</span> ${p.name}</td><td>${p.status==='ready'?'работает':'лимит ('+p.retry_human+')'}</td><td style="color:#cac4d0">${(p.models||[]).join(', ')||'—'}</td></tr>`).join('');
      const page=Buffer.from(`<!doctype html><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>ccweb · статус</title><body style='font-family:system-ui;margin:0;background:#141218;color:#e6e0e9'><div style='max-width:900px;margin:0 auto;padding:28px 18px'><h1 style='margin:0 0 6px;font-size:28px'>ccweb статус</h1><p style='margin:0 0 22px;color:#cac4d0'>Провайдер: <b style='color:#e6e0e9'>${s.provider}</b> · Папка: ${s.workdir}</p><div style='background:#211f26;border-radius:20px;overflow:hidden'><table style='width:100%;border-collapse:collapse'><thead><tr style='text-align:left;color:#cac4d0;font-size:13px'><th style='padding:14px 16px'>Провайдер</th><th style='padding:14px 16px'>Статус</th><th style='padding:14px 16px'>Модели</th></tr></thead><tbody>${rows}</tbody></table></div></div></body>`);
      res.writeHead(200,{'Content-Type':'text/html; charset=utf-8','Content-Length':page.length}); return res.end(page);
    }
    if(!authorized(req,url)) return deny(res);

    if(req.method==='GET'){
      if(url.pathname==='/api/state'){
        const active=findSource(ACTIVE_ID)||customSource();
        const limits={}; for(const [pid,until] of Object.entries(LIMITS)){ if(until>Date.now()) limits[(findSource(pid)||{}).name||pid]=humanEta((until-Date.now())/1000); }
        return json(res,200,{model:(active&&active.models&&active.models[0])||MODEL,base:(active&&active.base)||API_BASE,provider:(active&&active.name)||'ccweb (авто)',keyless:!!(active&&active.keyless),workdir:WORKDIR,mock:false,limits});
      }
      if(url.pathname==='/api/providers'){
        const sources=[{id:'ccweb',name:'ccweb (авто)',base:'',models:['auto'],tail:'',keyless:true,active:ACTIVE_ID==='ccweb'}];
        for(const s of allSources()) sources.push({id:s.id,name:s.name,base:s.base||s.endpoint,models:(s.models||[]).slice(0,4),tail:(s.key||'').slice(-4),keyless:!!s.keyless,active:s.id===ACTIVE_ID});
        return json(res,200,{sources});
      }
      if(url.pathname==='/api/keys'){
        const keys=loadApiKeys().map(k=>publicKey(k)).sort((a,b)=>(b.created_at||0)-(a.created_at||0));
        return json(res,200,{keys});
      }
      if(url.pathname==='/api/status') return json(res,200,statusPayload());
      if(url.pathname.startsWith('/api/session/')){
        const sid=url.pathname.split('/').pop();
        return json(res,200,{messages:getSession(sid).messages});
      }
      if(url.pathname==='/v1/models'){
        const seen=new Set(); const data=[];
        for(const s of allSources()) for(const m of (s.models||[])){ const id=(m.includes('/')||s.id==='custom')?m:`${s.id}/${m}`; if(seen.has(id)) continue; seen.add(id); data.push({id,object:'model',owned_by:s.name}); }
        data.unshift({id:'auto',object:'model',owned_by:'ccweb'},{id:'ccweb',object:'model',owned_by:'ccweb'});
        return json(res,200,{object:'list',data});
      }
      return serveStatic(req,res,url);
    }

    if(req.method==='POST'){
      const body=await readBody(req);
      if(url.pathname==='/v1/chat/completions'){
        try{ const data=await proxyChat(body); return json(res,200,data); }
        catch(e){ return json(res,502,{error:{message:String(e.message||e).slice(0,500),type:'ccweb_error'}}); }
      }
      if(url.pathname==='/api/keys'){
        const name=(body.name||'ключ').toString().slice(0,60);
        let days=body.days; if(days==='never'||days==='none'||days==='null'||days==='') days=null; if(days!=null){ days=parseInt(days,10); if(![7,90].includes(days)) return json(res,400,{error:'разрешён срок: 7, 90 или never'}); }
        const item=issueApiKey(name, days); const pub=publicKey(item); pub.key=item.key; return json(res,200,{ok:true,item:pub});
      }
      if(url.pathname==='/api/keys/delete'){
        const id=(body.id||'').trim(); const keys=loadApiKeys(); const n=keys.filter(k=>k.id!==id); if(n.length===keys.length) return json(res,404,{error:'ключ не найден'}); saveApiKeys(n); return json(res,200,{ok:true});
      }
      if(url.pathname==='/api/config'){
        if(body.use){ const p=findSource(body.use); if(p){ ACTIVE_ID=p.id; if(p.base) API_BASE=p.base; if(p.key) API_KEY=p.key; if(p.models&&p.models[0]) MODEL=p.models[0]; } }
        let manual=false;
        if(Object.prototype.hasOwnProperty.call(body,'base')){ API_BASE=(body.base||'').replace(/\/$/,''); manual=true; }
        if(Object.prototype.hasOwnProperty.call(body,'model')){ MODEL=body.model||MODEL; manual=true; }
        if(Object.prototype.hasOwnProperty.call(body,'key')){ const k=(body.key||'').trim(); if(k) API_KEY=k; manual=true; }
        if(manual && !body.use){ if(API_KEY && API_BASE){ const savedP=upsertSavedProvider(body.name||'свой ключ',API_BASE,API_KEY,MODEL); ACTIVE_ID=(savedP&&savedP.id)||'custom'; } else { ACTIVE_ID=ACTIVE_ID||'ccweb'; } }
        saveJSON(CONFIG_FILE,{base:API_BASE,key:API_KEY,model:MODEL,provider:ACTIVE_ID});
        return json(res,200,{ok:true,provider:ACTIVE_ID});
      }
      if(url.pathname==='/api/abort'){ getSession(body.session||'').stop=true; return json(res,200,{ok:true}); }
      if(url.pathname==='/api/reset'){ const s=getSession(body.session||''); s.messages=[]; saveSession(s); return json(res,200,{ok:true}); }
      if(url.pathname==='/api/run'){
        const session=getSession(body.session || randomBytes(6).toString('hex'));
        const prompt=body.text||'';
        res.writeHead(200, {'Content-Type':'text/event-stream; charset=utf-8','Cache-Control':'no-cache','Connection':'keep-alive'});
        const send=(obj)=>{ try{ res.write(`data: ${JSON.stringify(obj)}\n\n`); }catch{} };
        send({type:'session',id:session.id});
        await runAgent(session, prompt, send);
        return res.end();
      }
      return json(res,404,{error:'not found'});
    }

    if(req.method==='DELETE' && url.pathname==='/api/keys'){
      const body=await readBody(req); const id=(body.id||'').trim();
      const keys=loadApiKeys(); const n=keys.filter(k=>k.id!==id); if(n.length===keys.length) return json(res,404,{error:'ключ не найден'}); saveApiKeys(n); return json(res,200,{ok:true});
    }

    res.writeHead(405); res.end();
  }catch(e){
    try{ json(res,500,{error:String(e.message||e)}); }catch{}
  }
});

server.listen(PORT, HOST, ()=>{ console.log(`ccweb (js)  провайдер=${(findSource(ACTIVE_ID)||{}).name||'ccweb (авто)'}  папка=${WORKDIR}`); console.log(`http://${HOST}:${PORT}`); });
