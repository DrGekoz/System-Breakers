"""Focused integration tests for the REAL music analysis/episode planner."""
from __future__ import annotations
import json,shutil,sys,time,os
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import music_timeline_planner as music

SCRATCH=Path(r"C:/Users/josep/AppData/Local/hermes/cache/scratch")
ROOT=Path(__file__).resolve().parents[1]
ANALYSIS=ROOT/"cache"/"music"/"real_music_analysis.json"

def test_library_inventory():
    data=json.loads(ANALYSIS.read_text(encoding="utf-8"))
    tracks=data["tracks"]
    assert data["complete"] and len(tracks)==33
    assert [t["creation_order"] for t in tracks]==list(range(1,34))
    assert [t["pair_group"] for t in tracks]==[(i+1)//2 for i in range(1,34)]
    assert [t["pair_slot"] for t in tracks]==[1 if i%2 else 2 for i in range(1,34)]
    assert len({t["sha256"] for t in tracks})==33
    assert abs(min(t["duration_seconds"] for t in tracks)-90.0)<0.1
    assert 269.0<max(t["duration_seconds"] for t in tracks)<270.0
    assert len({t["filename"] for t in tracks})==33
    assert all(t["audiomuse"].get("windows") and t["audiomuse"].get("structure") for t in tracks)

def test_category_and_emotion_rules():
    fear,_=music._emotion("I heard an ominous knock and felt terrified, trapped, and afraid.")
    grief,_=music._emotion("She mourned the loss and cried because her friend had died.")
    empathy,_=music._emotion("The survivor was vulnerable, and neighbours comforted and supported her.")
    assert fear=="fear",fear
    assert grief=="grief",grief
    assert empathy=="empathy",empathy
    assert "prepared_piano" in music._file_tags({"filename":"Buried Key - sparse piano soundtrack.wav"})
    assert "cosmic" in music._file_tags({"filename":"Gravemouth cosmic horror.wav"})

def _make_fixture():
    SCRATCH.mkdir(parents=True,exist_ok=True)
    ep=SCRATCH/f"drs_music_fixture_{int(time.time()*1000)}"
    ep.mkdir(parents=True)
    audio=lambda name:str(ep/name)
    timeline=[
        {"kind":"synctoon_intro","duration":20.0,"audio":audio("intro.wav"),"video":"synctoon/intro.mp4"},
        {"kind":"story_title","story":1,"duration":10.0,"audio":audio("title_01.wav"),"video":"story_title_01.mp4"},
        {"kind":"story_card","story":1,"duration":40.0,"audio":audio("paragraph_01.wav"),"video":None},
        {"kind":"comments","story":1,"duration":35.0,"audio":audio("comments_01.wav"),"video":"synctoon/comments.mp4"},
        {"kind":"transition","duration":15.0,"audio":audio("transition_01.wav"),"video":"synctoon/transition_01.mp4"},
        {"kind":"story_title","story":2,"duration":10.0,"audio":audio("title_02.wav"),"video":"story_title_02.mp4"},
        {"kind":"story_card","story":2,"duration":55.0,"audio":audio("paragraph_02.wav"),"video":None},
        {"kind":"synctoon_outro","duration":15.0,"audio":audio("outro.wav"),"video":"synctoon/outro.mp4"},
    ]
    manifest={"episode":"music_fixture","timeline":timeline,"music":{"start_at_intro_zero":True}}
    (ep/"render_manifest.json").write_text(json.dumps(manifest,indent=2),encoding="utf-8")
    (ep/"tts_manifest.json").write_text(json.dumps({"parts":[
        {"kind":"story","story":1,"tts_path":audio("paragraph_01.wav"),"text":"I heard an ominous knock, felt terrified and trapped, and screamed for help."},
        {"kind":"story","story":2,"tts_path":audio("paragraph_02.wav"),"text":"He attacked the neighbour, then the survivor was supported and comforted."}],"comments":[]},indent=2),encoding="utf-8")
    (ep/"story_01.json").write_text(json.dumps({"title":"The Cold Room"}),encoding="utf-8")
    (ep/"story_02.json").write_text(json.dumps({"title":"What He Did Next"}),encoding="utf-8")
    (ep/"story_01_comments_transcript.txt").write_text("The survivor deserved support. People offered comfort and hoped she would feel safe.",encoding="utf-8")
    return ep,manifest

def test_episode_music_plan_and_audio():
    ep,manifest=_make_fixture()
    try:
        result=music.build_episode_music(ep,manifest,force=True)
        assert result["ok"] is True,result
        plan=json.loads((ep/"music_selection_plan.json").read_text(encoding="utf-8"))
        assert abs(plan["timeline_duration_seconds"]-200.0)<0.001
        assert plan["crossfade_seconds"]==5.0
        assert plan["analysis_complete"] is True
        assert len(plan["cues"])>=6
        intro=next(c for c in plan["cues"] if c["category"]=="intro")
        assert intro["creation_order"]==1 and intro["filename"].startswith("REAL INTRO")
        combo=[c for c in plan["cues"] if c["category"]=="comments_plus_transition"]
        assert len(combo)==1 and set(combo[0]["timeline_categories"])=={"comments","transition"}
        assert combo[0]["hold_seconds"]==50.0
        assert any(c["category"]=="story_title" and c["story"]==1 for c in plan["cues"])
        assert any(c["category"]=="story_title" and c["story"]==2 for c in plan["cues"])
        assert all(c["crossfade_in_seconds"]==5.0 for c in plan["cues"][1:])
        assert all(c["crossfade_out_seconds"]==5.0 for c in plan["cues"][:-1])
        assert all(c["source_start_seconds"]+c["source_clip_seconds"]<=c["source_duration_seconds"]+0.06 for c in plan["cues"])
        assert result["cue_count"]==len(plan["cues"])
        assert abs(result["actual_duration_seconds"]-200.0)<0.15
        reused=music.build_episode_music(ep,manifest,force=False)
        assert reused.get("reused") is not True,reused
        same_episode_resume=os.environ.get("DRS_MUSIC_ALLOW_VALID_RESUME")=="1"
        if same_episode_resume:
            reused=music.build_episode_music(ep,manifest,force=False)
            assert reused.get("reused") is True,reused
        assert music.validate_plan(ep,manifest)["ok"] is True
        from render_episode_chunked import _select_music_bed
        selected=_select_music_bed(ep)
        assert selected.resolve()==(ep/"music_timeline.m4a").resolve(),selected
    finally:
        shutil.rmtree(ep,ignore_errors=True)

if __name__=="__main__":
    test_library_inventory()
    test_category_and_emotion_rules()
    test_episode_music_plan_and_audio()
    print("3 REAL music tests passed; AudioMuse analysis and FFmpeg mix verified")
