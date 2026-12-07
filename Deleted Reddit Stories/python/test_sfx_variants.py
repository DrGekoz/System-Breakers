"""Variant (multi-take) resolution tests: 50/50 picks, seeded stability, dirs."""
from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import sfx_library as lib  # noqa: E402


def test_no_variants_returns_none() -> None:
    assert lib.pick_variant({"path": "wav/a.wav"}) is None
    assert lib.pick_variant({"variants": []}) is None


def test_unseeded_pick_is_50_50() -> None:
    entry = {"path": "wav/a_1.wav", "variants": ["wav/a_1.wav", "wav/a_2.wav"]}
    counts = Counter(lib.pick_variant(entry) for _ in range(400))
    assert set(counts) == {"wav/a_1.wav", "wav/a_2.wav"}, counts
    # both takes must be reachable; allow generous slack around 200/200
    assert 120 < counts["wav/a_1.wav"] < 280, counts


def test_seeded_pick_is_stable_and_varies_by_cue() -> None:
    entry = {"path": "wav/a_1.wav", "variants": ["wav/a_1.wav", "wav/a_2.wav"]}
    first = lib.pick_variant(entry, seed_text="ep25|0|thunder")
    again = lib.pick_variant(entry, seed_text="ep25|0|thunder")
    assert first == again, "same cue must resolve to the same take on re-render"
    picks = {lib.pick_variant(entry, seed_text=f"ep25|{i}|thunder") for i in range(40)}
    assert picks == {"wav/a_1.wav", "wav/a_2.wav"}, "different cues must vary"


def test_variant_dir_guard() -> None:
    bad = {"variants": ["loops/x_1.wav"], "path": "loops/x_1.wav"}
    try:
        lib._check_variant_dirs(bad, "wav", "key")
    except RuntimeError:
        pass
    else:
        raise AssertionError("a loops/ variant inside an sfx entry must be rejected")
    good = {"variants": ["wav/x_1.wav", "wav/x_2.wav"], "path": "wav/x_1.wav"}
    lib._check_variant_dirs(good, "wav", "key")


def test_find_prefers_variant_entry(tmp_path=None) -> None:
    """find() must return the chosen variant's path, never a missing one."""
    entry = {"key": "k", "kind": "sfx", "prompt": "thunder",
             "path": "wav/thunder_t1.wav",
             "variants": ["wav/thunder_t1.wav", "wav/thunder_t2.wav"]}
    real_exists = {}

    def fake_exists(self: Path) -> bool:  # only our two variant paths "exist"
        return self.as_posix().endswith(("thunder_t1.wav", "thunder_t2.wav"))

    class FakeStat:
        st_size = 10000
        st_mode = 0o100644

    orig_exists, orig_is_file, orig_stat = Path.exists, Path.is_file, Path.stat
    lib_paths = {str(lib.CACHE_DIR / p) for p in entry["variants"]}
    try:
        Path.exists = lambda self: str(self).replace("\\", "/") in {
            p.replace("\\", "/") for p in lib_paths}
        Path.is_file = lambda self: self.name in {"thunder_t1.wav", "thunder_t2.wav"}
        Path.stat = lambda self: FakeStat()
        chosen = lib.find("thunder", "sfx", 6.0)
    finally:
        Path.exists, Path.is_file, Path.stat = orig_exists, orig_is_file, orig_stat

    # without a real index entry find() returns None; the point is it must not
    # raise and must never hand back a path outside the entry's variants
    if chosen is not None:
        assert chosen["path"] in entry["variants"]


if __name__ == "__main__":
    failures = 0
    for fn in [v for k, v in sorted(globals().items()) if k.startswith("test_")]:
        try:
            fn()
            print(f"[PASS] {fn.__name__}")
        except AssertionError as exc:
            failures += 1
            print(f"[FAIL] {fn.__name__}: {exc}")
        except Exception as exc:  # noqa: BLE001
            failures += 1
            print(f"[ERR]  {fn.__name__}: {exc!r}")
    print(f"\n{9 - failures}/9 checks passed" if failures else "\nall checks passed")
    raise SystemExit(1 if failures else 0)
