# Random text-card video background selection

Every story text-card timeline entry receives a random animated background from the union of playable videos in:

- `assets/backgrounds/`
- `F:/aaaaaVIBECODING/System Breakers/synctoon/core/images/backgrounds/`

Selection is deliberately random, not matched to card imagery or story context. The implementation shuffles the combined de-duplicated pool and assigns each clip once before reuse. If there are more cards than videos, it reshuffles, balances the unavoidable reuse, and avoids adjacent repeats across deck boundaries.

The random seed and per-card assignments are persisted to `episodes/<episode>/text_card_background_plan.json`; each story-card entry in `render_manifest.json` records `background_video`. Resume reuses the same plan. Explicit reshuffle only: set `DRS_TEXT_BACKGROUND_RESHUFFLE=1`. The plan file is a cache dependency, so a changed plan invalidates card composites.

Inventory checked for ADHOC_01: 17 DRS backgrounds and 8 Synctoon backgrounds, 25 unique videos total. Its 65 cards therefore use every clip in the first 25 assignments, then make balanced reuse passes. Synctoon Geko segment backgrounds (intro/comments/transitions/outro) remain governed by their separate `background_plan.json` plate workflow; this combined pool is for story text cards.
