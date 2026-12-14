"""Chart primitives — the techniques a concept shot is built from.

Each primitive returns inner HTML for one chart block. The technique is a reference; the
content is the shot, so nothing here carries demo data of its own: every value, label and
note is passed in by the author.
"""
from __future__ import annotations

INK = "#e8eef7"
MUTED = "#a8b9ce"
AQUA = "#4fd1c5"
AMBER = "#f6ad55"
RED = "#ff7777"
GREEN = "#3ddc97"
PANEL = "#0b131d"
BORDER = "#2e465d"
DIM = "#54728f"

COLORS = {"ink": INK, "muted": MUTED, "aqua": AQUA, "amber": AMBER, "red": RED,
          "green": GREEN, "dim": DIM}


def _color(name: str) -> str:
    return COLORS.get(name, name)


def path(d: str, color: str = AQUA, width: int = 5, dash: bool = False) -> str:
    """A traceable SVG path: pathLength=1 so the caller can draw it on with dash-offset."""
    dash_attr = ' stroke-dasharray="8 12"' if dash else ''
    return (f'<path data-trace pathLength="1" d="{d}" fill="none" stroke="{_color(color)}" '
            f'stroke-width="{width}" stroke-linecap="round" stroke-linejoin="round"{dash_attr}/>')


def gauge(value: str, label: str, color: str = AMBER, percent: float = 0.88) -> str:
    x = int(40 + max(0.0, min(1.0, percent)) * 1200)
    return f'''
<svg width="1400" height="180" viewBox="0 0 1400 180" aria-hidden="true">
  <path d="M40 140 H1360" stroke="{DIM}" stroke-width="8" stroke-linecap="round"/>
  <path d="M40 140 H1360" stroke="{BORDER}" stroke-width="8" stroke-linecap="round" stroke-dasharray="10 18"/>
  {path(f'M40 140 H{x}', color, 8)}
  <circle cx="{x}" cy="140" r="18" fill="{_color(color)}"/>
</svg>
<div class="cap mt">0 ————— 10 · scale</div>
<div class="big {color}" style="margin-top:-2px">{value}</div>
<div class="copy muted">{label}</div>'''


def bars(rows) -> str:
    """rows: [(label, value, colour, note)]. Value drives the bar length."""
    mx = max((r[1] for r in rows), default=1) or 1
    items = []
    for label, val, color, _note in rows:
        width = int(40 + (val / mx) * 900)
        items.append(f'''
<div style="display:flex;align-items:center;gap:20px;margin-top:22px">
  <div class="tag" style="width:360px;text-align:right">{label}</div>
  <div style="width:940px;height:56px;background:{PANEL};border:1px solid {BORDER};border-radius:4px">
    <div style="width:{width}px;height:54px;background:linear-gradient(90deg,{_color(color)}33,{_color(color)});"></div>
  </div>
  <div class="tag {color}" style="width:120px">{val}</div>
</div>''')
    return '<div style="width:1440px">' + ''.join(items) + '</div>'


def timeline(steps) -> str:
    """steps: [(label, accent, note)] — categorical, left to right."""
    count = len(steps)
    seg = 1320 // max(1, count - 1)
    svg = '<svg width="1440" height="90" viewBox="0 0 1440 90" aria-hidden="true">'
    svg += path('M40 45 H1400', DIM, 4)
    for i, step in enumerate(steps):
        x = 40 + i * seg
        svg += (f'<circle cx="{x}" cy="45" r="12" fill="#0a1722" '
                f'stroke="{AMBER if step[1] else AQUA}" stroke-width="4"/>')
    svg += '</svg>'
    cells = ''.join(
        f'<div class="tag {"amber" if s[1] else "aqua"}" style="width:{seg}px;margin-top:8px">{s[0]}</div>'
        f'<div class="cap muted" style="width:{seg}px">{s[2]}</div>' for s in steps)
    return f'{svg}<div style="display:flex">{cells}</div>'


def fork(left, right) -> str:
    """left/right: (label, note). Two tracks diverging from one origin."""
    return f'''
<svg width="1400" height="300" viewBox="0 0 1400 300" aria-hidden="true">
  {path('M60 30 H420 C520 30 520 40 620 90 H1360', AQUA, 5)}
  {path('M60 30 H420 C520 30 520 250 620 210 H1360', AMBER, 5)}
  <circle cx="60" cy="30" r="14" fill="{AQUA}"/>
  <circle cx="1360" cy="90" r="13" fill="{AQUA}"/>
  <circle cx="1360" cy="210" r="13" fill="{AMBER}"/>
</svg>
<div style="display:flex;justify-content:space-between">
  <div class="panel aqua" style="width:640px"><div class="tag aqua">{left[0]}</div><div class="copy mt">{left[1]}</div></div>
  <div class="panel amber" style="width:640px"><div class="tag amber">{right[0]}</div><div class="copy mt">{right[1]}</div></div>
</div>'''


def flow(steps) -> str:
    """steps: [(label, note, accent)] — a left-to-right chain with arrows."""
    count = max(1, len(steps))
    width = 1360 // count
    svg = '<svg width="1400" height="120" viewBox="0 0 1400 120" aria-hidden="true">'
    svg += path('M20 60 H1380', DIM, 3)
    for i in range(1, count):
        x = 20 + i * width
        svg += path(f'M{x} 40 L{x + 16} 60 L{x} 80', DIM, 4)
    svg += '</svg>'
    cells = ''.join(
        f'<div style="width:{width}px"><div class="tag {"amber" if s[2] else "aqua"}" '
        f'style="margin-top:6px">{s[0]}</div><div class="cap muted mt">{s[1]}</div></div>'
        for s in steps)
    return f'{svg}<div style="display:flex">{cells}</div>'


def versus(left, right) -> str:
    """left/right: (label, [points], colour?) — two-column contrast."""
    def column(side, default):
        label, points = side[0], side[1]
        color = side[2] if len(side) > 2 else default
        lis = ''.join(f'<div class="copy muted" style="margin-top:14px">· {p}</div>' for p in points)
        return (f'<div class="panel" style="width:640px;border-left:5px solid {_color(color)}">'
                f'<div class="tag {color}">{label}</div>{lis}</div>')
    return (f'<div style="display:flex;justify-content:space-between;width:1400px">'
            f'{column(left, "aqua")}{column(right, "amber")}</div>')


def elim(nots, reality) -> str:
    """nots: labels ruled out; reality: what it actually is."""
    rows = ''.join(
        f'<div style="display:flex;align-items:center;gap:16px;margin-top:16px">'
        f'<div class="tag muted" style="text-decoration:line-through;width:640px">{n}</div>'
        f'<div class="cap red">✕</div></div>' for n in nots)
    return f'''<div style="width:1400px;display:flex;justify-content:space-between;align-items:flex-start">
<div>{rows}</div>
<div class="panel green" style="width:620px;border-left:5px solid {GREEN}"><div class="tag green">What it is</div><div class="copy mt">{reality}</div></div>
</div>'''


def matrix(columns, rows) -> str:
    """columns: headers; rows: [(name, [bool per column])]."""
    cell_w = 1200 // max(1, len(columns))
    head = ''.join(f'<div class="tag muted" style="width:{cell_w}px">{c}</div>' for c in columns)
    body = ''
    for name, flags in rows:
        cells = ''.join(
            f'<div style="width:{cell_w}px;padding:14px 0;border-top:1px solid {BORDER}">'
            f'<span class="tag {"aqua" if f else "red"}" style="font-size:34px">{"●" if f else "○"}</span></div>'
            for f in flags)
        body += (f'<div style="display:flex;align-items:center">'
                 f'<div class="tag" style="width:200px">{name}</div>{cells}</div>')
    return (f'<div class="panel" style="width:1400px"><div style="display:flex">'
            f'<div class="tag muted" style="width:200px"></div>{head}</div>{body}</div>')


def stat(value: str, label: str, color: str = AMBER, sub: str = "") -> str:
    extra = f'<div class="cap muted mt">{sub}</div>' if sub else ''
    return f'<div class="big {color}">{value}</div><div class="copy">{label}</div>{extra}'


def attribution(name: str, org: str, role: str, loc: str) -> str:
    return f'''
<div class="panel" style="width:760px;border-left:6px solid {AQUA}">
  <div class="tag aqua">{role}</div>
  <h2 class="mt" style="font-size:64px">{name}</h2>
  <div class="copy muted mt">{org}</div>
  <div class="cap mt">{loc}</div>
</div>
<svg width="620" height="260" viewBox="0 0 620 260" aria-hidden="true">
  {path('M40 130 H240', AQUA, 5)}
  {path('M240 130 C380 130 380 40 560 40', AMBER, 5)}
  <circle cx="40" cy="130" r="12" fill="{AQUA}"/>
  <circle cx="560" cy="40" r="13" fill="{AMBER}"/>
</svg>'''


def one_of(total: str, highlight: str, note: str) -> str:
    cells = ''.join(
        f'<rect x="{40 + (i % 20) * 66}" y="{30 + (i // 20) * 52}" width="44" height="30" rx="4"/>'
        for i in range(60))
    return f'''
<svg width="1400" height="300" viewBox="0 0 1400 300" aria-hidden="true">
  <g fill="{DIM}">{cells}</g>
  <rect x="436" y="82" width="44" height="30" rx="4" fill="{AMBER}"/>
  <path d="M458 82 V20 M430 20 H486" stroke="{AMBER}" stroke-width="4" fill="none" data-trace pathLength="1"/>
</svg>
<div class="copy">One item out of <span class="amber mono">{total}</span> — and it is the one <span class="amber">{highlight}</span>.</div>
<div class="cap muted mt">{note}</div>'''


def before_after(before, after) -> str:
    return f'''
<div style="display:flex;justify-content:space-between;width:1400px">
  <div class="panel" style="width:660px;border-left:5px solid {RED}"><div class="tag red">{before[0]}</div><div class="copy mt">{before[1]}</div></div>
  <div class="panel" style="width:660px;border-left:5px solid {GREEN}"><div class="tag green">{after[0]}</div><div class="copy mt">{after[1]}</div></div>
</div>'''


def gap(track_a, track_b) -> str:
    """track_a/track_b: (label, colour). Two curves diverging over time."""
    return f'''
<svg width="1400" height="300" viewBox="0 0 1400 300" aria-hidden="true">
  <path d="M40 260 H1360" stroke="{BORDER}" stroke-width="2"/>
  {path('M40 120 C320 120 340 130 700 140 C1060 150 1080 160 1360 170', track_a[1], 5)}
  {path('M40 240 C320 235 340 210 700 120 C1060 40 1080 30 1360 30', track_b[1], 5)}
  <text x="1120" y="150" fill="{_color(track_a[1])}" font-size="24">{track_a[0]}</text>
  <text x="1120" y="55" fill="{_color(track_b[1])}" font-size="24">{track_b[0]}</text>
</svg>
<div class="cap muted">the gap grows</div>'''


def definition(term: str, body: str, color: str = AQUA) -> str:
    return (f'<div class="panel" style="width:1400px;border-left:6px solid {_color(color)}">'
            f'<div class="tag {color}">{term}</div>'
            f'<div class="copy mt" style="max-width:1280px">{body}</div></div>')


def ubiquity(count: str, label: str, note: str, lit=(5, 17, 26, 38, 44)) -> str:
    cells = ''.join(
        f'<rect x="{60 + (i % 16) * 82}" y="{40 + (i // 16) * 82}" width="56" height="56" rx="8"/>'
        for i in range(48))
    lit_cells = ''.join(
        f'<rect x="{60 + (i % 16) * 82}" y="{40 + (i // 16) * 82}" width="56" height="56" rx="8" '
        f'fill="{AQUA}" fill-opacity="0.55"/>' for i in lit)
    return f'''
<svg width="1400" height="280" viewBox="0 0 1400 280" aria-hidden="true">
  <g fill="{DIM}">{cells}</g>
  {lit_cells}
</svg>
<div class="copy"><span class="aqua mono">{count}</span> {label}</div>
<div class="cap muted mt">{note}</div>'''


def two_advisory(first, second, note) -> str:
    """first/second: (number, name, state)."""
    def card(item, color):
        number, name, state = item
        return (f'<div class="panel" style="width:660px;border-left:5px solid {_color(color)}">'
                f'<div class="tag mono {color}">{number}</div>'
                f'<div class="copy mt">{name}</div>'
                f'<div class="cap mt" style="color:{_color(color)}">{state}</div></div>')
    return (f'<div style="width:1400px;display:flex;justify-content:space-between">'
            f'{card(first, RED)}{card(second, AMBER)}</div>'
            f'<div class="cap muted mt">{note}</div>')


#: name -> (callable, required argument names). The engine resolves a shot's primitive through
#: this table, so an unknown name is a validation failure rather than a blank chart.
PRIMITIVES = {
    "gauge": (gauge, ("value", "label")),
    "bars": (bars, ("rows",)),
    "timeline": (timeline, ("steps",)),
    "fork": (fork, ("left", "right")),
    "flow": (flow, ("steps",)),
    "versus": (versus, ("left", "right")),
    "elim": (elim, ("nots", "reality")),
    "matrix": (matrix, ("columns", "rows")),
    "stat": (stat, ("value", "label")),
    "attribution": (attribution, ("name", "org", "role", "loc")),
    "one_of": (one_of, ("total", "highlight", "note")),
    "before_after": (before_after, ("before", "after")),
    "gap": (gap, ("track_a", "track_b")),
    "definition": (definition, ("term", "body")),
    "ubiquity": (ubiquity, ("count", "label", "note")),
    "two_advisory": (two_advisory, ("first", "second", "note")),
}


def render(name: str, args: dict) -> str:
    """Render one primitive by name. Raises KeyError for an unknown primitive."""
    func, required = PRIMITIVES[name]
    missing = [key for key in required if key not in args]
    if missing:
        raise KeyError(f"primitive {name!r} is missing {', '.join(missing)}")
    return func(**{key: args[key] for key in required})


def names() -> list[str]:
    return sorted(PRIMITIVES)
