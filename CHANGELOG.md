# Changelog

## [1.1.0] - 2026-08-26

### Control plane

- Added a persisted FIFO generation queue across all five pipelines.
- Added render/upload overlap at the existing upload handoff.
- Added queue position reporting, cancellation and retry controls.
- Added restart recovery for active uploads and completed rendered artifacts.
- Added append-only workflow events and explicit action confirmations.
- Added production and sandbox run modes.

### Review workflow

- Added per-workflow visual review with persisted prompts and image references.
- Added secure asset-library previews and fuzzy asset selection.
- Added review consumption for Documentary Style, Lore Stories, Short Documentary Clips and Guided Experiences visual plates.

### Interface

- Added cross-pipeline production queue visibility to the dashboard.
- Added queue positions and workflow action controls.
- Added Calliope-inspired review and workflow presentation without adopting its backend, SQLite model or agent layer.
