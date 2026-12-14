#!/usr/bin/env node
import fs from 'node:fs';
import path from 'node:path';
import http from 'node:http';
import {spawn} from 'node:child_process';

function arg(name, fallback='') {
  const i=process.argv.indexOf(name);
  return i >= 0 && process.argv[i+1] ? process.argv[i+1] : fallback;
}
function sleep(ms){return new Promise(resolve=>setTimeout(resolve,ms));}
function fail(message){throw new Error(message);}

const reference=path.resolve(arg('--reference'));
const episode=path.resolve(arg('--episode'));
const outputDir=path.resolve(arg('--output-dir',path.join(episode,'mastered')));
const rackPort=Number(arg('--rack-port',process.env.RACK4MASTER_PORT || '8788'));
const bitDepth=Number(arg('--bit-depth','24')) === 16 ? 16 : 24;
const chromePath=arg('--chrome','C:/Program Files/Google/Chrome/Application/chrome.exe');
const cdpPort=Number(arg('--cdp-port',String(9347)));
const bridgeRoot=path.dirname(new URL(import.meta.url).pathname).replace(/^\/(\w):/, '$1:');

if(!fs.existsSync(reference)) fail(`reference WAV missing: ${reference}`);
if(!fs.existsSync(episode)) fail(`episode directory missing: ${episode}`);
fs.mkdirSync(outputDir,{recursive:true});
const targets=fs.readdirSync(episode)
  .filter(name=>/^track_\d+\.wav$/i.test(name))
  .sort((a,b)=>Number(a.match(/\d+/)[0])-Number(b.match(/\d+/)[0]));
if(!targets.length) fail(`no track_XX.wav files in ${episode}`);

let capturePath=null;
let captureResolve=null;
let captureReject=null;
let captureServer;
const captureReady=new Promise((resolve,reject)=>{captureResolve=resolve;captureReject=reject;});
captureServer=http.createServer((req,res)=>{
  res.setHeader('Access-Control-Allow-Origin','*');
  res.setHeader('Access-Control-Allow-Methods','POST, OPTIONS');
  res.setHeader('Access-Control-Allow-Headers','Content-Type');
  if(req.method==='OPTIONS'){res.writeHead(204);res.end();return;}
  if(req.method!=='POST' || req.url!=='/capture' || !capturePath){res.writeHead(404);res.end('not found');return;}
  const destination=fs.createWriteStream(capturePath);
  req.pipe(destination);
  req.on('error',err=>{destination.destroy(); captureReject(err);});
  destination.on('error',captureReject);
  destination.on('finish',()=>{res.writeHead(200,{'Content-Type':'text/plain'});res.end('ok');captureResolve(capturePath);});
});
await new Promise((resolve,reject)=>{captureServer.listen(0,'127.0.0.1',resolve);captureServer.once('error',reject);});
const capturePort=captureServer.address().port;

let chrome;
let ws;
let nextId=1;
const pending=new Map();
function rpc(method,params={}){
  return new Promise((resolve,reject)=>{
    const id=nextId++; pending.set(id,{resolve,reject});
    ws.send(JSON.stringify({id,method,params}));
  });
}
async function evaluate(expression){
  const response=await rpc('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});
  if(response.exceptionDetails) throw new Error(response.exceptionDetails.exception?.description || 'Runtime.evaluate failed');
  return response.result?.result?.value;
}
async function getJson(url){const response=await fetch(url);return response.json();}
async function waitForTarget(){
  const deadline=Date.now()+30000;
  while(Date.now()<deadline){
    try{
      const rows=await getJson(`http://127.0.0.1:${cdpPort}/json`);
      const page=rows.find(row=>row.type==='page');
      if(page) return page;
    }catch{}
    await sleep(200);
  }
  throw new Error('Chrome CDP did not start');
}
async function waitUntil(expression,label,timeout=180000){
  const deadline=Date.now()+timeout;
  while(Date.now()<deadline){
    if(await evaluate(expression)) return;
    await sleep(250);
  }
  throw new Error(`timeout waiting for ${label}`);
}
async function setFile(selector,file){
  const document=(await rpc('DOM.getDocument',{depth:1})).result.root;
  const node=(await rpc('DOM.querySelector',{nodeId:document.nodeId,selector})).result.nodeId;
  if(!node) throw new Error(`missing file input ${selector}`);
  await rpc('DOM.setFileInputFiles',{nodeId:node,files:[file]});
}

try {
  chrome=spawn(chromePath,[
    '--headless=new','--disable-gpu','--no-sandbox','--no-first-run','--no-default-browser-check',
    `--remote-debugging-port=${cdpPort}`,`--user-data-dir=${path.join(episode,'.rack4master-profile')}`,
    `http://127.0.0.1:${rackPort}/`
  ],{stdio:'ignore'});
  const page=await waitForTarget();
  ws=new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((resolve,reject)=>{ws.addEventListener('open',resolve);ws.addEventListener('error',reject);});
  ws.addEventListener('message',event=>{
    const message=JSON.parse(event.data);
    if(message.id && pending.has(message.id)){
      const request=pending.get(message.id); pending.delete(message.id);
      if(message.error) request.reject(new Error(message.error.message)); else request.resolve(message);
    }
  });
  await rpc('Page.enable'); await rpc('Runtime.enable'); await rpc('DOM.enable');
  await waitUntil("document.readyState==='complete' && !!document.querySelector('#fileRef')",'rack4master page');
  await evaluate("window.__errs=[]; addEventListener('error',e=>window.__errs.push(e.message)); addEventListener('unhandledrejection',e=>window.__errs.push(String(e.reason))); window.__realCreateObjectURL=URL.createObjectURL.bind(URL); URL.createObjectURL=function(blob){window.__lastExportBlob=blob; return window.__realCreateObjectURL(blob)}; true");
  await setFile('#fileRef',reference);
  await waitUntil("document.querySelector('#fileRef').files.length===1 && !document.querySelector('#infoRef').textContent.includes('NO FILE')",'reference decode');
  const records=[];
  for(let n=0;n<targets.length;n++){
    const target=targets[n];
    const match=target.match(/(\d+)/); const index=Number(match[1]);
    const source=path.join(episode,target);
    const output=path.join(outputDir,`mastered_track_${String(index).padStart(2,'0')}.wav`);
    const partial=output+'.part';
    fs.rmSync(partial,{force:true});
    capturePath=partial;
    captureResolve=null; captureReject=null;
    let capturePromise=new Promise((resolve,reject)=>{captureResolve=resolve;captureReject=reject;});
    await evaluate("window.__lastExportBlob=null; true");
    await setFile('#fileTarget',source);
    await waitUntil("document.querySelector('#fileTarget').files.length===1 && !document.querySelector('#infoTarget').textContent.includes('NO FILE')",`${target} decode`);
    await evaluate("document.querySelector('#analyzeBtn').click(); true");
    await waitUntil("document.querySelector('#resultSection').style.display!=='none' && document.querySelector('#sText').textContent.includes('DONE')",`${target} analysis`);
    await evaluate("document.querySelector('#downloadBtn').click(); true");
    await waitUntil("document.querySelector('#exportFmtDialog').style.display!=='none'",`${target} export dialog`);
    if(bitDepth===24) await evaluate("document.querySelector('#efmt24').click(); true");
    else await evaluate("document.querySelector('#efmt16').click(); true");
    await evaluate("document.querySelector('#efmtOrig').click(); document.querySelector('#efmtGo').click(); true");
    await waitUntil("!!window.__lastExportBlob",`${target} export render`,900000);
    const upload=await evaluate(`fetch('http://127.0.0.1:${capturePort}/capture',{method:'POST',headers:{'Content-Type':'audio/wav'},body:window.__lastExportBlob}).then(r=>r.text())`);
    if(upload!=='ok') throw new Error(`capture failed for ${target}: ${upload}`);
    await capturePromise;
    if(!fs.existsSync(partial) || fs.statSync(partial).size<1000) throw new Error(`empty rack4master export for ${target}`);
    fs.renameSync(partial,output);
    const state=await evaluate("({status:document.querySelector('#sText').textContent,errs:window.__errs||[]})");
    if(state.errs.length) throw new Error(`${target} browser errors: ${state.errs.join(' | ')}`);
    records.push({index,input:source,output,settings:await evaluate("Object.fromEntries([...document.querySelectorAll('input[type=range]')].map(x=>[x.id,Number(x.value)]))"),bit_depth:bitDepth,sample_rate:'original',browser_status:state.status});
    console.log(`[RACK4MASTER] ${n+1}/${targets.length} ${target} -> ${output}`, 'flush');
  }
  const manifest={version:1,engine:'rack4master-reference-browser',reference,bit_depth:bitDepth,tracks:records};
  const manifestPath=path.join(episode,'mastering_manifest.json');
  fs.writeFileSync(manifestPath,JSON.stringify(manifest,null,2)+'\n');
  console.log(JSON.stringify({ok:true,manifest:manifestPath,tracks:records.length},null,2));
} finally {
  try{if(ws) ws.close();}catch{}
  try{if(chrome) chrome.kill();}catch{}
  try{if(captureServer) captureServer.close();}catch{}
}
