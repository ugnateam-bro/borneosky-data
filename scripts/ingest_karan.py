#!/usr/bin/env python3
"""
Sabah outage notices from SESB's posts on X and Facebook, read through karan.sabah.io → R2.

Usage:
  python scripts/ingest_karan.py              read the feed and upload notices/sesb-posts.json (only when KARAN_NOTICES is "on")
  python scripts/ingest_karan.py --dry-run    the same, but write to ./out/ only; works whether or not it is on

Does nothing until the repository variable KARAN_NOTICES is "on" (Settings > Secrets and variables > Actions >
Variables). Setting it to anything else switches the step off again at once, with no deploy. A failed run uploads
nothing: R2 keeps the last good file. Exits non-zero if the feed cannot be read or no longer has the expected shape.
What it does and why: docs/karan-notices.md.
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from borneosky import karan, status  # noqa: E402
from borneosky.config import run_main  # noqa: E402

OUT = Path(__file__).resolve().parent.parent / "out"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    if args.dry_run:
        def put_json(key, obj):
            path = OUT / key
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    else:
        from botocore.exceptions import BotoCoreError, ClientError

        from borneosky import r2

        def put_json(key, obj):
            try:
                r2.put_json(key, obj, cache_seconds=300)
            except (ClientError, BotoCoreError) as e:
                sys.exit(f"R2 upload of {key} failed: {type(e).__name__}. Check the R2 keys.")

    try:
        res = karan.run(put_json, karan.make_session())
    except karan.KaranError as e:
        sys.exit(f"karan.sabah.io: {e}")

    out = res["out"]
    counts = out.get("counts", {})
    status.detail(notices=res["notices"], newest_post=out.get("newest_published_utc"))
    print(f"  updated: {res['notices']} notices listed from {counts.get('entries', 0)} entries "
          f"({counts.get('skipped', 0)} unreadable, {counts.get('dropped_places', 0)} garbled place names left out, "
          f"{counts.get('cleaned_places', 0)} misread numbers cut off, "
          f"{counts.get('duplicates', 0)} repeats of the same announcement joined)")
    print(f"  newest SESB post karan has recorded: {out.get('newest_published_utc') or 'unknown'}")
    if res["source_stale"]:
        print("  WARNING: karan has recorded no new SESB post for more than a day")
        status.soft_fail(f"karan.sabah.io has recorded no new SESB post since {out.get('newest_published_utc')}: notices may be out of date")


if __name__ == "__main__":
    if not karan.enabled() and "--dry-run" not in sys.argv:
        print("  KARAN_NOTICES is not \"on\": SESB posts (via karan.sabah.io) are not switched on, skipping.")
    else:
        run_main(main, source=None if "--dry-run" in sys.argv else "sesb_posts")
