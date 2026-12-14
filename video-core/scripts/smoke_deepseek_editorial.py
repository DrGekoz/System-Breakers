from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from video_core.episode import EpisodeRunner, Episode
from video_core.shows import SHOWS
from video_core.llm import LLM
import json

OUT = Path('previews/motion_review_20261203_223109').resolve() / 'deepseek-editorial'
OUT.mkdir(exist_ok=True)
SOURCES = {
    'radio': [{'title':'Linux history','url':'https://en.wikipedia.org/wiki/History_of_Linux','summary':'Linus Torvalds started Linux as a personal project in 1991. It grew into a collaboratively developed kernel used in a wide variety of systems.'}],
    'sauce': [{'title':'audio.cpp','url':'https://github.com/0xShug0/audio.cpp','summary':'A C++ inference project for audio models. Its README documents native inference and model support, including text-to-speech.'}],
    'iceberg': [{'title':'Opus','url':'https://opus-codec.org/','tier':1,'summary':'Opus is an open audio codec for interactive speech and music over the internet.'},{'title':'Codec2','url':'https://github.com/drowe67/codec2','tier':3,'summary':'Codec2 is a low-bit-rate speech codec designed for communications, including use over radio. It models speech so it can send fewer bits.'}],
}

def run(show):
    p=OUT/show; p.mkdir(exist_ok=True)
    r=EpisodeRunner.__new__(EpisodeRunner)
    r.spec=SHOWS[show]; r.target_minutes=.9; r.llm=LLM()
    r.ep=Episode(show=show,number=0,slug='editorial-smoke',root=p)
    r.ep.entries=SOURCES[show]
    r.write_script()
    result=json.loads((p/'editorial-receipt.json').read_text())
    assert result['model']=='deepseek-v4.1-flash',result
    print(show,result,flush=True)
    return result

with ThreadPoolExecutor(max_workers=3) as pool:
    results=dict(zip(SOURCES,pool.map(run,SOURCES)))
(OUT/'all.json').write_text(json.dumps(results,indent=2))
