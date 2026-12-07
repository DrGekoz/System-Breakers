import json

from drs_episode_kind import is_original_drgekoz_episode


def write_json(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")


def test_reddit_episode_kind_overrides_stale_original_packaging_metadata(tmp_path):
    write_json(tmp_path / "episode_kind.json", {"kind": "reddit_stories_submitted"})
    write_json(tmp_path / "description_meta.json", {"source_mode": "original-drgekoz"})

    assert not is_original_drgekoz_episode(tmp_path)


def test_original_fiction_kind_is_authoritative(tmp_path):
    write_json(tmp_path / "episode_kind.json", {"kind": "original_fiction"})
    write_json(tmp_path / "description_meta.json", {"source_mode": "linked-real"})

    assert is_original_drgekoz_episode(tmp_path)


def test_legacy_episode_falls_back_to_source_mode(tmp_path):
    write_json(tmp_path / "description_meta.json", {"source_mode": "original-drgekoz"})

    assert is_original_drgekoz_episode(tmp_path)


def test_unknown_explicit_kind_does_not_fall_through_to_stale_metadata(tmp_path):
    write_json(tmp_path / "episode_kind.json", {"kind": "reddit_stories_submitted"})
    write_json(tmp_path / "description_meta.json", {"source_mode": "original-drgekoz"})

    assert is_original_drgekoz_episode(tmp_path) is False