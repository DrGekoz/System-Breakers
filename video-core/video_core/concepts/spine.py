"""Locked spines: the graphic a show repeats so a recurring idea stays recognisable.

A spine is geometry that does not move between shots. The Sauce's is a five-band tool stack: any
tool the episode talks about belongs to one band, and that band is the only thing that lights up.
Because the bands are fixed, the same tool always appears in the same place, and a shot whose
geometry drifts is a build failure rather than a slightly different picture.
"""
from __future__ import annotations

import re

#: The Sauce's stack, top to bottom. The order is the argument the show makes: what you install
#: sits at the top, what it depends on sits underneath.
SAUCE_BANDS = (
    ("interface", "Interface", "what you touch"),
    ("wrapper", "Wrapper", "what someone added"),
    ("framework", "Framework", "what it is built on"),
    ("runtime", "Runtime", "what actually runs"),
    ("ecosystem", "Ecosystem", "what keeps it alive"),
)

#: Fixed geometry. Every Sauce shot uses these numbers, and the lock check enforces them.
BAND_HEIGHT = 84
BAND_GAP = 12
BAND_X = 40
BAND_WIDTH = 1320
BAND_TOP = 30


def band_top(index: int) -> int:
    return BAND_TOP + index * (BAND_HEIGHT + BAND_GAP)


def band_for(role_hint: str) -> int:
    """Index of the band a tool belongs to, from the word the script used for its role."""
    hint = (role_hint or "").strip().lower()
    if not hint:
        return 2
    for index, (key, name, what) in enumerate(SAUCE_BANDS):
        if hint in (key, name.lower()) or key in hint or name.lower() in hint:
            return index
    keyword_bands = {
        0: ("ui", "interface", "editor", "app", "front end", "frontend", "cli", "terminal"),
        1: ("plugin", "extension", "wrapper", "addon", "add-on", "integration", "skin"),
        2: ("framework", "library", "sdk", "package", "toolkit"),
        3: ("runtime", "engine", "vm", "interpreter", "kernel", "server", "os"),
        4: ("ecosystem", "community", "registry", "marketplace", "funding", "company"),
    }
    for index, words in keyword_bands.items():
        if any(word in hint for word in words):
            return index
    return 2


def stack(lit: int, labels: dict[int, str] | None = None) -> str:
    """The tool stack with exactly one band lit. `labels` names the tool in a band, if known."""
    labels = labels or {}
    rows = []
    for index, (key, name, what) in enumerate(SAUCE_BANDS):
        is_lit = index == lit
        top = band_top(index)
        fill = "rgba(246,173,85,0.16)" if is_lit else "rgba(11,19,29,0.92)"
        border = "#f6ad55" if is_lit else "#2e465d"
        ink = "#f6ad55" if is_lit else "#a8b9ce"
        label = labels.get(index) or what
        rows.append(
            f'<div class="band" data-band="{key}" style="position:absolute;left:{BAND_X}px;'
            f'top:{top}px;width:{BAND_WIDTH}px;height:{BAND_HEIGHT}px;background:{fill};'
            f'border:2px solid {border};display:flex;align-items:center;justify-content:space-between;'
            f'padding:0 24px">'
            f'<span style="color:{ink};font-size:30px;letter-spacing:.08em;text-transform:uppercase">'
            f'{name}</span>'
            f'<span style="color:{ink};font-size:26px">{label}</span></div>')
    return f'<div class="spine" data-lit="{SAUCE_BANDS[lit][0]}">' + "".join(rows) + "</div>"


_BAND_RE = re.compile(
    r'data-band="(?P<key>[a-z]+)"[^>]*top:(?P<top>-?\d+)px[^>]*height:(?P<height>\d+)px')


def assert_locked(html: str) -> None:
    """Verify a spined shot still uses the locked geometry.

    A drift of a few pixels between shots is exactly what makes a repeated graphic look wrong, so
    this is a hard failure, not a warning.
    """
    found = _BAND_RE.findall(html)
    if len(found) != len(SAUCE_BANDS):
        raise ValueError(f"spine has {len(found)} bands, expected {len(SAUCE_BANDS)}")
    for key, top, height in found:
        index = next(i for i, (k, _n, _w) in enumerate(SAUCE_BANDS) if k == key)
        expected_top, expected_height = band_top(index), BAND_HEIGHT
        if int(top) != expected_top or int(height) != expected_height:
            raise ValueError(
                f"spine band {key} moved: top {top}/height {height}, "
                f"locked at {expected_top}/{expected_height}")
    lit = re.findall(r'data-lit="([a-z]+)"', html)
    if len(lit) != 1:
        raise ValueError("spine must light exactly one band")
