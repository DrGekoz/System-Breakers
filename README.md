# System Breakers

<div align="center">

[![GitHub stars](https://img.shields.io/github/stars/DrGekoz/System-Breakers?style=for-the-badge&logo=github)](https://github.com/DrGekoz/System-Breakers/stargazers)
[![Latest release](https://img.shields.io/github/v/release/DrGekoz/System-Breakers?style=for-the-badge&logo=github)](https://github.com/DrGekoz/System-Breakers/releases)
[![License](https://img.shields.io/badge/license-personal%20project-blue?style=for-the-badge)](LICENSE)
[![Buy Me a Coffee](https://img.shields.io/badge/Buy%20Me%20a%20Coffee-support-yellow?style=for-the-badge&logo=buy-me-a-coffee)](https://www.buymeacoffee.com/drgekoz)

**Local-first AI video production control plane**

RSS and story input in. Narrated, illustrated YouTube episodes out.

</div>

## What it does

System Breakers provides one control dashboard for the project's five production pipelines:

- Split Node documentary episodes
- Split Node Shorts
- Crayon Diet debates
- Crayon Lore episodes
- Consciousness Protocol sleep, affirmation and brain-hack episodes

The control server preserves each pipeline's existing renderer, resume state, YouTube authentication and Melbourne-time scheduling. It adds orchestration without replacing those systems.

## Production workflow

1. Choose a pipeline and configure its real setup questions.
2. Discover or provide a story/article.
3. Review persisted narration, prompts and visual references where available.
4. Start production with an explicit production or sandbox mode.
5. Monitor live task progress and event history from the dashboard.
6. Rendered episodes enter a persisted FIFO generation queue.
7. The next render can begin while the previous finished render uploads.

## Queue and safety

- One generation slot prevents GPU/render collisions.
- YouTube upload runs independently after render handoff.
- Queue state survives control-server restarts.
- Failed and stopped workflows can be retried.
- Queued workflows can be removed before generation.
- Sandbox mode disables external publishing side effects.
- Workflow events are append-only.
- Destructive and external actions require confirmation.

## Requirements

- Windows 10/11
- Python 3.11+
- Node.js and npm
- FFmpeg with NVENC for supported GPUs
- LM Studio for local language-model services
- Optional: ComfyUI, RunPod, Higgsfield, Stable Audio 3 and YouTube OAuth credentials depending on pipeline and provider selection

## Start the control plane

```bat
python system_breakers_control.py
```

Then open:

```text
http://127.0.0.1:8771
```

For production use, configure the provider credentials and pipeline-specific environment variables locally. Secrets and generated media are intentionally excluded from Git.

## Repository layout

```text
system_breakers_control.py   Control server and workflow API
system_breakers.html          Dashboard UI
system_breakers.py            Split Node pipeline
Shorts/                      Shorts pipeline
Crayon Diet/                 Debate pipeline
Crayon Lore/                 Lore pipeline
Consciousness Protocol/      Meditation and brain-hack pipeline
remotion-renderer/            Shared Remotion rendering engine
```

## Status

This repository is released as an actively developed local-first production system. Manual end-to-end validation of the configured providers and YouTube accounts remains environment-specific.
