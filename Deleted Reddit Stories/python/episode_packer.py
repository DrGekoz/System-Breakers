"""Shared episode-length packer for the Deleted Reddit Stories queue.

Joe's rule (2026-10-09): every episode should land as close to ONE HOUR as
possible, and confessions episodes as close to TWO HOURS as possible. Before
this module the 5pm sweep appended EVERY newly discovered story to a single new
episode, which is how EP28/EP32/EP33 reached 5-7 hours and EP30 landed at 17
minutes. Length is now decided here, in one place, for:

  * `queue_admin.py repack`            - the authoring/refactor pass
  * `daily_story_delivery.py`          - auto-queued story submissions
  * `discover_confessions.py`          - scraped r/confessions episodes

Runtime arithmetic is the queue's own (see queue_admin.header): narration is
`words * 0.4 s` (150 wpm) and an episode adds OVERHEAD_S plus PER_STORY_S per
story. Targets are totals, not narration-only, so a 60-minute target is the
whole video.

WHY A PARTITION AND NOT A GREEDY FILL: the queue holds stories from 2 minutes to
50 minutes, so greedy filling leaves a long tail of near-empty episodes. A
balanced partition over the ORDERED list keeps the queue order (series parts stay
adjacent) while making every episode land close to the target.
"""
from __future__ import annotations

import math

NAR_MIN = 0.4          # seconds of narration per word (150 wpm)
OVERHEAD_S = 147       # intro + master title + outro + tune-in
PER_STORY_S = 28       # per-story card / transition cost

TARGET_STORIES_S = 3600.0        # 60 minutes
TARGET_CONFESSIONS_S = 7200.0    # 120 minutes

# Overshooting the target is worse than undershooting it: a short episode is a
# nuisance, a three-hour episode is a failed render. Used by the cost function.
OVERSHOOT_PENALTY = 2.5


def target_for_kind(kind: str) -> float:
    """Target TOTAL runtime in seconds for an episode of this kind."""
    return (TARGET_CONFESSIONS_S if str(kind).startswith("confessions")
            else TARGET_STORIES_S)


def est_seconds(items: list[dict]) -> float:
    """Estimated TOTAL runtime of an episode holding exactly these items."""
    words = sum(int(i.get("words") or 0) for i in items)
    return words * NAR_MIN + OVERHEAD_S + PER_STORY_S * len(items)


def _cost(size: float, target: float) -> float:
    dev = size - target
    return dev * dev * (OVERSHOOT_PENALTY if dev > 0 else 1.0)


def _series_key_of(item: dict) -> str | None:
    from queue_order import _parts_of
    return _parts_of(item)[1]


def as_blocks(items: list[dict]) -> list[list[dict]]:
    """Collapse an ordered item list into INDIVISIBLE blocks.

    A multipart story ("Part 1/2/3", "Pt1/2", "Chapter IV") becomes ONE block so
    the packer can never split it across episodes or reorder it - Joe's rule,
    2026-10-09: all parts of a story that exists stay in the same episode, in
    numeric order, even if that pushes the episode past its target.

    `queue_order.order_episode_parts` already normalises the parts into numeric
    order at the position of the first part, so siblings are contiguous here and
    a simple contiguous run is enough.
    """
    from queue_order import order_episode_parts, part_number, series_key

    ordered = order_episode_parts(list(items))
    blocks: list[list[dict]] = []
    i = 0
    while i < len(ordered):
        cur = ordered[i]
        key = _series_key_of(cur)
        if not key:
            blocks.append([cur])
            i += 1
            continue
        run = [cur]
        j = i + 1
        while j < len(ordered) and _series_key_of(ordered[j]) == key:
            run.append(ordered[j])
            j += 1
        blocks.append(run)
        i = j
    return blocks


def _block_seconds(block: list[dict]) -> float:
    """Runtime a block contributes to its episode (episode overhead excluded)."""
    return sum(int(i.get("words") or 0) for i in block) * NAR_MIN + PER_STORY_S * len(block)


def pack(items: list[dict], target: float) -> list[list[dict]]:
    """Split ORDERED items into contiguous groups, each as close to `target` as
    possible. Order is preserved; every group is non-empty.

    Items are first collapsed into atomic blocks (see `as_blocks`) so multipart
    stories travel together. A block longer than the target becomes its own group.
    """
    if not items:
        return []
    return pack_blocks(as_blocks(items), target)


def pack_blocks(blocks: list[list[dict]], target: float) -> list[list[dict]]:
    """The partition itself, over atomic blocks. Returns groups of ITEMS."""
    if not blocks:
        return []

    n = len(blocks)
    weights = [_block_seconds(b) for b in blocks]
    prefix = [0.0] * (n + 1)
    for i, w in enumerate(weights):
        prefix[i + 1] = prefix[i] + w

    def group_seconds(i: int, j: int) -> float:
        """Total runtime of blocks[i:j] (j exclusive)."""
        return prefix[j] - prefix[i] + OVERHEAD_S

    total = group_seconds(0, n)
    # The number of groups can never exceed the number of blocks.
    # When every block is oversized (e.g. 45-minute CreepyPasta
    # stories against a 60-minute target), total/target is far
    # larger than n, so the old lo/hi range sat entirely above n,
    # the k-loop broke on its first iteration, and the packer fell
    # back to a single group holding every block. Clamp to [1, n]
    # so the DP actually runs, and let oversized blocks become
    # their own episodes (Joe, 2026-10-15: one fandom story =
    # one video, even when it runs long).
    from queue_order import is_standalone_full_series
    exclusive = [any(is_standalone_full_series(item) for item in block)
                 for block in blocks]
    exclusive_count = sum(exclusive)
    lo = max(exclusive_count, max(1, min(n, int(total / target) - 2)))
    hi = max(lo, min(n, int(math.ceil(total / target)) + 3))

    best_cost, best_groups = None, None
    for k in range(lo, hi + 1):
        if k > n:
            break
        INF = float("inf")
        dp = [[INF] * (n + 1) for _ in range(k + 1)]
        back = [[0] * (n + 1) for _ in range(k + 1)]
        dp[0][0] = 0.0
        for g in range(1, k + 1):
            for j in range(g, n + 1):
                row = dp[g]
                for i in range(g - 1, j):
                    # A Full Series index entry is exactly one video; never
                    # combine its atomic story block with another block.
                    if any(exclusive[i:j]) and not (j == i + 1 and exclusive[i]):
                        continue
                    prev = dp[g - 1][i]
                    if prev == INF:
                        continue
                    c = prev + _cost(group_seconds(i, j), target)
                    if c < row[j]:
                        row[j] = c
                        back[g][j] = i
        if dp[k][n] == INF:
            continue
        if best_cost is None or dp[k][n] < best_cost:
            best_cost = dp[k][n]
            groups, j = [], n
            for g in range(k, 0, -1):
                i = back[g][j]
                groups.append(blocks[i:j])
                j = i
            best_groups = list(reversed(groups))

    if best_groups is None:                       # k loop found nothing usable
        best_groups = [blocks]
    # A block that is oversized on its own must never be merged
    # with a neighbour to "share" the overshoot: that would put
    # two full CreepyPasta stories in one video. Split any group
    # that holds more than one oversized block into one-block
    # groups so each long story keeps its own episode.
    split: list[list[list[dict]]] = []
    for group in best_groups:
        oversized_idx = [i for i, b in enumerate(group)
                          if _block_seconds(b) > target]
        if len(oversized_idx) <= 1:
            split.append(group)
            continue
        # Multiple oversized blocks landed together - separate them.
        cur: list[list[dict]] = []
        for i, b in enumerate(group):
            if i in oversized_idx:
                if cur:
                    split.append(cur)
                split.append([b])
                cur = []
            else:
                cur.append(b)
        if cur:
            split.append(cur)
    return [[item for block in group for item in block] for group in split]


def pack_for_kind(items: list[dict], kind: str) -> list[list[dict]]:
    return pack(items, target_for_kind(kind))


def describe_len(items: list[dict]) -> str:
    """'61m 20s' - the estimated total runtime, for logs and reports."""
    s = int(round(est_seconds(items)))
    return f"{s // 60}m {s % 60:02d}s"
