"""Every link a description prints must be evidence for what the episode actually covers.

Joe's rule (2026-12-07): the three GEKZ shows each mean something different by "the same story" -
Radio is one story, The Sauce is 4-6 named tools, Iceberg is one subject - but all of them shipped
the same bug: the description listed the entire discovery slate plus inset pages, i.e. links to
articles and stock photos the episode never mentioned.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from video_core import publish, sources  # noqa: E402


class FakeLLM:
    """Stands in for the local model: records the prompt, returns a canned JSON verdict."""

    def __init__(self, data: dict | Exception | None = None):
        self.data = data if data is not None else {}
        self.calls: list[tuple[str, str]] = []

    def json_call(self, system: str, user: str, temperature: float = 0.0, max_tokens: int = 900):
        self.calls.append((system, user))
        if isinstance(self.data, Exception):
            raise self.data
        return self.data


def _repo(title: str, slug: str) -> dict:
    return {"title": title, "url": f"https://github.com/{slug}", "summary": title}


# --- sauce: one link per tool the script names ---------------------------------------------

SAUCE_ENTRIES = [
    _repo("fastjson", "alibaba/fastjson"),
    _repo("litestream", "benbjohnson/litestream"),
    _repo("ollama", "ollama/ollama"),
    _repo("whisper.cpp", "ggerganov/whisper.cpp"),
    _repo("duckdb", "duckdb/duckdb"),
]


def test_sauce_links_only_the_tools_the_script_names():
    script = "First up is litestream, which replicates SQLite. Then whisper.cpp gets a new backend."
    urls, rejected = sources.description_sources("sauce", SAUCE_ENTRIES, script)
    assert urls == ["https://github.com/benbjohnson/litestream",
                    "https://github.com/ggerganov/whisper.cpp"]
    assert rejected == []


def test_sauce_drops_the_whole_slate_when_the_script_names_one_tool():
    urls, _ = sources.description_sources("sauce", SAUCE_ENTRIES, "Only duckdb is worth your time.")
    assert urls == ["https://github.com/duckdb/duckdb"]


def test_sauce_rejects_an_article_about_the_tool():
    entries = [{"title": "fastjson",
                "url": "https://medium.com/@someone/a-post-about-fastjson-9f2",
                "summary": ""}]
    urls, rejected = sources.description_sources("sauce", entries, "fastjson shipped a fix today.")
    assert urls == []
    assert rejected and rejected[0]["reason"] == "publisher page, not the project"


def test_sauce_rejects_a_url_that_does_not_name_the_tool():
    entries = [{"title": "duckdb", "url": "https://example.com/some/other/page", "summary": ""}]
    urls, rejected = sources.description_sources("sauce", entries, "duckdb is fast.")
    assert urls == []
    assert rejected and rejected[0]["reason"] == "url does not name the entry"


def test_sauce_names_nothing_returns_no_sources():
    urls, rejected = sources.description_sources("sauce", SAUCE_ENTRIES, "A quiet week in tooling.")
    assert urls == []
    assert rejected == []


# --- iceberg: every entry shares the ladder's subject -------------------------------------

ICEBERG_ENTRIES = [
    {"tier": 1, "title": "Legacy COBOL banking systems",
     "url": "https://github.com/tedkotz/cobol-banking", "summary": "COBOL banking systems still settle nightly."},
    {"tier": 2, "title": "Fortran weather models",
     "url": "https://github.com/NOAA-GFDL/fortran-weather", "summary": "Fortran weather models run operational forecasts."},
    {"tier": 3, "title": "Ada avionics stacks",
     "url": "https://github.com/AdaCore/ada-avionics", "summary": "Ada avionics stacks in certified flight software."},
    {"tier": 4, "title": "Machine learning hype cycle",
     "url": "https://github.com/example/ml-hype", "summary": "A blog about marketing funnels and growth hacking."},
]


def test_iceberg_drops_what_the_model_calls_off_subject():
    llm = FakeLLM({"subject": "legacy mainframe languages",
                   "off_subject": [3],
                   "reasons": {"3": "marketing blog, not legacy infrastructure"}})
    urls, rejected = sources.description_sources("iceberg", ICEBERG_ENTRIES, "", llm=llm)
    assert "https://github.com/example/ml-hype" not in urls
    assert len(urls) == 3
    assert rejected[0]["reason"] == "marketing blog, not legacy infrastructure"
    assert "Declared subject" in llm.calls[0][1]


def test_iceberg_survives_a_model_outage_without_dropping_good_entries():
    llm = FakeLLM(RuntimeError("provider busy"))
    urls, _ = sources.description_sources("iceberg", ICEBERG_ENTRIES[:3], "", llm=llm)
    assert len(urls) == 3


def test_iceberg_falls_back_to_connectivity_when_no_model_is_available():
    ladder = [
        {"title": "COBOL mainframe banking", "url": "https://github.com/a/cobol-mainframe",
         "summary": "Legacy banking mainframe runs COBOL nightly."},
        {"title": "Fortran mainframe weather", "url": "https://github.com/b/fortran-mainframe",
         "summary": "Legacy weather mainframe runs Fortran nightly."},
        {"title": "Ada mainframe avionics", "url": "https://github.com/c/ada-mainframe",
         "summary": "Legacy avionics mainframe is certified in Ada."},
        {"title": "PL/I mainframe insurance", "url": "https://github.com/d/pli-mainframe",
         "summary": "Legacy insurance mainframe still runs PL/I nightly."},
        {"title": "Assembly mainframe boot ROM", "url": "https://github.com/e/assembly-mainframe",
         "summary": "Legacy mainframe boot ROM written in assembly."},
        {"title": "Sourdough starter chemistry", "url": "https://github.com/f/sourdough",
         "summary": "Yeast and lactobacilli fermentation in sourdough baking."},
    ]
    urls, rejected = sources.description_sources("iceberg", ladder, "")
    assert "https://github.com/f/sourdough" not in urls
    assert len(urls) == 5
    assert rejected and rejected[0]["reason"] == "shares no subject with the ladder"


def test_iceberg_rejects_a_publisher_page():
    entries = [{"title": "Ada avionics stacks",
                "url": "https://en.wikipedia.org/wiki/Ada_(programming_language)",
                "summary": "Ada avionics stacks in certified flight software."},
               {"title": "COBOL banking", "url": "https://github.com/tedkotz/cobol-banking",
                "summary": "COBOL banking systems survive."}]
    llm = FakeLLM({"subject": "legacy languages", "off_subject": []})
    urls, rejected = sources.description_sources("iceberg", entries, "", llm=llm)
    assert "https://en.wikipedia.org/wiki/Ada_(programming_language)" not in urls
    assert any(row["reason"] == "publisher page, not the project" for row in rejected)


# --- radio: the dossier is already verified ----------------------------------------------


def test_radio_sources_are_left_alone():
    entries = [{"title": "Verge", "url": "https://www.theverge.com/a"},
               {"title": "Ars", "url": "https://arstechnica.com/b"}]
    urls, rejected = sources.description_sources("radio", entries, "anything")
    assert urls == ["https://www.theverge.com/a", "https://arstechnica.com/b"]
    assert rejected == []


# --- the audio-engine credit never reaches a description ---------------------------------


def test_credit_is_stripped_when_it_is_glued_to_a_paragraph():
    text = ("A quiet week in tech.\n\nSources:\nhttps://example.com/a\n"
            "This audio was created with Boson AI's Higgs Audio: https://boson.ai")
    out = publish.scrub_credits(text)
    assert "higgs" not in out.lower()
    assert "boson" not in out.lower()
    assert out.startswith("A quiet week in tech.")


def test_credit_survives_no_rewrite_of_normal_copy():
    text = "Sources:\nhttps://example.com/a\nhttps://github.com/duckdb/duckdb"
    assert publish.scrub_credits(text) == text
