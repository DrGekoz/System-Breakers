# AI Video Studio

A local-first, multi-pipeline AI video production system.

## Pipelines

- Documentary Style: long-form narrated documentary production
- Short Documentary Clips: vertical short-form episodes
- Debate Show: multi-character debate production
- Lore Stories: scripted lore and story episodes
- Guided Experiences: meditation, affirmation and terminal-style experiences

## Features

- Workflow dashboard and persisted FIFO generation queue
- Render/upload overlap
- Sandbox mode for safe local runs
- Resume state and restart recovery
- Prompt and visual-reference review before image generation
- Remotion-based rendering support
- Provider selection for local and cloud generation

## Setup

1. Install Python 3.11+, Node.js, FFmpeg and the providers required by your chosen pipeline.
2. Copy `.env.example` to `.env` and fill in your own credentials.
3. Configure channel names, playlists, Discord destinations and output folders in your local environment.
4. Start `python system_breakers_control.py`.
5. Open `http://127.0.0.1:8773/system_breakers.html`.

No channel branding, credentials, generated media or personal assets are included.
