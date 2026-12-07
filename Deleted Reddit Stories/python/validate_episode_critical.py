"""Create/validate the non-negotiable Deleted Reddit Stories episode gate."""
import json, sys
from pathlib import Path

REQUIRED = ['tts_engine','tts_normalization','intro_is_first_segment','music_starts_at_intro','master_title_custom_rendered','title_cards_use_swoosh_not_typewriter','intro_four_keyword_blur_alignment','intro_effects_before_assembly','story_titles_custom_rendered','comments_in_timeline','outro','dialogue_fx_tail_timeline','sfx_story_action_foley','sfx_hit_points','final_decode']
LEGACY_REQUIRED = ['tts_engine','tts_normalization','intro_is_first_segment','music_starts_at_intro','story_titles_custom_rendered','comments_in_timeline','outro','dialogue_fx_tail_timeline','sfx_story_action_foley','sfx_hit_points','final_decode']

def ensure(episode: Path):
    episode.mkdir(parents=True, exist_ok=True)
    p = episode / 'critical_checklist.json'
    is_new_contract=(episode/'title_visual_contract.json').exists()
    required=REQUIRED if is_new_contract else LEGACY_REQUIRED
    if p.exists(): data = json.loads(p.read_text(encoding='utf-8'))
    else: data = {'schema_version': 1, 'episode': episode.name, 'critical': {k: False for k in required}, 'hard_critique': {}}
    data.setdefault('schema_version', 1); data.setdefault('episode', episode.name)
    data.setdefault('critical', {})
    for k in required: data['critical'].setdefault(k, False)
    data.setdefault('hard_critique', {})
    data['hard_critique'].setdefault('no_text_only_titles', False)
    data['hard_critique'].setdefault('comments_are_animated', False)
    if is_new_contract:
        for legacy in ("warning_title_retired","warning_music_starts_at_zero"):
            data["hard_critique"].pop(legacy,None)
        data['hard_critique'].setdefault('music_starts_at_intro', False)
    else:
        data["hard_critique"].pop("warning_title_retired",None)
        data["hard_critique"].pop("warning_music_starts_at_zero",None)
    data['hard_critique'].setdefault('effects_preserve_audio', False)
    data['hard_critique'].setdefault('outro_has_five_second_fade', False)
    p.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding='utf-8')
    return data

def validate(episode: Path):
    data = ensure(episode)
    failed = [k for k,v in data['critical'].items() if not v]
    failed += [k for k,v in data['hard_critique'].items() if not v]
    if failed:
        print('[FAIL] critical episode gate:', ', '.join(failed)); return 1
    print('[OK] critical episode gate passed:', episode); return 0

if __name__ == '__main__':
    if len(sys.argv) != 2: raise SystemExit('usage: validate_episode_critical.py <episode_dir>')
    raise SystemExit(validate(Path(sys.argv[1])))
