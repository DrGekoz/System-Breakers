# Deleted Reddit Stories - first-run requirements

## Already decided

- Destination: Split Node YouTube channel.
- Output: 2560x1440, 16:9, HEVC/NVENC with AAC.
- Format: 4-5 original dark Reddit-style stories per episode.
- Each story: title chapter, 3-8 parts, approximately 4-5 paragraphs per part.
- No generated images.
- Narration: configured Split Node Narration voice clone through Higgs Audio v3 TTS
  (`audiocpp_server.exe` on :8090 behind the compatibility shim on :8769). Every
  spoken call goes through `python/tts_client.py`; episodes 001-012 keep the audio
  they were rendered with and are never regenerated just for the engine change.
- Visuals: dimmed and blurred supplied background video, with a centered dark-grey HTML text panel.
- Text: plain prose rendered as HTML, never Markdown.
- Music: original ACE-Step 1.5-generated music only, selected adaptively and mixed at -18 dB beneath narration; downloaded, legacy, and uncertain tracks are prohibited.
- Writing and DRS text/chat LLM stages: the configured DRS model handles normal packaging and pipeline decisions. Exception: a new `original-drgekoz` story body is written only by Codex CLI using `gpt-6-luna` with reasoning effort `low` and the global `horror-writing` skill; every such story must remain consistently first-person. Never route that story body through LM Studio or rewrite it with a second model.
- DRS profanity rule: swearing is allowed in newly written prose only when it adds emphasis or authentic emotional impact. Use it sparingly; never add it merely for style, frequency, or edge. Preserve source wording when fidelity is required; this rule never overrides safety rewrites or structured-output contracts.
- Source modes: `original` legacy fiction, `linked-real` externally authored Reddit stories rendered verbatim, or `original-drgekoz` channel-original fiction. The last mode uses Codex CLI + the global horror-writing skill, requires first-person narration, and suppresses fake source links.

## Files needed from Joe

1. Narration voice clone
   - Confirm the exact existing voice reference/configuration to use.
   - If it is already in the parent Split Node voice_refs folder, identify the filename.
   - No replacement voice will be substituted.

2. Background video
   - Provide one or more looping background videos, preferably 16:9.
   - Recommended: 1440p or higher, dark atmosphere, no readable text, no logos, and enough visual variation for a one-hour episode.
   - Put files in `assets/backgrounds/`.
   - If only one short clip is supplied, the pipeline will loop it with crossfades, but multiple clips are preferable.

3. Music
   - No supplied music is accepted for new episodes.
   - Generate the original ACE-Step 1.5 library with `python python/generate_original_music.py`.
   - Build the validated long bed with `python python/build_music_bed.py --target-minutes 120`.
   - The first track must be slow piano with warm padded strings; adaptive selection handles later sections.
   - Downloaded, legacy, copyrighted, and uncertain audio are prohibited.

4. Opening wording
   - The intro wording is reusable and can be approved once.
   - The warning is generated uniquely by Gemma 4 through the DRS-managed custom server for every episode, based on the story themes. It must be original, short, and not copied from previous episodes.
   - Example shapes only, not fixed copy: `Warning: You won't sleep after this.` or `Warning: This video contains disturbing themes and graphic descriptions. Viewer discretion is advised.`

5. Font
   - Optional: place a `.ttf` or `.otf` in `assets/fonts/`.
   - Otherwise the renderer will use a clean sans-serif fallback matching the supplied screenshots.

6. Story source mode
   - Choose `original-drgekoz` for a new Split Node original. No Reddit URL is needed; the Codex helper generates a `.txt` story in a unique episode folder, wraps its display identity as synthetic `u/SplitNodeOriginal` in `r/nosleep`, and records original provenance. Every story must be first person. Intro/outro credit Split Node; description contains an `ORIGINAL STORY` rights block and no fake Reddit link.
   - Choose `original` only for the legacy local fiction workflow.
   - Choose `linked-real` and provide 4-5 Reddit URLs from places such as r/NoSleep or r/CreepyPasta.
   - Linked-real stories are fetched and rendered verbatim: no rewriting, summarizing, sanitizing, expanding, shortening, or LLM polishing.
   - The pipeline stores the raw fetched source, source URL, attribution, and checksum before rendering.
   - If a source cannot be fetched completely, that story stops with an error rather than using invented missing text.
   - Confirm you have permission to reproduce linked stories. Source links and attribution remain in the YouTube description/metadata.

## Visual reference implemented

- Opening warning: dark VHS/glitch card with scanlines, horizontal tracking noise, chromatic bleed, and centered uppercase white warning text.
- Story title: restrained centered chapter heading over the dark blurred background.
- Story text: centered charcoal rectangle, approximately 70-75% of frame width, light-grey sans-serif text, left aligned, generous line height, blank-line paragraph spacing.
- The background remains visible around the panel and is dimmed, blurred, desaturated, and vignetted.

## Runtime planning

A 60-minute episode is planned as approximately:

- Episode-specific warning + reusable intro: 1-3 minutes.
- 4 stories: approximately 14-15 minutes each.
- 5 stories: approximately 11-12 minutes each.

The final duration is determined by measured Higgs TTS clips, not paragraph count alone. The story writer should target the requested runtime and the renderer should report the measured result before upload.

Throughput measured on this box with the predecessor engine (RTX 3070 8 GB, Q8_0)
- Higgs Audio v3 has not been re-measured yet: approximately
12.4 characters of narration per second of wall-clock generation, i.e. roughly
0.5x realtime, and 12 characters per second of finished audio. A 60-minute episode
is therefore about 114 minutes of synthesis when the GPU is otherwise idle, and up
to roughly 3x that while LM Studio or an upscale job shares the card. Paragraphs
are capped at 700 characters (~55 s of audio) so a single call stays bounded.

## Not used

- No image generation.
- No character references.
- No Rhubarb or Allosaurus.
- No lip-sync or mouth animation.
- No FILM frame interpolation.
- No fake Reddit UI in the story text. Linked-real mode may preserve the source's own text exactly, with attribution and permission.
