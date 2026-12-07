"""Render the Reach factory JPVerb engine offline from its Faust source.

Only Reach's reverb engine and the selected factory preset's reverb controls
are reproduced here. Unrelated Reach effects (distortion, chorus, flanger,
degrade) are intentionally not applied to story dialogue.
"""
from __future__ import annotations
import os, re, shutil, subprocess, uuid, xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parent
ASSET_ROOT = PROJECT / "assets" / "reach"
PRESET_ROOT = ASSET_ROOT / "presets"
DSP_SOURCE = ASSET_ROOT / "dsp" / "FaustReverb.dsp"
FAUST_RENDERER = PROJECT / "node_modules" / "@grame" / "faustwasm" / "scripts" / "faust2sndfile.js"
REACH_SOURCE_URL = "https://github.com/Sinuslabs/Reach"
SAMPLE_RATE = 48000
FACTORY_PRESETS = {
    "room": ("wall.preset", "Drums/Party next door (full-band room profile)"),
    "hall": ("hall.preset", "Vocals/Charlet"),
    "muffled": ("muffled.preset", "Vocals/Elliot"),
    "mirror": ("mirror.preset", "Creative/Around the head"),
    "outside": ("outside.preset", "Synth/Strategie"),
    "wall": ("wall.preset", "Drums/Party next door"),
    "basement": ("basement.preset", "Drums/Vault 313"),
    "stairwell": ("stairwell.preset", "Synth/Eisenbahn"),
    "attic": ("attic.preset", "Vocals/Aina"),
    "car": ("car.preset", "Synth/Standard"),
    "submerged": ("submerged.preset", "Creative/Humanoid Machine"),
}
CONTROL_MAP = {
    "ReverbTime": "knob_reverb_time", "Damping": "knob_reverb_damping",
    "Size": "knob_reverb_space", "Diffusion": "knob_reverb_diffusion",
    "Mod Depth": "knob_modulation_depth", "Mod Frequency": "knob_modulation_frequency",
    "LF Gain": "displayKnob_reverb_lowGain", "MID Gain": "displayKnob_reverb_midgain",
    "HF Gain": "displayKnob_reverb_hfgain",
    "Low Crossover": "displayKnob_reverb_lowcrossover",
    "High Crossover": "displayKnob_reverb_highcrossover",
}
PARAM_RANGES = {
    "ReverbTime": (0.1, 12.0), "Damping": (0.0, 1.0), "Size": (0.5, 5.0),
    "Diffusion": (0.0, 1.0), "Mod Depth": (0.0, 1.0),
    "Mod Frequency": (0.0, 10.0), "LF Gain": (0.0, 1.0), "MID Gain": (0.0, 1.0),
    "HF Gain": (0.0, 1.0), "Low Crossover": (100.0, 6000.0),
    "High Crossover": (1000.0, 10000.0),
}

def factory_settings(alias: str) -> dict:
    """Read exact reverb values from Reach's factory preset XML."""
    if alias not in FACTORY_PRESETS:
        raise KeyError(f"No Reach factory reverb preset mapped for {alias!r}")
    filename, factory_label = FACTORY_PRESETS[alias]
    path = PRESET_ROOT / filename
    if not path.is_file():
        raise FileNotFoundError(f"Reach factory preset missing: {path}")
    controls = {}
    for node in ET.parse(path).iter("Control"):
        ident, value = node.get("id"), node.get("value")
        if ident and value is not None:
            try: controls[ident] = float(value)
            except ValueError: pass
    missing = [ident for ident in CONTROL_MAP.values() if ident not in controls]
    if missing: raise ValueError(f"{path.name} missing reverb controls: {missing}")
    result = {name: controls[ident] for name, ident in CONTROL_MAP.items()}
    for name, (lo, hi) in PARAM_RANGES.items(): result[name] = max(lo, min(hi, result[name]))
    result["mix"] = max(0.0, min(1.0, controls.get("knob_reverb_mix", 1.0)))
    result["io_mix"] = max(0.0, min(1.0, controls.get("knob_io_out", 1.0)))
    result["wet_gain_db"] = controls.get("knob_wet_knb", 0.0)
    result["source_preset"] = factory_label
    result["preset_file"] = str(path.relative_to(PROJECT))
    result["source_url"] = REACH_SOURCE_URL
    result["tail_s"] = result["ReverbTime"]
    return result

def _dsp_with_settings(alias: str, dsp_path: Path,
                       parameter_overrides: dict | None = None) -> dict:
    settings = factory_settings(alias)
    for parameter, override in (parameter_overrides or {}).items():
        if parameter not in PARAM_RANGES:
            raise KeyError(f"Unsupported Reach reverb parameter override: {parameter}")
        lo, hi = PARAM_RANGES[parameter]
        settings[parameter] = max(lo, min(hi, float(override)))
    settings["tail_s"] = settings["ReverbTime"]
    text = DSP_SOURCE.read_text(encoding="utf-8")
    for parameter, value in settings.items():
        if parameter not in PARAM_RANGES: continue
        pattern = re.compile(rf'(^\s*\w+\s*=\s*hslider\("{re.escape(parameter)}",\s*)([^,]+)', re.MULTILINE)
        text, count = pattern.subn(lambda m: m.group(1) + format(value, ".9g"), text)
        if count != 1: raise RuntimeError(f"Expected one Faust control {parameter!r}, found {count}")
    dsp_path.write_text(text, encoding="utf-8")
    return settings

_NODE_CANDIDATES = (
    Path(r"C:\nvm4w\nodejs\node.exe"),
    Path(r"C:\Program Files\nodejs\node.exe"),
    Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "nodejs" / "node.exe",
    Path(os.environ.get("ProgramW6432", r"C:\Program Files")) / "nodejs" / "node.exe",
)


def _node_exe() -> str:
    """Resolve node even when PATH is minimal (scheduled tasks inherit a bare
    PATH, so a bare "node" raised WinError 2 mid-render)."""
    override = os.environ.get("NODE_EXE", "").strip()
    if override and Path(override).is_file():
        return override
    found = shutil.which("node")
    if found:
        return found
    for candidate in _NODE_CANDIDATES:
        if candidate.is_file():
            return str(candidate)
    search_roots = [
        Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))) / "hermes" / "tools",
        Path.home() / "AppData" / "Roaming" / "nvm",
        Path(r"C:\nvm4w"),
        Path(r"C:\Program Files\nodejs"),
    ]
    for root in search_roots:
        if not root.is_dir():
            continue
        for exe in sorted(root.glob("node*/node.exe"), reverse=True):
            return str(exe)
        for exe in sorted(root.glob("v*/node.exe"), reverse=True):
            return str(exe)
    raise FileNotFoundError(
        "node.exe not found on PATH or in the usual install locations "
        f"(searched {[str(r) for r in search_roots]}); set NODE_EXE to override")


def render_reach_wet(input_wav: str | Path, wet_wav: str | Path, alias: str,
                     output_duration_s: float,
                     parameter_overrides: dict | None = None) -> dict:
    """Render Reach Faust JPVerb wet return, continuing through the requested tail."""
    if not FAUST_RENDERER.is_file():
        raise FileNotFoundError(f"FaustWasm CLI missing: {FAUST_RENDERER}; run npm install in {PROJECT}")
    if not DSP_SOURCE.is_file(): raise FileNotFoundError(f"Reach Faust source missing: {DSP_SOURCE}")
    cache = PROJECT / "temp" / "reach_faust_dsp"
    cache.mkdir(parents=True, exist_ok=True)
    dsp_path = cache / f"{alias}_{uuid.uuid4().hex}.dsp"
    wet_wav = Path(wet_wav); wet_wav.parent.mkdir(parents=True, exist_ok=True)
    settings = _dsp_with_settings(alias, dsp_path, parameter_overrides)
    samples = max(1, round(output_duration_s * SAMPLE_RATE))
    node = _node_exe()
    command = [node, str(FAUST_RENDERER), str(dsp_path), str(wet_wav), "-in", str(Path(input_wav)),
               "-sr", str(SAMPLE_RATE), "-c", str(samples), "-bd", "32"]
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=600)
        if result.returncode or not wet_wav.is_file():
            raise RuntimeError(f"Reach Faust render failed (rc={result.returncode}): "
                               + (result.stderr[-4000:] or result.stdout[-4000:]))
    finally: dsp_path.unlink(missing_ok=True)
    return settings

def effective_mix(settings: dict, intensity: float,
                  wet_fraction_override: float | None = None) -> tuple[float, float]:
    """Apply Reach gains, optionally replacing the factory wet fraction."""
    amount = max(0.0, min(1.0, float(intensity)))
    base_wet = (settings["mix"] * settings["io_mix"] if wet_fraction_override is None
                else max(0.0, min(1.0, float(wet_fraction_override))))
    wet = min(1.0, base_wet * amount / 0.5)
    dry = 1.0 - wet
    wet *= 10.0 ** (settings["wet_gain_db"] / 20.0)
    return dry, wet
