from pathlib import Path
from video_core.timeline import VisualCandidate
from video_core.audio_class import AudioClass
from video_core.voice import Clip
from video_core.motion_first import plan_shots, enhance_prompt, needs_enhancement


def clip(text,value: float=5):
    return Clip(text=text,path=Path('voice.wav'),duration_sec=value,words=len(text.split()),register='excited',seed=42)


def test_media_stays_sparse_and_never_fills_untopical_beats():
    clips=[clip('Linus Torvalds discusses Linux.'),clip('An unrelated chapter.'),clip('LinuxKit adds containers.'),clip('The closing argument.'),clip('The final sign off.')]
    media=[VisualCandidate(Path('linus.png'),role='person',alt='Linus Torvalds'),VisualCandidate(Path('linuxkit.mp4'),role='readme',alt='LinuxKit',is_video=True,duration_sec=3,audio=AudioClass(kind='speech', mean_db=-25, peak_db=-8, speech_seconds=2))]
    plan=plan_shots(clips,media)
    assert all(x['move_text'] and x['duration']>0 for x in plan)
    assert len([x for x in plan if x['inset']])==1
    assert next(x for x in plan if x['inset'])['inset'].path==Path('linus.png')
    assert not any(x['speech'] for x in plan)
    assert sum(x['duration'] for x in plan)==25


def test_speech_inset_is_a_separate_narration_gap():
    clips=[clip('An introduction.'),clip('LinuxKit adds containers.')]
    media=[VisualCandidate(Path('linuxkit.mp4'),role='readme',alt='LinuxKit',is_video=True,duration_sec=3,audio=AudioClass(kind='speech', mean_db=-25, peak_db=-8, speech_seconds=2))]
    plan=plan_shots(clips,media)
    assert len(plan)==3 and plan[1]['speech'] and plan[1]['narration'] is None
    assert plan[2]['narration'] is clips[1] and plan[2]['inset'] is None


def test_long_beats_hold_audio_once_and_preserve_duration():
    original=clip('Explaining the first step and why it mattered.',14.85)
    plan=plan_shots([original],[])
    assert len(plan)==3
    assert sum(round(x['duration']*1000) for x in plan)==round(original.duration_sec*1000)
    assert sum(x['narration'] is original for x in plan)==1
    assert all(x['inset'] is None for x in plan)


def test_repo_media_matches_spoken_tool_name_but_not_substrings():
    from video_core.motion_first import contains_mention
    assert contains_mention('Audio dot C P P is the tool.', 'audio.cpp')
    assert contains_mention('Audio dot C plus plus is the tool.', 'audio.cpp')
    assert not contains_mention('A bit of audio narration.', 'audio.cpp')
    assert not contains_mention('LinuxKits were discussed.', 'LinuxKit')


def test_exact_reference_edit_prompt_and_portrait_threshold():
    assert enhance_prompt=='clean this up and enhance so it\'s ready for a production video'
    assert needs_enhancement(1000,500)
    assert not needs_enhancement(720,1280)
    assert not needs_enhancement(1280,720)
