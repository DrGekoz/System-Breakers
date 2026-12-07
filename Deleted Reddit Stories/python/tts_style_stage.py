"""Precompute all DRS sentence styles before Higgs TTS starts."""
from __future__ import annotations
import argparse, json, os, re, sys
from pathlib import Path

HERE=Path(__file__).resolve().parent
TOOLS=HERE.parent/'tools'
sys.path.insert(0,str(HERE));sys.path.insert(0,str(TOOLS))
import tts_style_instructions as planner
import tts_sentence_utils as tsu
import sound_design_planner as sdp
import sound_meta
import hashlib
import tts_text_planner as text_planner


def _classify_text(ep,name,index,text, *, cache_only=False):
    digest=hashlib.sha256(text.encode()).hexdigest()
    path=ep/'tts_text_classification'/name/f'{index:04d}_{digest[:12]}.json'
    return text_planner.classify_cached(text,path,None if cache_only else text_planner.configured_local_llm)


def _passage_style(ep,name,index,transformed):
    root=ep/'tts_text_classification'/name
    if not root.is_dir(): return ""
    matches=[]
    for path in root.glob(f'{index:04d}_*.json'):
        try:
            rec=json.loads(path.read_text(encoding='utf-8'))
            if rec.get('transformed_text')==transformed: matches.append(str(rec.get('style_override') or ''))
        except Exception: continue
    return next((x for x in matches if x),"")


def _add_passage_style(rows,style):
    if not style: return rows
    for row in rows:
        if not isinstance(row,dict): continue
        base=str(row.get('style_instruction') or row.get('style') or '')
        clauses=[]
        for raw in re.split(r'[;,]+',base+';'+str(style)):
            clause=' '.join(raw.split()).strip(' ,;')
            if clause and clause.casefold() not in {x.casefold() for x in clauses}:
                clauses.append(clause)
        merged=', '.join(clauses)[:180]
        row['style']=merged;row['style_instruction']=merged
    return rows


def transcript_segments(ep: Path):
    """Mirror run_episode._segments so planned and rendered scopes match."""
    files=[]
    for name in ("intro","outro"):
        path=ep/f"{name}_transcript.txt"
        if path.is_file() and path.read_text(encoding="utf-8").strip(): files.append((name,path))
    root=ep/"transitions"
    if root.is_dir():
        for path in sorted(root.glob("transition_*_transcript.txt")):
            if path.read_text(encoding="utf-8").strip():
                files.append((path.stem.removesuffix("_transcript"),path))
    for path in sorted(ep.glob("personal_thought*_transcript.txt")):
        if path.read_text(encoding="utf-8").strip():
            files.append((path.stem.removesuffix("_transcript"), path))
    for index in range(1,41):
        name=f"story_{index:02d}"
        body=ep/f"{name}_transcript.txt"
        if body.is_file(): files.append((name,body))
        comments=ep/f"{name}_comments_transcript.txt"
        if comments.is_file() and comments.read_text(encoding="utf-8").strip():
            files.append((f"{name}_comments",comments))
    for name,path in files:
        original=path.read_text(encoding="utf-8")
        repaired=original.replace("\\r\\n","\n").replace("\n","\n").replace("\r","\n")
        if repaired!=original:
            temp=path.with_suffix(path.suffix+".style-tmp")
            temp.write_text(repaired,encoding="utf-8",newline="")
            temp.replace(path)
        yield name,path

def paragraphs_for(ep, name, transcript, sound_plan, *, cache_only=False):
    raw=tsu.split_tts_paragraphs(transcript.read_text(encoding='utf-8'))
    m=re.match(r'^story_(\d+)$',name)
    strip=sdp.strip_set_for(sound_plan,int(m.group(1))) if m else set()
    result=[]
    for index,para in enumerate(raw,1):
        spoken,_=tsu.normalize_tts_text(para)
        if strip:
            spoken,_=sound_meta.strip_spans(spoken,strip)
            spoken,_=tsu.normalize_tts_text(spoken)
        spoken=spoken.strip()
        try:
            if cache_only:
                try:
                    transformed,style,_=_classify_text(ep,name,index,spoken,cache_only=True)
                except (ValueError, KeyError, TypeError):
                    # No usable receipt: treat the paragraph as neutrally
                    # classified rather than dead-ending the sound stage.
                    if not _fill_missing_enabled():
                        raise
                    transformed,style=spoken,"calm"
            else:
                transformed,style,_=_classify_text(ep,name,index,spoken)
        except (ValueError, KeyError, TypeError) as exc:
            raise ValueError(f"style manifest text classification failed for {name} paragraph {index}: {exc}") from exc
        result.append(transformed)
    return result

def _action_context(ep, name, index, paragraph):
    if not re.fullmatch(r'story_\d{2}(?:_comments)?', name):
        return ''
    path=ep/'voice_actions'/name/f'{index:04d}.json'
    if not path.is_file():
        return ''
    rec=json.loads(path.read_text(encoding='utf-8'))
    tagged=str(rec.get('tagged_text') or paragraph)
    actions=rec.get('voice_actions') or []
    names=[str(x.get('tag','')).strip().lower() for x in actions if isinstance(x,dict)]
    if len(names)!=len(actions) or any(tag not in planner.ACTION_ALLOWLIST for tag in names):
        raise ValueError(f'unapproved action in sidecar {path}')
    if rec.get('source_sha256') != __import__('hashlib').sha256(paragraph.encode()).hexdigest():
        # TTS normalization may change spacing/apostrophes after tagging. Keep a
        # tag only when stripping it preserves the exact word/punctuation stream.
        clean=re.sub(r'\(([^()]+)\)',lambda m:'' if m.group(1).strip().lower() in planner.ACTION_ALLOWLIST else m.group(0),tagged)
        token_rx=r"\w+(?:['’]\w+)*|[^\w\s]"
        if re.findall(token_rx,clean,flags=re.UNICODE)!=re.findall(token_rx,paragraph,flags=re.UNICODE):
            return ''
    cue_names=[m.group(1).strip().lower() for m in re.finditer(r'\(([^()]+)\)',tagged)
               if m.group(1).strip().lower() in planner.ACTION_ALLOWLIST]
    if sorted(names)!=sorted(cue_names):
        raise ValueError(f'action sidecar/tag mismatch: {path}')
    return tagged if actions else ''


def full_story_context(ep: Path, name: str, cfg: dict) -> str:
    """Return complete source-story context for paragraph planning/repair.

    A comments segment is grounded in its matching full story plus the complete
    comments transcript. No truncation or summary is used for this context.
    """
    match = re.fullmatch(r'(story_\d{2})(?:_comments)?', name)
    if not match:
        return str(cfg.get('story_title') or cfg.get('title') or '')
    story_name = match.group(1)
    parts = []
    for label, path in (
        ('FULL AUTHORITATIVE STORY', ep / f'{story_name}_transcript.txt'),
        ('FULL COMMENTS TRANSCRIPT', ep / f'{story_name}_comments_transcript.txt'),
    ):
        if path.is_file():
            text = path.read_text(encoding='utf-8').strip()
            if text:
                parts.append(f'{label}:\n{text}')
    if not parts:
        raise RuntimeError(f'full-story context is unavailable for {name}; refusing context-free style planning')
    return '\n\n'.join(parts)


def bounded_story_context(ep: Path, name: str, index: int, total: int,
                          episode_type: str, cfg: dict) -> str:
    """Keep ordinary style calls bounded; the exact source paragraph is already in the prompt.

    Full story text remains mandatory for targeted alignment repair only. Sending a
    40K-word story with every paragraph caused the 16K Gemma context to reprocess an
    oversized prompt and prevented the episode from advancing.
    """
    match = re.fullmatch(r'(story_\d{2})(?:_comments)?', name)
    title = str(cfg.get('story_title') or cfg.get('title') or '').strip()
    source = ''
    if match:
        path = ep / f'{match.group(1)}.json'
        if path.is_file():
            try:
                data = json.loads(path.read_text(encoding='utf-8'))
                title = str(data.get('title') or title).strip()
                source = str(data.get('source_url') or data.get('url') or '').strip()
            except Exception:
                pass
    kind = 'single full-length CreepyPasta story' if 'creepypasta' in episode_type.casefold() else episode_type
    fields = [f'Episode/story type: {kind}', f'Source title: {title or "not supplied"}',
              f'Segment position: paragraph {index} of {total} in source order.',
              'Assign delivery style only from the exact paragraph text supplied separately; preserve its wording and order.']
    if source:
        fields.append(f'Source URL: {source}')
    return '\n'.join(fields)


def _reconcile_actions(paragraph, action_context, rows):
    source=planner.split_sentences(paragraph)
    if not action_context:
        if any(row.get('action') for row in rows):
            raise ValueError('Gemma proposed physical action without an approved action sidecar')
        return rows
    rx=re.compile(r'\(([^()]+)\)')
    matches=[]
    for match in rx.finditer(action_context):
        tag=match.group(1).strip().lower()
        if tag in planner.ACTION_ALLOWLIST:
            matches.append((match.start(),tag))
    clean=rx.sub(lambda m:'' if m.group(1).strip().lower() in planner.ACTION_ALLOWLIST else m.group(0),action_context)
    def content_tokens(text):
        # Voice-action insertion may add whitespace around a removed marker.
        # Compare every word and punctuation token exactly, ignoring spacing only.
        return re.findall(r"\w+(?:['’]\w+)*|[^\w\s]", text, flags=re.UNICODE)
    if content_tokens(clean)!=content_tokens(paragraph):
        raise ValueError('voice-action sidecar changed source words or punctuation')
    word_rx=re.compile(r"\w+(?:['’]\w+)*",re.UNICODE)
    sentence_word_counts=[len(word_rx.findall(sentence)) for sentence in source]
    assigned={}
    for tagged_pos,tag in matches:
        clean_prefix=rx.sub(lambda m:'' if m.group(1).strip().lower() in planner.ACTION_ALLOWLIST else m.group(0),action_context[:tagged_pos])
        word_pos=len(word_rx.findall(clean_prefix))
        cumulative=0
        idx=None
        for i,count in enumerate(sentence_word_counts):
            if cumulative<=word_pos<cumulative+count:
                idx=i; break
            cumulative+=count
        if idx is None and word_pos==sum(sentence_word_counts):
            idx=len(source)-1 if source else None
        if idx is None or idx in assigned: raise ValueError('could not uniquely map approved action cue to a sentence')
        assigned[idx]=(tag,tagged_pos)
    for i,row in enumerate(rows):
        actual,tagged_pos=assigned.get(i,(None,None))
        if not actual:
            row["action"] = None
            row["action_timing"] = None
            row["action_instruction"] = None
            continue
        timing=planner.ACTION_DEFAULT_TIMING[actual]
        instruction=planner.ACTION_TO_INSTRUCTION[actual]
        tagged_pos=tagged_pos
        # Dialogue action markers placed inside quoted text are performed during the spoken line.
        before=action_context[:tagged_pos]
        double_open=max(before.rfind('"'),before.rfind('“'))
        double_close=max(before.rfind('”'),before.rfind('"',double_open + 1)) if double_open >= 0 else -1
        single_open=before.rfind('‘')
        single_close=before.rfind('’')
        if (double_open > double_close or single_open > single_close) and actual in {"coughs", "sighs", "gasps"}:
            timing="during"
            instruction="Speak the line while coughing." if actual == "coughs" else f"Perform {actual} while speaking the line."
        row["action"] = actual
        row["action_timing"] = timing
        row["action_instruction"] = instruction
    return rows


def _fill_missing_enabled() -> bool:
    """DRS_STYLE_FILL_MISSING=1: accept paragraphs that have no style receipt by
    filling them with a neutral 'calm' classification instead of aborting."""
    return os.environ.get("DRS_STYLE_FILL_MISSING", "").strip().lower() in {"1", "true", "yes", "on"}


def verify_manifest(ep: Path, *, strict_prompt_version: bool = True, manifest_path: Path | None = None) -> dict:
    path=manifest_path or ep/planner.STYLE_MANIFEST
    data=json.loads(path.read_text(encoding='utf-8'))
    if data.get('schema_version')!=planner.SCHEMA_VERSION or (strict_prompt_version and data.get('prompt_version')!=planner.PROMPT_VERSION):
        raise ValueError('style manifest schema/prompt version mismatch')
    plan=sdp.load_plan(ep)
    expected={}
    for name,transcript in transcript_segments(ep):
        for ix,para in enumerate(paragraphs_for(ep,name,transcript,plan,cache_only=True),1):
            if para:
                expected[(name,ix)]=para
    records=data.get('records') or []
    found={(r.get('segment'),int(r.get('paragraph_index',0))):r for r in records}
    if len(found)!=len(records):
        raise ValueError('style manifest contains duplicate paragraph keys')
    if set(expected)!=set(found):
        missing=sorted(set(expected)-set(found))
        if _fill_missing_enabled() and missing:
            # Joe's rule: never re-run the style classifier just to fill gaps -
            # fill any paragraph that has no receipt with a neutral 'calm'
            # classification (and keep every already-classified paragraph as-is)
            # so the sound stage can proceed instead of dead-ending.
            template=records[0] if records else {}
            for key in missing:
                para=expected[key]
                rec={"schema_version": data.get('schema_version'),
                     "prompt_version": data.get('prompt_version'),
                     "segment": key[0], "paragraph_index": key[1],
                     "paragraph_sha256": __import__('hashlib').sha256(para.encode()).hexdigest(),
                     "context_sha256": template.get('context_sha256'),
                     "episode_type": template.get('episode_type'),
                     "model": "default-fill-neutral",
                     "sentences": [{"index": i, "text": sent, "style": "calm",
                                    "style_instruction": "calm", "action": None,
                                    "action_timing": None, "action_instruction": None}
                                   for i, sent in enumerate(planner.split_sentences(para), 1)],
                     "merge_policy": template.get('merge_policy'),
                     "status": "default_fill"}
                records.append(rec); found[key]=rec
            data['records']=records
            path.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding='utf-8')
            print(f"[style] filled {len(missing)} unclassified paragraph(s) with neutral 'calm' "
                  f"(DRS_STYLE_FILL_MISSING=1); existing classifications untouched", flush=True)
        else:
            raise ValueError(f"style manifest coverage mismatch: missing={missing[:8]}, extra={sorted(set(found)-set(expected))[:8]}")
    total=0
    dirty=False
    for key,para in expected.items():
        rec=found[key]
        if rec.get('paragraph_sha256')!=__import__('hashlib').sha256(para.encode()).hexdigest():
            if not _fill_missing_enabled():
                raise ValueError(f"style manifest source hash mismatch: {key}")
            # Text drifted since this paragraph was classified. Joe's rule is no
            # restyling, so re-point the receipt at the current text with a
            # neutral classification instead of re-running the classifier.
            rec['paragraph_sha256']=__import__('hashlib').sha256(para.encode()).hexdigest()
            rec['sentences']=[{"index": i, "text": sent, "style": "calm",
                               "style_instruction": "calm", "action": None,
                               "action_timing": None, "action_instruction": None}
                              for i, sent in enumerate(planner.split_sentences(para), 1)]
            rec['status']='hash_refresh_neutral'
            dirty=True
            print(f"[style] {key}: paragraph text drifted; re-pointed receipt with neutral classification", flush=True)
        rows=rec.get('sentences') or []
        if [r.get('text') for r in rows]!=planner.split_sentences(para):
            raise ValueError(f"style manifest sentence alignment mismatch: {key}")
        normalized_rows=[]
        for index,row in enumerate(rows,1):
            action = None
            if row.get('action') is not None:
                action = {"tag":row.get('action'), "timing":row.get('action_timing'),
                          "instruction":row.get('action_instruction')}
            normalized_rows.append({"index":index,"text":row.get('text'),
                "style":row.get('style_instruction') or row.get('style'),"action":action})
        action_context=_action_context(ep,key[0],key[1],para)
        normalized_rows=planner.validate_plan(para,{"version":planner.SCHEMA_VERSION,"sentences":normalized_rows},action_context=action_context)
        _reconcile_actions(para,action_context,normalized_rows)
        total+=len(normalized_rows)
    if dirty:
        data['records']=records
        path.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding='utf-8')
        print("[style] persisted neutral re-points for drifted paragraphs", flush=True)
    return {'ok':True,'paragraph_count':len(found),'sentence_count':total,'manifest':str(path)}


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--episode',required=True)
    ap.add_argument('--force',action='store_true')
    ap.add_argument('--transactional',action='store_true',
                    help='replace the current manifest only after validating the complete candidate')
    ap.add_argument('--repair-segment')
    ap.add_argument('--repair-paragraph',type=int)
    a=ap.parse_args()
    if bool(a.repair_segment) != bool(a.repair_paragraph):
        ap.error('--repair-segment and --repair-paragraph must be supplied together')
    if a.repair_segment and (a.force or a.repair_paragraph < 1):
        ap.error('targeted repair requires a positive paragraph index and cannot be combined with --force')
    ep=Path(a.episode).resolve(); manifest_path=ep/planner.STYLE_MANIFEST
    if manifest_path.exists() and not a.force and not a.repair_segment:
        try:
            verdict=verify_manifest(ep, strict_prompt_version=True)
        except Exception as exc:
            print(f'[style] existing manifest is stale/incomplete; rebuilding only unmatched paragraphs: {exc}',flush=True)
        else:
            print(f'[style] reusing valid manifest: {manifest_path}; {verdict["sentence_count"]} sentence styles across {verdict["paragraph_count"]} paragraphs',flush=True)
            return 0
    cfg={}
    cp=ep/'narrative_config.json'
    if cp.exists():
        try: cfg=json.loads(cp.read_text(encoding='utf-8'))
        except Exception: pass
    marker={}
    try: marker=json.loads((ep/'episode_kind.json').read_text(encoding='utf-8'))
    except Exception: pass
    episode_type=str(cfg.get('episode_type') or cfg.get('episode_kind') or cfg.get('type') or cfg.get('theme') or marker.get('kind') or 'standard')
    from drs_llm_config import DRS_LLM_MODEL
    model=DRS_LLM_MODEL
    plan=sdp.load_plan(ep)
    cache={}
    if manifest_path.exists() and not a.force:
        try:
            old=json.loads(manifest_path.read_text(encoding='utf-8'))
            if old.get('schema_version')==planner.SCHEMA_VERSION and old.get('prompt_version')==planner.PROMPT_VERSION:
                for r in old.get('records',[]):
                    cache[(r.get('segment'),r.get('paragraph_index'),r.get('paragraph_sha256'),r.get('context_sha256'))]=r
        except Exception: pass
    records=[]
    # Higgs and Gemma stay loaded. This planner calls only the LLM; the episode
    # stage lock ensures TTS is not invoked until planning has completed.
    segments=list(transcript_segments(ep))
    if not segments: raise RuntimeError(f'no eligible DRS segment transcripts found in {ep}')
    if a.repair_segment:
        if not manifest_path.is_file():
            raise RuntimeError('targeted style repair requires an existing manifest; run normal style planning first')
        old_manifest=json.loads(manifest_path.read_text(encoding='utf-8'))
        if old_manifest.get('schema_version')!=planner.SCHEMA_VERSION:
            raise RuntimeError('targeted style repair refused: manifest schema is stale')
        target=next(((name,path) for name,path in segments
                     if name.casefold()==a.repair_segment.casefold()),None)
        if target is None:
            raise RuntimeError(f'targeted style repair segment not found: {a.repair_segment}')
        name,transcript=target
        paragraphs=paragraphs_for(ep,name,transcript,plan)
        ix=a.repair_paragraph
        if ix<1 or ix>len(paragraphs) or not paragraphs[ix-1]:
            raise RuntimeError(f'targeted style repair paragraph out of range: {name} paragraph {ix}')
        para=paragraphs[ix-1]
        action_context=_action_context(ep,name,ix,para)
        context=action_context or para
        rows=planner.generate_plan(para,segment=name,episode_type=episode_type,
            story_context=full_story_context(ep,name,cfg),
            action_context=action_context)
        rows=_add_passage_style(rows,_passage_style(ep,name,ix,para))
        rows=_reconcile_actions(para,action_context,rows)
        replacement=planner.build_manifest_record(segment=name,paragraph_index=ix,
            paragraph=para,rows=rows,paragraph_context=context,
            episode_type=episode_type,model=model)
        records=[];replaced=False
        for record in old_manifest.get('records',[]):
            if record.get('segment')==name and int(record.get('paragraph_index',0))==ix:
                records.append(replacement);replaced=True
            else:
                records.append(record)
        if not replaced:
            records.append(replacement)
        temp_path=manifest_path.with_name(f'.{manifest_path.name}.{os.getpid()}.repair.tmp')
        planner.save_manifest(temp_path,episode=ep.name,episode_type=episode_type,
            model=model,records=records)
        try:
            verdict=verify_manifest(ep, manifest_path=temp_path)
            os.replace(temp_path,manifest_path)
        finally:
            temp_path.unlink(missing_ok=True)
        print(f'[style] targeted self-repair verified: {name} paragraph {ix}; '
              f'{verdict["sentence_count"]} sentence styles across '
              f'{verdict["paragraph_count"]} paragraphs',flush=True)
        return 0
    for name,transcript in segments:
        paragraphs=paragraphs_for(ep,name,transcript,plan)
        for ix,para in enumerate(paragraphs,1):
            if not para:
                continue
            action_context=_action_context(ep,name,ix,para)
            story_context=bounded_story_context(ep,name,ix,len(paragraphs),episode_type,cfg)
            context=story_context + ("\n" + action_context if action_context else "")
            ph=__import__('hashlib').sha256(para.encode()).hexdigest()
            ch=__import__('hashlib').sha256(context.encode()).hexdigest()
            old=cache.get((name,ix,ph,ch))
            if old:
                old["sentences"]=_add_passage_style(_reconcile_actions(para,action_context,old.get("sentences") or []),_passage_style(ep,name,ix,para))
                records.append(old)
                if not a.transactional:
                    planner.save_manifest(manifest_path,episode=ep.name,episode_type=episode_type,model=model,records=records)
                print(f'[style] cached {name} paragraph {ix}',flush=True);continue
            print(f'[style] generating {name} paragraph {ix}/{len(paragraphs)}; '
                  f'bounded story context={len(story_context)} chars',flush=True)
            rows=planner.generate_plan(para,segment=name,episode_type=episode_type,
                story_context=story_context,
                action_context=action_context)
            rows=_add_passage_style(rows,_passage_style(ep,name,ix,para))
            rows=_reconcile_actions(para,action_context,rows)
            records.append(planner.build_manifest_record(segment=name,paragraph_index=ix,
                paragraph=para,rows=rows,paragraph_context=context,
                episode_type=episode_type,model=model))
            if not a.transactional:
                planner.save_manifest(manifest_path,episode=ep.name,episode_type=episode_type,model=model,records=records)
            print(f'[style] planned {name} paragraph {ix}: {len(rows)} sentences',flush=True)
    candidate=manifest_path.with_name(f'.{manifest_path.name}.{os.getpid()}.candidate')
    try:
        planner.save_manifest(candidate,episode=ep.name,episode_type=episode_type,model=model,records=records)
        verdict=verify_manifest(ep, manifest_path=candidate)
        os.replace(candidate,manifest_path)
    finally:
        candidate.unlink(missing_ok=True)
    print(f'[style] verified manifest: {manifest_path}; {verdict["sentence_count"]} sentence styles across {verdict["paragraph_count"]} paragraphs',flush=True)
    return 0
if __name__=='__main__':
    from drs_runtime import model_session
    with model_session("llm"):
        raise SystemExit(main())
