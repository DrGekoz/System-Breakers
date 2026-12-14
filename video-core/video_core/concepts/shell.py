"""The shot shell: one page per concept shot, animated by a seek function.

The page is what the renderer opens. It carries no external animation library, so a shot
renders the same offline as it does live, and rebuilding the same spec produces the same bytes.

Motion is deliberate and small: the mast, headline and supporting lines arrive in order, then
the chart draws itself. Entrances are placed as fractions of the shot's own duration, so a long
beat is not a frozen frame and a short beat still finishes.
"""
from __future__ import annotations

from .primitives import AMBER, AQUA, BORDER, DIM, GREEN, INK, MUTED, PANEL, RED
from .schema import Beat, ShotSpec

GRID = "#8fa3bd14"

CSS = f"""
.g{{--ink:{INK};--muted:{MUTED};--aqua:{AQUA};--amber:{AMBER};--red:{RED};--green:{GREEN};
  position:absolute;inset:0;overflow:hidden;background:linear-gradient(132deg,#101c2a 0%,#07090f 68%);
  font:400 34px/1.28 Inter,sans-serif;font-synthesis:none;color:var(--ink)}}
.g *{{box-sizing:border-box}}
.g:before{{content:'';position:absolute;inset:0;background:
  repeating-linear-gradient(0deg,transparent 0 63px,{GRID} 63px 64px),
  repeating-linear-gradient(90deg,transparent 0 63px,{GRID} 63px 64px)}}
.g .beat{{position:absolute;opacity:0;will-change:opacity}}
.g :is(h1,h2,p,strong,span,div){{margin:0;color:var(--ink);-webkit-text-fill-color:currentColor}}
.g .mast{{display:flex;justify-content:space-between;align-items:baseline;
  border-bottom:2px solid {BORDER};padding-bottom:12px}}
.g .mast strong{{font:700 48px/1.24 Inter,sans-serif;letter-spacing:-.02em}}
.g h1{{font:700 84px/1.18 Inter,sans-serif;letter-spacing:-.025em}}
.g h2{{font:700 56px/1.22 Inter,sans-serif;letter-spacing:-.02em}}
.g .tag{{font:400 27px/1.28 "JetBrains Mono",monospace;letter-spacing:.05em;
  text-transform:uppercase;font-variant-numeric:tabular-nums lining-nums}}
.g .copy{{font:400 34px/1.24 Inter,sans-serif}}
.g .big{{font:800 150px/1 Inter,sans-serif;font-variant-numeric:tabular-nums lining-nums;
  letter-spacing:-.03em}}
.g .muted{{color:var(--muted)}}.g .aqua{{color:var(--aqua)}}.g .amber{{color:var(--amber)}}
.g .red{{color:var(--red)}}.g .green{{color:var(--green)}}
.g .panel{{background:{PANEL};border:2px solid {BORDER};padding:20px 24px}}
.g .mt{{margin-top:12px}}.g .mono{{font-family:"JetBrains Mono",monospace}}
.g svg{{display:block;overflow:visible}}
.g .cap{{font:400 27px/1.28 "JetBrains Mono",monospace;letter-spacing:.04em;color:var(--muted)}}
"""

#: Where each entrance lands, as a fraction of the shot's duration, and how long it takes.
_ENTRANCE = {"mast": 0.00, "headline": 0.06, "chart": 0.30}
_SUB_START = 0.12
_SUB_STEP = 0.06
_REVEAL = 0.45          # seconds for one entrance to complete


def _beat_html(beat: Beat) -> str:
    x, y, w, h = beat.box
    return (f'<div id="{beat.id}" class="beat" data-move="{beat.move}" '
            f'data-box="{x},{y},{w},{h}" '
            f'style="left:{x}px;top:{y}px;width:{w}px;height:{h}px">{beat.html}</div>')


def beats(spec: ShotSpec, chart_html: str, brand_label: str) -> list[tuple[Beat, float]]:
    """Every entrance in the shot, with the second it starts at."""
    out: list[tuple[Beat, float]] = []
    duration = max(0.5, spec.duration)

    def at(fraction: float) -> float:
        return round(max(0.0, min(duration * fraction, duration - _REVEAL)), 3)

    out.append((Beat("mast", "present", (200, 112, 1520, 96),
                     f'<div class="mast"><strong>{spec.kicker or brand_label}</strong>'
                     f'<span class="tag aqua">{brand_label}</span></div>',
                     spec.head_word), at(_ENTRANCE["mast"])))
    out.append((Beat("headline", "type", (200, 218, 1520, 152),
                     f'<h1>{spec.headline}</h1>', spec.head_word), at(_ENTRANCE["headline"])))
    for i, (text, cue) in enumerate(spec.subs):
        out.append((Beat(f"sub{i}", "type", (202, 380 + i * 62, 1500, 58),
                         f'<p class="copy muted">{text}</p>', cue),
                    at(_SUB_START + i * _SUB_STEP)))
    for extra in spec.extras:
        out.append((extra, at(_ENTRANCE["chart"])))
    wrapped = ('<div style="height:100%;display:flex;flex-direction:column;justify-content:center;'
               'transform:scale(1.08);transform-origin:left center">' + chart_html + '</div>')
    out.append((Beat("chart", "line", (200, 512, 1520, 500), wrapped, spec.chart_cue),
                at(_ENTRANCE["chart"])))
    return out


def seek_script(placed: list[tuple[Beat, float]], duration: float, fps: int) -> str:
    """The page's own timeline: a plain seek(t) the renderer can drive frame by frame."""
    rows = ",".join(
        '{"id":"%s","at":%s,"move":"%s"}' % (beat.id, start, beat.move)
        for beat, start in placed)
    return (
        "<script>\n"
        "// Seekable without any animation library: the renderer only needs seek(t).\n"
        f"var BEATS=[{rows}],REVEAL={_REVEAL};\n"
        "window.__framevelo={duration:%s,fps:%d,seek:function(t){\n"
        "  for(var i=0;i<BEATS.length;i++){var b=BEATS[i],el=document.getElementById(b.id);\n"
        "    if(!el)continue;var p=(t-b.at)/REVEAL;p=p<0?0:p>1?1:p;\n"
        "    el.style.opacity=b.move==='line'?(p>0?1:0):p.toFixed(3);\n"
        "    if(b.move==='type'){el.style.clipPath='inset(0 '+(100-p*100).toFixed(1)+'%% 0 0)';}\n"
        "    if(b.move==='line'){var ps=el.querySelectorAll('[data-trace]');\n"
        "      for(var j=0;j<ps.length;j++){ps[j].style.strokeDasharray='1';\n"
        "        ps[j].style.strokeDashoffset=(1-p).toFixed(4);}}\n"
        "  }}};\n"
        "window.__framevelo.seek(0);\n"
        "</script>\n" % (round(duration, 3), fps)
    )


def page(spec: ShotSpec, chart_html: str, brand_label: str = "GEKZ Radio", fps: int = 30) -> str:
    """The complete, self-contained page for one concept shot."""
    placed = beats(spec, chart_html, brand_label)
    body = "".join(_beat_html(beat) for beat, _ in placed)
    duration = round(max(0.5, spec.duration), 3)
    # The renderer looks for a composition element with its own declared timing; without it the
    # page reads as an unbounded animation and renders blank.
    root = (f'<main class="g" data-composition-id="main" data-start="0" '
            f'data-duration="{duration}" data-width="1920" data-height="1080" data-fps="{fps}">')
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        f'<title>{spec.kicker or brand_label}</title>'
        f'<style>{CSS}</style></head><body>'
        f'{root}{body}</main>'
        + seek_script(placed, spec.duration, fps)
        + '</body></html>'
    )
