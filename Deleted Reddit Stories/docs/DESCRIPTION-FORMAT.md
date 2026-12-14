# Deleted Reddit Stories — canonical YouTube description format

This is the frozen reference for the episode description. `python/description_builder.py`
is the only thing that may produce these files, and it is idempotent: re-running it
strips the generated sections and rebuilds them byte-for-byte identically, so a repair
or a re-upload can never drift.

Generated per episode (`episodes/<episode>/`):

| File | Purpose |
| --- | --- |
| `description_meta.json` | Source of truth: title, body, sources, chapters, tags, and the built outputs |
| `description.txt` | The exact description sent to YouTube |
| `discord_announcement.txt` | The exact text posted to Discord (description minus links and tags) |
| `title_candidates.json` | The five scored title candidates and the duplicate check |

## Exact section order

```
<body blurb>

SOURCE STORIES
1. <post title> — u/<author> (r/<subreddit>)
<full post url>
2. ...

CHAPTERS
0:00 - Intro
M:SS - <story title>
...

Tags:
<up to 100 comma-separated tags>

Check out our other channels:
- The Crayon Diet: https://www.youtube.com/channel/UCjGjThM4mIAJpbqDts3PzBg
- Consciousness Protocol: https://www.youtube.com/channel/UCiFuFDmFYl1zVqiMMAQFn_w
- Deep Space Social Club: https://www.youtube.com/channel/UCyoCinlmSxBPkMBlN-4udMQ

Want to join the revolution? Join our Discord community for early access to brand new videos before they drop publicly and vote on which systemic giants Split Node should tackle next! Click here: https://discord.gg/RTjfPRHddB
```

Rules that must not be broken:

- **`SOURCE STORIES` comes from `story_*.json`** (`source_url`, `title`, `author`,
  `subreddit`). Never hand-type a Reddit link; never invent an author.
- **`CHAPTERS` timestamps are measured, not estimated.** They are derived from
  `render_manifest.json` by walking the real assembled timeline and summing each
  entry's probe duration. The first chapter is always `0:00 - Intro`, and every
  story title entry becomes its own chapter.
- **The `Tags:` block sits after the chapter markers** and carries the full bank
  (50–100 tags). Tags are chosen per channel via the `deleted-reddit-stories` bank in
  `../cross_channel_descriptions.py` — horror/Reddit vocabulary, never the Split Node
  documentary bank.
- **The `Check out our other channels:` block lists every other channel and never
  lists the current one.** Both links and names come from the shared channel registry,
  so they update automatically if a channel changes.
- **The Discord section is last, uses the exact wording above, and uses the community
  invite `https://discord.gg/RTjfPRHddB`** (the Crayon Diet invite used by the Crayon
  Lore pipeline; `YSdqKR4wVB` resolves to the same guild, `1518844076886327357`
  "The Crayon Diet [YT Automated]").
- **Total description must stay under 5,000 characters.** The builder trims tags
  first, then the body at a newline, and never drops a fixed section.

## Upload metadata

- `upload_tags` is a **different, smaller list from the description tag block**.
  YouTube's `tags` field is capped at 500 characters *including separators*, so
  `upload_tags()` keeps the highest-priority tags from the same bank until the budget
  (`UPLOAD_TAG_BUDGET = 480`) is spent. Typically ~25 tags.
- Title: five candidates are generated and scored by `make_episode_title.py`, deduped
  against the live Split Node uploads, and the highest-scoring unused one is chosen.
  Every candidate contains the phrase `Reddit Stories` and any number in it must match
  the real story count.
- Category `24` (Entertainment), `defaultLanguage: en`, `selfDeclaredMadeForKids: false`.
- Thumbnail: episode-specific Codex GPT Image 2 render, converted to JPEG under 2 MB
  before `thumbnails.set`.

## Discord announcement

The announcement is `discord_announcement.txt`: the body **plus the chapter list**, with
every link section and the whole tag block removed. The only link it carries is the
video URL, appended on its own line as `Watch it here: <url>`. This is produced by
`description_builder.discord_announcement()` and must never be hand-written, so the
description and the announcement can never disagree about the episode.

Announcements go to the Split Node channels in `../.env`
(`DISCORD_ANNOUNCE_CHANNELS`), posted by the **Split Node** bot
(`DISCORD_BOT_TOKEN`, application id `1532604029840920586`).

## Re-running

```
python python/make_episode_title.py    --episode episodes/episode_005
python python/description_builder.py   --episode episodes/episode_005
python python/upload_episode_canonical.py --episode episodes/episode_005
python python/announce_discord.py      --episode episodes/episode_005
```

All four are idempotent and safe to re-run. `--dry-run` on the upload and announce
steps prints exactly what would be sent without sending it.
