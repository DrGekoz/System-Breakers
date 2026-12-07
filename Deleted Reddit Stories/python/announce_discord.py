"""Announce a Deleted Reddit Stories episode through Hermes as GEKZ.

The announcement text is the canonical description minus every link section and
the tag block (see `description_builder.discord_announcement`). The upload URL
is appended as the only link the post carries. Hermes sends through the active
profile; the existing DRS Discord reader verifies exact message-ID/content read-back.

    python python/announce_discord.py --episode episodes/episode_005
    python python/announce_discord.py --episode episodes/episode_005 --channel 1532603486829547680
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve()
ROOT = HERE.parents[1]
SHARED = ROOT.parent
if str(SHARED) not in sys.path:
    sys.path.insert(0, str(SHARED))

# Reuse the verified Discord REST helper rather than re-implementing it.
sys.path.insert(0, str(SHARED))
import discord_bot as db  # noqa: E402
import description_builder as description_builder  # noqa: E402

DISCORD_LIMIT = 2000


def _save_receipt(path: Path, text: str, receipts: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps({"text": text, "receipts": receipts,
                               "updated_utc": datetime.now(timezone.utc).isoformat()},
                              indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def build_text(ep: Path) -> str:
    announcement = ep / "discord_announcement.txt"
    if announcement.exists():
        text = announcement.read_text(encoding="utf-8").strip()
    else:
        meta = json.loads((ep / "description_meta.json").read_text(encoding="utf-8"))
        text = str(meta.get("discord_announcement") or "").strip()
    if not text:
        raise SystemExit("no discord announcement text available")
    try:
        description_builder.validate_description_body(description_builder.scrub_prompt_leaks(text))
    except ValueError as exc:
        raise SystemExit(f"refusing Discord announcement: {exc}") from exc
    result = ep / "youtube_upload_result.json"
    if result.exists():
        url = json.loads(result.read_text(encoding="utf-8")).get("url")
        if url:
            text = f"{text}\n\n{url}"
    if len(text) > DISCORD_LIMIT:
        chapters = text.partition("\n\nCHAPTERS\n")
        if chapters[1] and url:
            # Keep only the description body plus the bare video link - no
            # commentary, no "watch it here" framing, nothing about production.
            text = chapters[0].rstrip() + "\n\n" + url
        if len(text) > DISCORD_LIMIT:
            raise SystemExit(f"announcement is {len(text)} characters; Discord limit is {DISCORD_LIMIT}")
    return text


def _send_with_hermes(channel_id: str, text: str, run=subprocess.run) -> dict:
    """Send as the active Hermes profile (GEKZ), never via the project bot token."""
    channel_id = str(channel_id).strip()
    if not re.fullmatch(r"[0-9]{15,22}", channel_id):
        raise ValueError(f"Hermes Discord sends require a numeric channel ID, got {channel_id!r}")
    roaming = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    hermes_bat = roaming / "uv" / "tools" / "hermes-agent" / "Scripts" / "hermes.bat"
    if not hermes_bat.is_file():
        raise FileNotFoundError(f"Hermes send CLI not found: {hermes_bat}")
    if os.name != "nt":
        raise RuntimeError("The configured Hermes CLI launcher is Windows-only.")
    # Ran through `cmd /c call "<bat>" ...` the quoted path arrived escaped and
    # cmd answered "'\"C:\\...\\hermes.bat\"' is not recognized", so every
    # announcement failed with a bare exit 1. Invoking the launcher directly
    # (no `call`, no /s) works.
    completed = run(
        [str(hermes_bat), "send", "--to", f"discord:{channel_id}", "--file", "-", "--json"],
        input=text, capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=180, check=False,
    )
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "Hermes send failed")[-600:]
        detail = "Hermes send failed; stderr suppressed to avoid leaking credentials."
        raise RuntimeError(f"Hermes send exit {completed.returncode}: {detail}")
    try:
        response = json.loads(completed.stdout)
    except json.JSONDecodeError as exc:
        # The launcher can print a line or two of its own (startup notice, update
        # banner) around the result, so scan for the last JSON object instead of
        # demanding the whole stdout be JSON. The confirmation fields below are
        # still mandatory, and a run without them is still refused.
        response = None
        decoder = json.JSONDecoder()
        for index in range(len(completed.stdout) - 1, -1, -1):
            if completed.stdout[index] != "{":
                continue
            try:
                candidate, _ = decoder.raw_decode(completed.stdout[index:])
            except json.JSONDecodeError:
                continue
            if isinstance(candidate, dict):
                response = candidate
                break
        if response is None:
            raise RuntimeError(
                "Hermes send returned non-JSON output; refusing to mark announcement delivered."
            ) from exc
    reported_target = str(response.get("chat_id") or response.get("target_chat_id") or "")
    if reported_target.startswith("discord:"):
        reported_target = reported_target.split(":", 1)[1]
    message_id = str(response.get("message_id") or response.get("id") or "")
    if response.get("success") is not True or reported_target != channel_id or not message_id:
        raise RuntimeError("Hermes did not confirm success, the target chat ID, and a message ID.")
    return {"message_id": message_id, "channel_id": channel_id, "response": response}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--episode", required=True)
    ap.add_argument("--channel", action="append", help="override announce channel(s)")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    ep = Path(args.episode).resolve()
    text = build_text(ep)
    channels = args.channel or db._load_channels()
    if not channels:
        raise SystemExit("no DISCORD_ANNOUNCE_CHANNELS configured in ../.env")
    print(json.dumps({"channels": channels, "chars": len(text)}, indent=2))
    print("---- preview ----")
    print(text)
    print("-----------------")
    if args.dry_run:
        return 0
    receipt_path = ep / "discord_announcement_result.json"
    previous = {}
    if receipt_path.exists():
        try:
            old = json.loads(receipt_path.read_text(encoding="utf-8"))
            if old.get("text") == text:
                previous = {str(row.get("channel")): row
                            for row in old.get("receipts", []) if isinstance(row, dict)}
        except Exception:
            previous = {}
    receipts = []
    for channel in channels:
        resolved = db.resolve_channel(channel)
        prior = previous.get(str(channel))
        if (resolved and prior and prior.get("ok") is True
                and prior.get("message_id") and prior.get("channel_id") == resolved):
            remote = db.get_message(resolved, str(prior["message_id"]))
            if remote.get("id") == prior["message_id"] and remote.get("content") == text:
                receipts.append(prior)
                print(f"[DISCORD] {channel}: verified prior delivery, preserving receipt", flush=True)
                _save_receipt(receipt_path, text, receipts)
                continue
        if not resolved:
            receipts.append({"channel": channel, "ok": False, "error": "unresolved"})
            _save_receipt(receipt_path, text, receipts)
            continue
        existing = db.find_recent_message(resolved, text)
        if existing.get("id"):
            receipts.append({"channel": channel, "channel_id": resolved, "ok": True,
                             "message_id": existing["id"], "sender": "existing exact post", "error": None})
            print(f"[DISCORD] {channel}: recovered exact existing post", flush=True)
            _save_receipt(receipt_path, text, receipts)
            continue
        try:
            sent = _send_with_hermes(str(resolved), text)
            message_id = sent["message_id"]
            remote = db.get_message(resolved, str(message_id)) if message_id else {}
            exact = bool(message_id and remote.get("id") == message_id
                         and remote.get("content") == text)
            receipts.append({
                "channel": channel, "channel_id": resolved,
                "ok": exact,
                "message_id": message_id,
                "sender": "Hermes GEKZ",
                "error": None if exact else (remote.get("message") or "read-back missing or content mismatch"),
            })
        except Exception as exc:
            receipts.append({"channel": channel, "channel_id": resolved, "ok": False,
                             "error": f"{type(exc).__name__}: {str(exc)[:300]}"})
        _save_receipt(receipt_path, text, receipts)
    print(json.dumps(receipts, indent=2))
    return 0 if all(r["ok"] for r in receipts) else 1


if __name__ == "__main__":
    raise SystemExit(main())
