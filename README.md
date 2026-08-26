# AI Video Studio

<div align="center">

[![GitHub stars](https://img.shields.io/github/stars/DrGekoz/System-Breakers?style=for-the-badge&logo=github)](https://github.com/DrGekoz/System-Breakers/stargazers)
[![Latest release](https://img.shields.io/github/v/release/DrGekoz/System-Breakers?style=for-the-badge&logo=github)](https://github.com/DrGekoz/System-Breakers/releases)
[![Buy Me a Coffee](https://img.shields.io/badge/Buy%20Me%20a%20Coffee-support-yellow?style=for-the-badge&logo=buy-me-a-coffee)](https://www.buymeacoffee.com/your-account)

**Local-first, multi-pipeline AI video production**

</div>

AI Video Studio turns article, story and topic input into narrated, illustrated video episodes through a single workflow dashboard.

## Pipelines

- **Documentary Style**: long-form narrated documentary production
- **Short Documentary Clips**: vertical short-form episodes
- **Debate Show**: multi-character debate production
- **Lore Stories**: scripted lore and story episodes
- **Guided Experiences**: meditation, affirmation and terminal-style experiences

## Core features

- Workflow dashboard with live progress and event history
- Persisted FIFO generation queue to prevent GPU/render collisions
- Render/upload overlap after a render completes
- Sandbox mode for safe local runs without publishing
- Resume state and control-server restart recovery
- Retry and cancellation controls for background workflows
- Prompt and visual-reference review before image generation
- Secure local asset previews
- Remotion-based rendering support
- Local and cloud provider routing
- YouTube, Discord and calendar integrations through configurable adapters

## Workflow

1. Choose a pipeline.
2. Configure the pipeline-specific production settings.
3. Select or provide a topic, article or story.
4. Review prompts and visual references where supported.
5. Run in sandbox mode or production mode.
6. Monitor generation, rendering and upload from the dashboard.

## Setup

Requirements:

- Windows 10/11
- Python 3.11+
- Node.js and npm
- FFmpeg
- Optional local/cloud image, video, audio and language-model providers
- Optional YouTube OAuth credentials for publishing

```bash
python system_breakers_control.py
```

Open:

```text
http://127.0.0.1:8773/system_breakers.html
```

Create `.env` from `.env.example` and provide your own credentials. No channel branding, private assets, generated media or personal machine paths are required by the generic distribution.

## Repository layout

```text
system_breakers_control.py    Workflow control server
system_breakers.html           Dashboard UI
system_breakers.py             Documentary Style pipeline
Shorts/                       Short Documentary Clips pipeline
Crayon Diet/                  Debate Show pipeline
Crayon Lore/                  Lore Stories pipeline
Consciousness Protocol/       Guided Experiences pipeline
remotion-renderer/             Shared Remotion renderer
```

## Safety

Generated media, credentials, resume state, cast references and local configuration are excluded from Git. Use sandbox mode before connecting external publishing accounts.

## License

This is a generic project template. Add the license and provider terms appropriate for your own distribution before commercial release.
