"""Canonical DSSC episode contract shared by every production stage."""
from __future__ import annotations
import json, time
from pathlib import Path

def load_episode(path):
    p=Path(path); return json.loads(p.read_text(encoding='utf-8')) if p.exists() else {}

def save_episode(path, data):
    p=Path(path); p.parent.mkdir(parents=True,exist_ok=True); data=dict(data); data.setdefault('schema_version',1); data['updated_at']=time.time(); p.write_text(json.dumps(data,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')

def ensure_episode(path, title, target_minutes=None):
    d=load_episode(path); d.setdefault('schema_version',1); d.setdefault('title',title)
    if target_minutes is not None: d['target_minutes']=target_minutes
    elif 'target_minutes' not in d: d['target_minutes']=None
    d.setdefault('tracks',[])
    for key,defaults in {'mastering':{'reference':None,'tracks':[]},'mix':{'audio':None,'chapters':[]},'visuals':{'image_pipeline_version':0,'hero':None,'hero_source':None,'thumbnail':None,'thumbnail_source':None,'album_art':None,'overlay':None,'parallax_loop':None,'vj':None,'glitch_library':[],'glitch_selected':None,'thumbnail_prompt':None,'hero_prompt':None,'hero_prompt_template':None,'hero_template_name':None,'template_selection':{},'thumbnail_details':{},'hero_details':{},'references':[]},'metadata':{},'verification':{}}.items():
        if not isinstance(d.get(key),dict): d[key]={}
        for field,value in defaults.items(): d[key].setdefault(field,value)
    save_episode(path,d); return d

def actual_chapters(chapter_file):
    d=json.loads(Path(chapter_file).read_text(encoding='utf-8')); return d.get('chapters',d) if isinstance(d,dict) else d
