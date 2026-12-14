import fs from 'node:fs';
import path from 'node:path';
import {spawn} from 'node:child_process';

const ROOT = 'F:/aaaaaVIBECODING/System Breakers/Deep Space Social Club';
const REF = `${ROOT}/mastering_ref/5107882_Four Twenty_Original Mix.wav`;
const TARGET = `${ROOT}/test_episodes/rack4master_target_5s.wav`;
const DOWNLOADS = `${ROOT}/test_episodes/rack4master_ui_downloads`;
const PROFILE = `${ROOT}/test_episodes/.rack4master_chrome_profile`;
const PORT = 9338;
const CHROME = 'C:/Program Files/Google/Chrome/Application/chrome.exe';
fs.rmSync(DOWNLOADS, {recursive:true, force:true});
fs.mkdirSync(DOWNLOADS, {recursive:true});
fs.rmSync(PROFILE, {recursive:true, force:true});

const chrome = spawn(CHROME, [
  '--headless=new', '--disable-gpu', '--no-sandbox', '--no-first-run',
  `--remote-debugging-port=${PORT}`, `--user-data-dir=${PROFILE}`,
  'http://127.0.0.1:8788/'
], {stdio:'ignore'});
let ws;
let nextId=1;
const pending=new Map();
function sleep(ms){return new Promise(r=>setTimeout(r,ms));}
async function getJson(url){const r=await fetch(url); return r.json();}
async function waitForJson(){
  const deadline=Date.now()+30000;
  while(Date.now()<deadline){try{return await getJson(`http://127.0.0.1:${PORT}/json`);}catch{} await sleep(200);}
  throw new Error('Chrome CDP did not start');
}
function rpc(method, params={}){
  return new Promise((resolve,reject)=>{
    const id=nextId++; pending.set(id,{resolve,reject}); ws.send(JSON.stringify({id,method,params}));
  });
}
async function evaluate(expression){
  const r=await rpc('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});
  if(r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || 'Runtime.evaluate failed');
  return r.result?.result?.value;
}
async function waitUntil(expression, label, timeout=120000){
  const deadline=Date.now()+timeout;
  while(Date.now()<deadline){
    const value=await evaluate(expression);
    if(value) return value;
    await sleep(250);
  }
  throw new Error(`timeout waiting for ${label}`);
}
try {
  if(!fs.existsSync(REF) || !fs.existsSync(TARGET)) throw new Error('test WAV input missing');
  const targets=await waitForJson();
  const page=targets.find(x=>x.type==='page');
  if(!page) throw new Error('no CDP page target');
  ws=new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((resolve,reject)=>{ws.addEventListener('open',resolve); ws.addEventListener('error',reject);});
  ws.addEventListener('message', ev=>{
    const msg=JSON.parse(ev.data);
    if(msg.id && pending.has(msg.id)){
      const p=pending.get(msg.id); pending.delete(msg.id);
      if(msg.error) p.reject(new Error(msg.error.message)); else p.resolve(msg);
    }
  });
  await rpc('Page.enable'); await rpc('Runtime.enable'); await rpc('DOM.enable');
  await rpc('Browser.setDownloadBehavior',{behavior:'allow',downloadPath:DOWNLOADS});
  await waitUntil("document.readyState === 'complete' && !!document.querySelector('#fileRef')",'rack4master page');
  await evaluate("window.__errs=[]; addEventListener('error', e=>window.__errs.push(e.message)); addEventListener('unhandledrejection', e=>window.__errs.push(String(e.reason))); window.__realCreateObjectURL=URL.createObjectURL.bind(URL); URL.createObjectURL=function(blob){window.__lastExportBlob=blob; return window.__realCreateObjectURL(blob)}; true");
  const doc=(await rpc('DOM.getDocument',{depth:1})).result.root;
  for(const [selector,file,label] of [['#fileRef',REF,'reference'],['#fileTarget',TARGET,'target']]){
    const node=(await rpc('DOM.querySelector',{nodeId:doc.nodeId,selector})).result.nodeId;
    if(!node) throw new Error(`missing ${selector}`);
    await rpc('DOM.setFileInputFiles',{nodeId:node,files:[file]});
    await waitUntil(`document.querySelector('${selector}').files.length === 1 && !document.getElementById('info${label==='reference'?'Ref':'Target'}').textContent.includes('NO FILE')`,label+' decode');
  }
  await evaluate("document.querySelector('#analyzeBtn').click(); true");
  await waitUntil("document.querySelector('#resultSection').style.display !== 'none' && document.querySelector('#sText').textContent.includes('DONE')",'analysis',120000);
  await evaluate("document.querySelector('#downloadBtn').click(); true");
  await waitUntil("document.querySelector('#exportFmtDialog').style.display !== 'none'",'export dialog');
  await evaluate("document.querySelector('#efmtGo').click(); true");
  await waitUntil("!!window.__lastExportBlob",'export blob',180000);
  const b64=await evaluate("new Promise((resolve,reject)=>{const r=new FileReader(); r.onload=()=>resolve(String(r.result).split(',')[1]); r.onerror=reject; r.readAsDataURL(window.__lastExportBlob)})");
  const outPath=path.join(DOWNLOADS,'rack4master_export_16bit.wav');
  fs.writeFileSync(outPath,Buffer.from(b64,'base64'));
  const wav=outPath;
  const state=await evaluate("({status:document.querySelector('#sText').textContent, errs:window.__errs, resultVisible:document.querySelector('#resultSection').style.display !== 'none', analysisVisible:document.querySelector('#analysisPanel').style.display !== 'none'})");
  if(state.errs.length) throw new Error('browser errors: '+state.errs.join(' | '));
  console.log(JSON.stringify({ok:true, exported:wav, bytes:fs.statSync(wav).size, state},null,2));
  // Export captured and verified above.
} finally {
  try{if(ws) ws.close();}catch{}
  try{chrome.kill();}catch{}
}
