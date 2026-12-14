#!/usr/bin/env python3
import json,os,re,sys,urllib.request,subprocess
from pathlib import Path
from episode_contract import load_episode,save_episode
_PARENT=Path(__file__).resolve().parent.parent
if str(_PARENT) not in sys.path: sys.path.insert(0,str(_PARENT))
from cross_channel_descriptions import (
    full_length_description_for_pipeline,
    tags_for_pipeline,
    validate_full_length_description,
)
from local_llm import text as _local_llm_text

LM_URL=os.getenv('DSSC_LM_URL','http://127.0.0.1:8081/v1/chat/completions')

def build_prompt(episode):
 ep=Path(episode); d=load_episode(ep/'episode.json');
 # Keep metadata generation below small local-model context windows. The
 # canonical contract remains on disk; metadata only needs title, mix timing,
 # genre and visual identity, not every generation prompt/settings field.
 compact={k:d.get(k) for k in ('title','genre','target_minutes','planned_target_seconds','mix','visuals') if k in d}
 compact['mix']={k:v for k,v in (d.get('mix') or {}).items() if k in {'audio','duration_seconds','chapters'}}
 compact['visuals']={k:v for k,v in (d.get('visuals') or {}).items() if k in {'hero','thumbnail','image_prompt'}}
 template=(Path(__file__).with_name('metadata_prompt_template.txt')).read_text(encoding='utf-8'); return template.replace('{{EPISODE_JSON}}',json.dumps(compact,indent=2,ensure_ascii=False))

def _extract_json(text):
 text=str(text).strip()
 if text.startswith('```'):
  text=text.split('\n',1)[1] if '\n' in text else text[3:]
  if text.rstrip().endswith('```'): text=text.rstrip()[:-3].rstrip()
 try:return json.loads(text)
 except json.JSONDecodeError:
  start=text.find('{'); end=text.rfind('}')
  if start<0 or end<=start: raise ValueError('metadata LLM did not return JSON')
  return json.loads(text[start:end+1])

def generate_metadata(episode,model=None):
 ep=Path(episode); prompt=build_prompt(ep)
 provider=os.environ.get('DSSC_LLM_PROVIDER', os.environ.get('LLM_PROVIDER', 'bonsai')).strip().lower()
 if provider in {'bonsai','local-bonsai'}:
  raw=_local_llm_text([{'role':'user','content':prompt}],max_tokens=2400,temperature=0.2,timeout=420)
 else:
  r=subprocess.run(['codex.cmd','exec','--skip-git-repo-check','-c','model="gpt-5.6-luna"'],input=prompt,text=True,capture_output=True,cwd=str(_PARENT),timeout=420,shell=True)
  if r.returncode: raise RuntimeError(f'Codex metadata failed: {(r.stderr or r.stdout)[-2000:]}')
  raw=r.stdout
 meta=_extract_json(raw)
 expected=(load_episode(ep/'episode.json').get('mix') or {}).get('chapters') or []
 if len(meta.get('chapters') or []) != len(expected):
  generated=meta.get('chapters') or []
  meta['chapters']=[dict(row, title=str((generated[i] if i < len(generated) else {}).get('title') or row.get('title') or 'Deep Space Social Club')) for i,row in enumerate(expected)]
 meta['tags']=tags_for_pipeline('deep-space-social-club',tags=meta.get('tags'),context=f"{meta.get('title','')}\n{meta.get('description','')}")
 meta['description']=full_length_description_for_pipeline(meta.get('description',''),'deep-space-social-club',tags=meta['tags'],context=meta.get('title',''))
 if 'https://ko-fi.com/deepspacesocialclub/shop' not in meta['description']:
  meta['description'] += '\nDownload high quality audio files here!\nhttps://ko-fi.com/deepspacesocialclub/shop'
 if 'Produced, Mixed and Mastered by Deep Space Social Club' not in meta['description']:
  meta['description'] += '\nProduced, Mixed and Mastered by Deep Space Social Club'
 save_meta(ep,meta); return meta

def validate(meta,episode):
 if not isinstance(meta,dict) or not all(k in meta for k in ('title','description','tags','chapters')): raise ValueError('metadata must contain title, description, tags, chapters')
 d=load_episode(Path(episode)/'episode.json'); expected=d.get('mix',{}).get('chapters',[]); got=meta['chapters']
 if not isinstance(meta['tags'],list) or not meta['tags']: raise ValueError('metadata tags must be a non-empty list')
 full_checks=validate_full_length_description(meta['description'],'deep-space-social-club')
 if not full_checks['ok']: raise ValueError(f"invalid full-length description: {full_checks}")
 if len(got)!=len(expected): raise ValueError(f'chapter count mismatch: expected {len(expected)}, got {len(got)}')
 for a,b in zip(got,expected):
  if not isinstance(a,dict) or a.get('timestamp')!=b.get('timestamp') or a.get('title')!=b.get('title'): raise ValueError('chapter timestamp/title does not match canonical manifest')
 if 'https://ko-fi.com/deepspacesocialclub/shop' not in meta['description']: raise ValueError('Ko-Fi shop link missing')
 if 'spotify' in meta['description'].lower(): raise ValueError('Spotify reference forbidden')
 if 'Produced, Mixed and Mastered by Deep Space Social Club' not in meta['description']: raise ValueError('required credit missing')
 return True

def save_meta(episode,meta):
 ep=Path(episode); validate(meta,ep); (ep/'metadata.json').write_text(json.dumps(meta,indent=2,ensure_ascii=False)+'\n',encoding='utf-8'); d=load_episode(ep/'episode.json');d['metadata']=meta;save_episode(ep/'episode.json',d)
if __name__=='__main__':
 import argparse;a=argparse.ArgumentParser();a.add_argument('episode');a.add_argument('--prompt',action='store_true');print(build_prompt(a.parse_args().episode) if a.parse_args().prompt else 'Use --prompt to emit the LLM template')
