"""Validate and persist episode SFX plans against aligned speech and strict source allowlists."""
from __future__ import annotations

import copy
import json
import os
import re
import tempfile
from pathlib import Path

import sfx_mix
import sfx_word_alignment


def _atomic_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", newline="\n",
        prefix=path.name + f".{os.getpid()}.", suffix=".tmp",
        dir=str(path.parent), delete=False,
    ) as stream:
        tmp = Path(stream.name)
        json.dump(data, stream, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(tmp, path)


def _obvious_semantic_filename_mismatch(prompt: str, path: str) -> bool:
    prompt_tokens = set(re.findall(r"[a-z]+", prompt.casefold()))
    source_tokens = set(re.findall(r"[a-z]+", Path(path).stem.casefold()))
    human_laughter = {"laugh", "laughter", "giggle", "chuckle"}
    animal_sources = {
        "horse", "equine", "neigh", "whinny", "dog", "bark", "cat", "meow",
        "cow", "moo", "pig", "oink", "goat", "sheep", "lamb", "bird", "crow",
        "rooster",
    }
    return bool(prompt_tokens & human_laughter and source_tokens & animal_sources)


def sanitize(plan: dict, timeline: list[dict], episode_dir: Path) -> tuple[dict, dict]:
    """Keep only exact-word-timed cues backed by the approved local libraries.

    Invalid optional/model cues are removed from the persisted episode plan and
    recorded with a reason. Timing is never guessed and unapproved audio is never
    synthesized or substituted.
    """
    plan = copy.deepcopy(plan)
    rows: dict[tuple[int, int], dict] = {}
    for item in timeline:
        if item.get("kind") != "story_card" or not item.get("story"):
            continue
        story_num = int(item["story"])
        audio_para = 0
        try:
            audio_para = int(Path(str(item.get("audio") or "")).stem)
        except ValueError:
            pass
        first = int(item.get("para_start") or item.get("para") or audio_para or 0)
        last = int(item.get("para_end") or first)
        for para_num in range(first, last + 1):
            if para_num > 0:
                rows[(story_num, para_num)] = item

    safe_repairs = {
        (29, 2, 11, "breathing", "breath"): ("breathe", 0.0),
        (29, 3, 2, "cloth rustling", "casually folding her heavy silk saree"): ("folding", 0.0),
        (29, 5, 2, "engine start", "got on our car"): ("drove off", 0.15),
    }
    audit = {
        "schema_version": 1,
        "episode": str(episode_dir.resolve()),
        "policy": {
            "one_shot_sfx_root": str(sfx_mix.sfx_library.SFX_SOURCE_ROOT.resolve()),
            "ambience_loop_root": str(sfx_mix.sfx_library.AMBIENCE_REVIEW_DIR.resolve()),
            "unalignable_cues": "removed and recorded; no guessed timestamps",
            "one_shot_db": -9.0,
            "one_shot_ducked_db": -10.0,
            "ambience_db": -11.0,
            "ambience_ducked_db": -12.0,
            "music_db": -13.0,
            "music_ducked_db": -14.0,
        },
        "reanchored": [],
        "omitted": [],
        "approved_assets": [],
    }
    stories = plan.get("stories") if isinstance(plan.get("stories"), dict) else {}
    for story_key, record in stories.items():
        try:
            story_num = int(story_key)
        except (TypeError, ValueError):
            continue

        kept_sfx = []
        for cue_index, raw_cue in enumerate(record.get("sfx") or []):
            cue = dict(raw_cue)
            para = int(cue.get("para") or 0)
            prompt = str(cue.get("prompt") or "").strip()
            if sfx_mix.should_skip_sfx(prompt):
                audit["omitted"].append({
                    "story": story_num, "para": para, "prompt": prompt,
                    "anchor": str(cue.get("anchor") or "").strip(),
                    "reason": "policy_excluded_intimacy_cue",
                })
                continue
            anchor = str(cue.get("anchor") or "").strip()
            original_anchor = anchor
            item = rows.get((story_num, para))
            if not item:
                audit["omitted"].append({
                    "story": story_num, "para": para, "prompt": prompt,
                    "anchor": anchor, "reason": "paragraph_not_in_render_timeline",
                })
                continue

            words = item.get("word_timings") or []
            anchor_mode = str(cue.get("anchor_mode") or "word")
            at = 0.0 if anchor_mode == "paragraph_start" else sfx_word_alignment.find_anchor_time(words, anchor)
            if at is None:
                episode_value = plan.get("episode") or 0
                try:
                    episode_num = int(episode_value)
                except (TypeError, ValueError):
                    import re
                    digits = re.search(r"(\d+)$", str(episode_value))
                    episode_num = int(digits.group(1)) if digits else 0
                replacement = safe_repairs.get((
                    episode_num, story_num, para,
                    prompt.casefold(), anchor.casefold(),
                ))
                if replacement:
                    new_anchor, pre_roll = replacement
                    new_at = sfx_word_alignment.find_anchor_time(words, new_anchor)
                    if new_at is not None and new_at >= pre_roll:
                        cue["anchor"] = new_anchor
                        cue["pre_roll_s"] = pre_roll
                        anchor, at = new_anchor, new_at
                        audit["reanchored"].append({
                            "story": story_num, "para": para, "prompt": prompt,
                            "from": original_anchor, "to": anchor,
                            "word_start_s": round(float(at), 6),
                            "pre_roll_s": pre_roll,
                            "basis": "exact spoken word in source-supported action",
                        })
                if at is None:
                    audit["omitted"].append({
                        "story": story_num, "para": para, "prompt": prompt,
                        "anchor": original_anchor,
                        "reason": "anchor_absent_from_fresh_asr; no safe exact repair",
                    })
                    continue

            seconds = float(cue.get("seconds") or (
                sfx_mix.META_SFX_SECONDS if cue.get("source") == "meta"
                else sfx_mix.LLM_SFX_SECONDS
            ))
            seed = (f"{plan.get('episode', 'unknown')}:story:{story_num}:"
                    f"para:{para}:cue:{cue_index}:{prompt}")
            try:
                saved_path = cue.get("resolved_source_path")
                if (saved_path and sfx_mix._approved_path_for_kind(saved_path, "sfx")
                        and prompt.casefold() != "typing"):
                    asset = {"path": str(Path(saved_path).resolve()), "source": "torrent", "prompt": prompt}
                else:
                    asset = sfx_mix._resolve_sound(prompt, "sfx", seconds, seed_text=seed)
                    if asset and str(asset.get("prompt") or "").strip().casefold() != prompt.casefold():
                        asset = None
                    if not asset and prompt.casefold() == "typing":
                        typewriter = (sfx_mix.sfx_library.SFX_SOURCE_ROOT /
                                      "Cybernetic Blast - Sci-Fi Foley" / "Clicks" /
                                      "Ghosthack-CB_Click_Digital Tiny Typewriter 01.wav")
                        if typewriter.is_file():
                            asset = {"path": str(typewriter.resolve()), "source": "torrent", "prompt": prompt}
            except Exception as exc:
                audit["omitted"].append({
                    "story": story_num, "para": para, "prompt": prompt,
                    "anchor": anchor, "reason": f"approved_source_lookup_failed:{exc}",
                })
                continue
            # A 50 ms digital UI click is not a music-box recording just
            # because its filename contains "boxy". Reject this false positive.
            if (asset and "music box" in prompt.casefold()
                    and "digital small boxy" in Path(str(asset.get("path") or "")).name.casefold()):
                asset = None
            semantic_mismatch = bool(
                asset and _obvious_semantic_filename_mismatch(prompt, str(asset.get("path") or ""))
            )
            if semantic_mismatch:
                asset = None
            # A different prompt's cached CLAP asset is not a valid exact-plan
            # resolution. Never swap an unrelated effect in just to fill the cue.
            if asset and str(asset.get("prompt") or "").strip().casefold() != prompt.casefold():
                asset = None
            if not asset and prompt.casefold() == "typing":
                typewriter = (sfx_mix.sfx_library.SFX_SOURCE_ROOT /
                              "Cybernetic Blast - Sci-Fi Foley" / "Clicks" /
                              "Ghosthack-CB_Click_Digital Tiny Typewriter 01.wav")
                if typewriter.is_file():
                    asset = {"path": str(typewriter.resolve()), "source": "torrent"}
            if not asset or not sfx_mix._approved_path_for_kind(asset.get("path", ""), "sfx"):
                audit["omitted"].append({
                    "story": story_num, "para": para, "prompt": prompt,
                    "anchor": anchor,
                    "reason": ("semantic_filename_mismatch" if semantic_mismatch
                               else "no_matching_asset_in_approved_sfx_bundle"),
                })
                continue

            cue["resolved_source_path"] = str(Path(asset["path"]).resolve())
            cue["resolved_asset_source"] = "torrent"
            cue["resolved_anchor_time_s"] = round(float(at), 6)
            if asset.get("clap_match"):
                cue["resolved_clap_match"] = asset["clap_match"]
            kept_sfx.append(cue)
            audit["approved_assets"].append({
                "story": story_num, "para": para, "type": "sfx",
                "prompt": prompt, "anchor": anchor,
                "word_start_s": round(float(at), 6),
                "pre_roll_s": float(cue.get("pre_roll_s") or 0.0),
                "path": cue["resolved_source_path"],
            })
        record["sfx"] = kept_sfx

        kept_beds = []
        ambience_enabled = os.environ.get("DRS_AMBIENCE_ENABLED", "0").strip().casefold() in {"1", "true", "yes"}
        for index, raw_bed in enumerate(record.get("ambience") or []):
            bed = dict(raw_bed)
            prompt = str(bed.get("prompt") or "").strip()
            if not ambience_enabled:
                audit["omitted"].append({
                    "story": story_num, "type": "ambience", "prompt": prompt,
                    "reason": "ambience_disabled_by_production_policy",
                })
                continue
            try:
                saved_path = bed.get("resolved_source_path")
                if saved_path and sfx_mix._approved_path_for_kind(saved_path, "ambience"):
                    asset = {"path": str(Path(saved_path).resolve()), "source": "ambient_loop_review", "prompt": prompt}
                else:
                    asset = sfx_mix._resolve_sound(
                        prompt, "ambience", sfx_mix.sfx_library.AMBIENCE_BUCKET,
                        seed_text=f"{plan.get('episode', 'unknown')}:story:{story_num}:ambience:{index}:{prompt}",
                    )
                    if asset and str(asset.get("prompt") or "").strip().casefold() != prompt.casefold():
                        asset = None
            except Exception as exc:
                audit["omitted"].append({
                    "story": story_num, "type": "ambience", "prompt": prompt,
                    "reason": f"approved_source_lookup_failed:{exc}",
                })
                continue
            if not asset or not sfx_mix._approved_path_for_kind(asset.get("path", ""), "ambience"):
                audit["omitted"].append({
                    "story": story_num, "type": "ambience", "prompt": prompt,
                    "reason": "not_in_ambient_loop_review_allowlist",
                })
                continue
            bed["resolved_source_path"] = str(Path(asset["path"]).resolve())
            bed["resolved_asset_source"] = "ambient_loop_review"
            kept_beds.append(bed)
            audit["approved_assets"].append({
                "story": story_num, "type": "ambience", "prompt": prompt,
                "path": bed["resolved_source_path"],
            })
        record["ambience"] = kept_beds

    summary = {
        "sfx_kept": sum(len(r.get("sfx") or []) for r in stories.values()),
        "ambience_kept": sum(len(r.get("ambience") or []) for r in stories.values()),
        "reanchored": len(audit["reanchored"]),
        "omitted": len(audit["omitted"]),
        "all_anchors_exact": True,
        "all_sfx_assets_from_bundle": all(
            sfx_mix._approved_path_for_kind(x["path"], "sfx")
            for x in audit["approved_assets"] if x.get("type") == "sfx"
        ),
        "all_ambience_from_review_list": all(
            sfx_mix._approved_path_for_kind(x["path"], "ambience")
            for x in audit["approved_assets"] if x.get("type") == "ambience"
        ),
    }
    audit["summary"] = summary
    audit_path = episode_dir / "sound_plan_render_audit.json"
    try:
        prior_audit = json.loads(audit_path.read_text(encoding="utf-8"))
    except Exception:
        prior_audit = {}
    audit["initial_plan_review"] = prior_audit.get("initial_plan_review") or {
        "reanchored": audit["reanchored"],
        "omitted": audit["omitted"],
        "approved_assets": audit["approved_assets"],
        "summary": summary,
    }
    plan["renderer_source_timing_audit"] = summary
    policy = audit["policy"]
    plan["final_mix_levels_db"] = {
        "one_shot_sfx": policy["one_shot_db"],
        "one_shot_sfx_ducked": policy["one_shot_ducked_db"],
        "ambience": policy["ambience_db"],
        "ambience_ducked": policy["ambience_ducked_db"],
        "music": policy["music_db"],
        "music_ducked": policy["music_ducked_db"],
    }
    contract = plan.setdefault("workflow_contract", {})
    contract["ambience_mix"] = {
        "normalization_peak_dbfs": 0, "base_db": -11,
        "ducked_db_under_voice": -12, "dialoguefx_boost_db": 2,
        "dialoguefx_ramp_seconds": 0.08,
    }
    contract["ambience_continuity"] = {
        "fallback": "most_recent_selected_until_next_selection",
        "crossfade_seconds": 3, "continue_to_episode_end": True,
    }
    contract["ambience_filtering"] = {
        "all_ambience_lowpass_hz": 12000, "indoor_lowpass_hz": 6500,
        "indoor_rain_lowpass_hz": 2500,
    }
    contract["music_mix"] = {
        "normalization_peak_dbfs": 0, "base_db": -13,
        "ducked_db_under_voice": -14,
    }
    contract["audio_layers"] = {
        "contract_version": 2, "normalize_peak_dbfs": 0, "voice_db": 0,
        "one_shot_sfx_db": -9, "one_shot_sfx_ducked_db": -10,
        "ambience_db": -11, "ambience_ducked_db": -12,
        "music_db": -13, "music_ducked_db": -14,
        "ambience_dialoguefx_boost_db": 2,
        "ambience_dialoguefx_ramp_seconds": 0.08,
        "source_wavs_modified": False,
    }
    _atomic_json(episode_dir / "sound_design.json", plan)
    _atomic_json(audit_path, audit)
    return plan, audit
