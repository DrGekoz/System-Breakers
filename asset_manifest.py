"""Small, stdlib-only episode manifest and disk reconciliation helpers."""
from __future__ import annotations
import hashlib, json, os
from datetime import datetime, timezone
from pathlib import Path

IMAGE_EXTS = {'.png', '.jpg', '.jpeg', '.webp'}

def utcnow(): return datetime.now(timezone.utc).isoformat()
def manifest_path(ep): return Path(ep) / 'episode_manifest.json'
def ledger_path(ep): return Path(ep) / 'events.jsonl'
def load_manifest(ep):
    try: return json.loads(manifest_path(ep).read_text(encoding='utf-8'))
    except Exception: return {'version': 1, 'assets': {}, 'rejections': []}
def save_manifest(ep, data):
    p=manifest_path(ep); p.parent.mkdir(parents=True, exist_ok=True)
    tmp=p.with_suffix('.tmp'); tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding='utf-8'); os.replace(tmp,p)
def event(ep, name, **data):
    p=ledger_path(ep); p.parent.mkdir(parents=True, exist_ok=True)
    with p.open('a', encoding='utf-8') as f: f.write(json.dumps({'time':utcnow(),'event':name,**data}, separators=(',',':'))+'\n')
def validate_image(path):
    p=Path(path)
    if not p.is_file() or p.suffix.lower() not in IMAGE_EXTS or p.stat().st_size < 256: return False
    try:
        from PIL import Image
        with Image.open(p) as im: im.verify()
    except Exception: return False
    return True
def asset_status(path, expected=None):
    p=Path(path); ok=validate_image(p)
    status='ready' if ok else ('missing' if not p.exists() else 'invalid')
    out={'path':str(p),'status':status,'exists':p.exists()}
    if ok:
        out['bytes']=p.stat().st_size; out['sha256']=hashlib.sha256(p.read_bytes()).hexdigest()
    if expected and out.get('sha256') != expected: out['status']='changed'
    return out
def reconcile(ep):
    ep=Path(ep); m=load_manifest(ep); assets=m.setdefault('assets',{}); seen=set()
    for p in ep.rglob('*'):
        if p.is_file() and p.suffix.lower() in IMAGE_EXTS:
            rel=p.relative_to(ep).as_posix(); seen.add(rel); old=assets.get(rel,{})
            st=asset_status(p, old.get('sha256')); assets[rel]={**old,**st,'updated_at':utcnow()}
    for rel, rec in assets.items():
        if rel not in seen: rec.update({'status':'deleted','exists':False})
    m['reconciled_at']=utcnow(); save_manifest(ep,m); return m

def record_rejection(ep, asset, reason='rejected'):
    m=load_manifest(ep); item={'asset':asset,'reason':reason,'time':utcnow()}
    m.setdefault('rejections',[]).append(item); save_manifest(ep,m); event(ep,'image_rejected',**item); return item
