from pathlib import Path
from video_core.captions import stamp, write_captions
from video_core.timeline import Shot, Timeline
from video_core.voice import Clip


def test_caption_spans_visual_splits_and_skips_source_speech(tmp_path):
    c=Clip('First line.',Path('a.wav'),8.0,2,'excited',42)
    b=Clip('Second line.',Path('b.wav'),1.0,2,'excited',42)
    tl=Timeline([
        Shot(0,'narration',4,Path('move.mp4'),narration=c),
        Shot(1,'narration',4,Path('move.mp4'),_start=4),
        Shot(2,'speech',2,Path('pip.mp4'),_start=8),
        Shot(3,'narration',1,Path('move.mp4'),narration=b,_start=10),
    ])
    p=write_captions(tl,tmp_path/'captions.srt')
    assert p.read_text()==('1\n00:00:00,000 --> 00:00:08,000\nFirst line.\n\n'
                           '2\n00:00:10,000 --> 00:00:11,000\nSecond line.\n')
    assert stamp(67.017)=='00:01:07,017'
