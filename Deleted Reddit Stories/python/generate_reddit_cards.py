"""Adaptive Reddit card generator with safe wrapping and wall-of-text splitting."""
import argparse,json,re,time,math,hashlib,tempfile,os
from pathlib import Path
from PIL import Image,ImageDraw,ImageFont
ROOT=Path(r"F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories"); LOGO=ROOT/"cache/reddit-logo.png"
W,H=2560,1440; FONT="C:/Windows/Fonts/arial.ttf"; BOLD="C:/Windows/Fonts/arialbd.ttf"
LEFT,RIGHT=590,1970; MAX_BODY_CHARS=1050; MAX_GROUP_CHARS=1700

def clean(t):
    t=re.sub(r"\s*—\s*",", ",t or "")
    t=re.sub(r"\*([^*]+)\*",r"\1",t)
    return re.sub(r"\s+"," ",t).strip()

def paragraphise(text,max_chars=280):
    """Break a run-on block into Reddit-looking paragraphs.

    Source posts are often one wall with no blank lines, and a single TTS part
    can run to several hundred characters. Drawn as ONE paragraph the card either
    overflows or shrinks the font until the text fits, which looks nothing like
    the screenshot it is imitating. Group the text into paragraph-sized runs on
    sentence boundaries so a long block reads like a real post.

    Anything still oversized after that (a paragraph with no sentence-final
    punctuation at all) is forced onto word boundaries, so no card is ever a
    single unbroken wall.
    """
    text=re.sub(r"\s+"," ",str(text or "")).strip()
    if len(text)<=max_chars:
        return text
    sents=re.findall(r"[^.!?]+(?:[.!?]+[\"'\u2019)\]]*|$)",text)
    out=[];cur=""
    for s in sents:
        s=s.strip()
        if not s: continue
        if cur and len(cur)+1+len(s)>max_chars:
            out.append(cur);cur=s
        else:
            cur=(cur+" "+s).strip()
    if cur: out.append(cur)
    final=[]
    for p in out:
        # Hard case: no punctuation to break on, so split on words at 2x the
        # budget rather than emit one enormous paragraph.
        while len(p)>max_chars*2:
            cut=p.rfind(" ",0,max_chars*2)
            if cut<=0: break
            final.append(p[:cut].strip());p=p[cut:].strip()
        if p: final.append(p)
    return "\n\n".join(final) if final else text

def wrap(draw,text,font,maxw):
    out=[]; line=""
    for word in text.split():
        candidate=(line+" "+word).strip()
        if line and draw.textbbox((0,0),candidate,font=font)[2]>maxw:
            out.append(line); line=word
        else: line=candidate
    if line: out.append(line)
    return out

def paragraph_parts(parts):
    grouped={}
    for p in parts: grouped.setdefault(int(p.get("paragraph_index",0)),[]).append(p)
    blocks=[]
    for para in sorted(grouped):
        src=grouped[para]; chunks=[]; current=[]; chars=0
        for part in src:
            n=len(clean(part.get("text","")))
            if current and (chars+n>MAX_BODY_CHARS or len(current)>=5):
                chunks.append(current); current=[]; chars=0
            current.append(part); chars+=n
        if current: chunks.append(current)
        blocks.extend(chunks)
    groups=[]; current=[]; chars=0
    for block in blocks:
        n=sum(len(clean(x.get("text",""))) for x in block)
        if current and (chars+n>MAX_GROUP_CHARS or len(current)>=3):
            groups.append(current); current=[]; chars=0
        current.append(block); chars+=n
    if current: groups.append(current)
    return groups

def _write_card_progress(ep: Path, percent: float, detail: str) -> None:
    path=ep/"master_pipeline_progress.json"
    try: state=json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except Exception: state={}
    state.update({"episode":str(ep.resolve()),"stage":"prepare_cards","status":"running",
                  "percent":round(max(0.0,min(100.0,float(percent))),2),"detail":detail,"updated":time.time()})
    tmp_name=None
    try:
        with tempfile.NamedTemporaryFile(mode="w",encoding="utf-8",prefix=path.name+".",suffix=".tmp",
                                         dir=str(path.parent),delete=False) as handle:
            tmp_name=handle.name
            json.dump(state,handle,indent=2)
            handle.flush();os.fsync(handle.fileno())
        for attempt in range(8):
            try:
                os.replace(tmp_name,path);tmp_name=None;break
            except PermissionError:
                if attempt==7: raise
                time.sleep(0.05*(attempt+1))
    except OSError as exc:
        print(f"[PROGRESS] card progress file unavailable (continuing): {exc}",flush=True)
    finally:
        if tmp_name:
            try: Path(tmp_name).unlink(missing_ok=True)
            except OSError: pass
    print(f"[PROGRESS] {state['percent']:.2f}% prepare_cards: {detail}",flush=True)


def _load_story_metadata(ep: Path) -> dict[int, dict]:
    """Load only canonical story_NN.json files, not similarly named receipts.

    The broad story_*.json glob also matched story_NN_tts_normalization_receipt.json
    and replaced valid source metadata with a receipt that has no subreddit/icon.
    """
    rows = {}
    for path in ep.glob("story_*.json"):
        match = re.fullmatch(r"story_(\d+)\.json", path.name)
        if not match:
            continue
        rows[int(match.group(1))] = json.loads(path.read_text(encoding="utf-8"))
    return rows


def render(ep,mode):
    mp=ep/"tts_manifest.json"; m=json.loads(mp.read_text(encoding="utf-8"))
    stories=_load_story_metadata(ep)
    out=ep/"cards"; out.mkdir(exist_ok=True)
    for p in out.glob("story_*"):
        if p.is_dir():
            p.mkdir(exist_ok=True)
    gid=0
    rendered_count=0; reused_count=0
    story_work=[]
    for sn,story in sorted(stories.items()):
        items=[x for x in m["parts"] if int(x.get("story",0))==sn and x.get("kind")=="story"]
        story_groups=paragraph_parts(items)
        story_work.append((sn,story,items,story_groups))
    total_groups=sum(len(row[3]) for row in story_work)
    progress_stride=max(1,total_groups//50)
    _write_card_progress(ep,0.0,f"0/{total_groups} story-card groups")
    for sn,story,items,story_groups in story_work:
        story_out=out/f"story_{sn:02d}"; story_out.mkdir(exist_ok=True)
        for story_gid,group in enumerate(story_groups,1):
            gid+=1; first=(story_gid==1)
            text="\n\n".join(paragraphise(" ".join(clean(x.get("text","")) for x in block)) for block in group)
            path=story_out/f"group_{story_gid:04d}.png"
            receipt=path.with_suffix(path.suffix+".receipt.json")
            icon_path=Path(str(story.get("subreddit_icon_path") or ""))
            is_fandom = mode == "creepypasta-fandom-wiki"
            icon_sha=(hashlib.sha256(icon_path.read_bytes()).hexdigest()
                      if mode=="linked-real" and icon_path.is_file() else None)
            font_rows=[]
            for font_path in (FONT,BOLD):
                fp=Path(font_path); st=fp.stat()
                font_rows.append((str(fp),st.st_size,st.st_mtime_ns))
            cache_payload={"schema":1,"story":sn,"group":story_gid,"mode":mode,
                "text":text,"title":story.get("title",""),"author":story.get("author"),
                "subreddit":story.get("subreddit"),"age_label":story.get("age_label"),
                "icon_sha256":icon_sha,"fonts":font_rows,"dimensions":[W,H],
                "max_body_chars":MAX_BODY_CHARS,"max_group_chars":MAX_GROUP_CHARS}
            fingerprint=hashlib.sha256(json.dumps(cache_payload,sort_keys=True,ensure_ascii=False,
                separators=(",",":")).encode("utf-8")).hexdigest()
            cache_ok=False
            try:
                saved=json.loads(receipt.read_text(encoding="utf-8"))
                if path.is_file() and path.stat().st_size>1000 and saved.get("fingerprint")==fingerprint:
                    with Image.open(path) as cached:
                        cache_ok=cached.size==(W,H) and cached.mode in ("RGBA","LA")
            except (OSError,ValueError,TypeError):
                cache_ok=False
            if cache_ok:
                reused_count+=1
                for block in group:
                    for x in block: x["card_path"]=str(path); x["card_group"]=gid
                if gid%10==0 or gid==total_groups:
                    print(f"[CARDS] {gid}/{total_groups} groups ({reused_count} cache hits, {rendered_count} renders)",flush=True)
                if gid%progress_stride==0 or gid==total_groups:
                    _write_card_progress(ep,100.0*gid/max(1,total_groups),
                                         f"{gid}/{total_groups} groups ({reused_count} cache hits, {rendered_count} renders)")
                continue
            im=Image.new("RGBA",(W,H),(0,0,0,0)); d=ImageDraw.Draw(im)
            ft=ImageFont.truetype(BOLD,72); fm=ImageFont.truetype(BOLD,36); meta=ImageFont.truetype(FONT,34)
            titles=wrap(d,clean(story.get("title","")),ft,RIGHT-LEFT) if first else []
            size=64 if first else 52
            # Floor lowered from 22 to 14. A single TTS part can be far longer
            # than MAX_BODY_CHARS when a paragraph carries no sentence-final
            # punctuation, and no amount of group splitting can fix that - the
            # group is already one oversized part. A small-text card is always
            # better than failing the whole episode at the card stage.
            while size>14:
                f=ImageFont.truetype(FONT,size); lines=[]
                for para in text.split("\n\n"): lines += wrap(d,para,f,RIGHT-LEFT)+[""]
                lh=int(size*1.42); header=150+len(titles)*78+35 if first else 0
                if len(lines)*lh+header <= 1080: break
                size-=1
            if size<=14 and len(lines)*lh+header>1080:
                raise RuntimeError(f"card overflow story {sn}, group {gid}; splitting failed")
            body=len(lines)*lh; ph=min(1250,max(420,header+body+110)); top=(H-ph)//2
            # Keep the approved rounded Reddit text surface, but never draw an
            # outline around it.
            d.rounded_rectangle((500,top,2060,top+ph),radius=18,fill=(28,29,30,255))
            y=top+45
            if first:
                if mode == "generated-original":
                    d.text((LEFT,y+8),"Original story",font=fm,fill=(245,245,245,255))
                    d.text((LEFT,y+52),"u/Ads_Doctor_Melbourne",font=meta,fill=(220,225,232,255))
                    y+=125
                elif is_fandom:
                    d.text((LEFT,y+8),"CreepyPasta Wiki",font=fm,fill=(245,245,245,255))
                    y+=58
                    for line in titles:
                        d.text((LEFT,y),line,font=ft,fill=(242,242,242)); y+=78
                    y+=25
                else:
                    # Reddit mobile-style header
                    d.ellipse((LEFT,y+2,LEFT+90,y+92),fill=(42,42,42,255))
            if first and mode == "linked-real":
                # Heroicons-style arrow-left path supplied by the user:
                # M10.5 19.5 L3 12 L10.5 4.5 M3 12 H21
                # Reddit's filled arrow-back SVG path, scaled from its 20x20
                # viewBox and centered without stretching.
                sx=2.7; ox=LEFT+18; oy=y+18
                pts=[(17.5,9.1),(4.679,9.1),(10.166,3.638),(10.169,2.366),(8.897,2.363),(1.865,9.363),(1.865,10.638),(8.895,17.638),(10.168,17.635),(10.166,16.362),(4.679,10.9),(17.5,10.9)]
                d.polygon([(int(ox+x*sx),int(oy+yy*sx)) for x,yy in pts],fill=(245,245,245,255))
                icon=story.get("subreddit_icon_path")
                if not (icon and Path(icon).exists()):
                    raise RuntimeError(
                        f"subreddit icon missing for r/{story.get('subreddit')} "
                        f"(path {icon!r}); run: python python/cache_subreddit_icons.py")
                av=Image.open(icon).convert("RGBA").resize((86,86),Image.Resampling.LANCZOS)
                mask=Image.new("L",(86,86),0); ImageDraw.Draw(mask).ellipse((0,0,85,85),fill=255)
                im.paste(av,(LEFT+105,y+4),mask)
                subreddit=f"r/{story.get('subreddit','nosleep')}"; author=story.get('author') or '[deleted]'
                d.text((LEFT+215,y+8),subreddit,font=fm,fill=(245,245,245,255))
                subw=d.textbbox((0,0),subreddit,font=fm)[2]
                age=story.get("age_label","15h ago")
                agebox=d.textbbox((0,0),age,font=meta); linecy=y+8+(agebox[1]+agebox[3])/2
                doty=int(linecy-5); dotx=LEFT+215+subw+18
                d.ellipse((dotx,doty,dotx+10,doty+10),fill=(170,174,180,255)); d.text((dotx+25,y+8),age,font=meta,fill=(170,174,180,255))
                d.text((LEFT+215,y+52),author,font=meta,fill=(220,225,232,255))
                # Compact Reddit overflow menu: 12px dots, 6px gaps, with
                # generous right padding inside the rounded card.
                for dx in (1970,1988,2006): d.ellipse((dx,y+35,dx+12,y+47),fill=(235,235,235,255))
                y+=125
                for line in titles: d.text((LEFT,y),line,font=ft,fill=(242,242,242)); y+=78
                y+=25
            elif first and is_fandom:
                pass  # Keep the Fandom source/title header position above.
            else: y=top+(ph-body)//2
            for line in lines: d.text((LEFT,y),line,font=f,fill=(215,220,228)); y+=lh
            im.save(path)
            receipt.write_text(json.dumps({"schema":1,"fingerprint":fingerprint,
                "width":W,"height":H,"mode":"RGBA"},indent=2),encoding="utf-8")
            rendered_count+=1
            for block in group:
                for x in block: x["card_path"]=str(path); x["card_group"]=gid
            if gid%10==0 or gid==total_groups:
                print(f"[CARDS] {gid}/{total_groups} groups ({reused_count} cache hits, {rendered_count} renders)",flush=True)
            if gid%progress_stride==0 or gid==total_groups:
                _write_card_progress(ep,100.0*gid/max(1,total_groups),
                                     f"{gid}/{total_groups} groups ({reused_count} cache hits, {rendered_count} renders)")
    # Fail closed: every story part must point to an existing story-local card.
    for part in m["parts"]:
        if part.get("kind") != "story":
            continue
        cp=Path(part.get("card_path",""))
        expected=f"story_{int(part['story']):02d}"
        if not cp.exists() or cp.parent.name != expected:
            raise RuntimeError(f"invalid story-local card mapping: {part.get('card_path')}")
        with Image.open(cp) as check:
            if check.size != (W,H) or check.mode not in ("RGBA","LA"):
                raise RuntimeError(f"invalid card format: {cp}")
    mp.write_text(json.dumps(m,indent=2,ensure_ascii=False),encoding="utf-8")
    print("[CARD QA] story folders, dimensions, alpha, and timing mappings verified")
    print("[CARDS]",len(m["parts"]),"groups",gid,mode)
    _write_card_progress(ep,100.0,f"story card QA passed: {gid} groups")

if __name__=="__main__":
    a=argparse.ArgumentParser(); a.add_argument("episode_dir"); a.add_argument("--source-mode",required=True); x=a.parse_args(); render(Path(x.episode_dir),x.source_mode)
