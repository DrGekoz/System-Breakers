"""The Sauce: per-beat concept shots on a locked tool-stack spine.

The show's argument is that a tool is never just a tool: it sits on something, under something,
and inside an ecosystem. So the spine is the five bands of that stack, and every section of the
episode lights the band the current tool belongs to.
"""
from __future__ import annotations

from dataclasses import dataclass

from .. import primitives, spine
from ..schema import ShotSpec

LABEL = "The Sauce"


@dataclass(frozen=True)
class SauceTool:
    """One tool the episode talks about, and where it sits in the stack."""

    name: str
    role: str                      # "framework", "runtime", "wrapper", "plugin", "ecosystem"...
    note: str = ""

    @property
    def band(self) -> int:
        return spine.band_for(self.role)


def tool_spec(index: int, headline: str, tool: SauceTool, *, duration: float,
              kicker: str = "", subs: list[tuple[str, str]] | None = None,
              head_word: str = "", chart_cue: str = "", labels: dict[int, str] | None = None) -> ShotSpec:
    """A shot whose picture is the tool stack with this tool's band lit."""
    band_labels = dict(labels or {})
    band_labels[tool.band] = tool.name
    return ShotSpec(
        index=index,
        headline=headline,
        kicker=kicker,
        head_word=head_word or (subs[0][1] if subs else ""),
        subs=list(subs or []),
        chart="spine",
        chart_html=spine.stack(tool.band, band_labels),
        chart_cue=chart_cue,
        duration=duration,
    )


def stack_build(index: int, headline: str, tools: list[SauceTool], *, duration: float,
                kicker: str = "", subs: list[tuple[str, str]] | None = None,
                head_word: str = "", chart_cue: str = "") -> ShotSpec:
    """A shot showing every named tool in its band, with the first one lit."""
    labels: dict[int, str] = {}
    for tool in tools:
        labels.setdefault(tool.band, tool.name)
    spec = tool_spec(index, headline, tools[0], duration=duration, kicker=kicker, subs=subs,
                     head_word=head_word, chart_cue=chart_cue, labels=labels)
    return spec


def verify(spec: ShotSpec) -> None:
    """The Sauce's own rule: a spined shot must still be on the locked geometry."""
    spine.assert_locked(spec.chart_html or "")


def bands() -> list[str]:
    return [key for key, _name, _what in spine.SAUCE_BANDS]


PACK = {
    "show": "sauce",
    "label": LABEL,
    "bands": bands(),
    "tool_spec": tool_spec,
    "stack_build": stack_build,
    "verify": verify,
    "primitives": primitives.names(),
}
