"""Single source of truth for the post-SFX voice-action manifest contract."""
MANIFEST_SCHEMA_VERSION = 3
PROMPT_SCHEMA_VERSION = 6
STAGE_SEQUENCE = [
    "author_bracketed_sfx_extract",
    "sfx_cache_then_generate_misses",
    "paragraph_voice_action_llm",
]