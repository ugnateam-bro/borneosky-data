"""Sabah outage notices from SESB's own posts on X and Facebook → R2, read through karan.sabah.io.

SESB's outage portal (borneosky/sesb.py) stopped getting new notices in early November 2026, while SESB itself kept
announcing power cuts as pictures on its Facebook page (SESBCareline) and on X (@CarelineSesb). karan.sabah.io, a free
open-data service by Kinabalu Coders (a volunteer group, not SESB), reads those posts, runs text recognition on the
pictures and publishes the result as one JSON feed:

  https://karan.sabah.io/endpoint.incidents.json.php
    {"meta": {...}, "cron": {"<DISTRICT>-<id>": {"loc_main": district, "loc_area": place,
                                                 "blocks": [{"start": unix, "end": unix or null,
                                                             "x_post_id": ..., "fb_post_id": ..., "ID.start": {...}}]}}}

One entry per place, over a rolling window of a few days. This module turns that into one small file, in the shape the
site already reads for SESB's portal notices (one notice per district, start and end, with the places joined), plus
what the site needs to be honest about it:

  notices/sesb-posts.json   the notices, when we last got an answer, and when karan last recorded a post

The site reads that file. It never reads karan.sabah.io.

Why this is a separate file and not part of notices/sesb.json: it is a third party's reading of SESB's posts (text
recognition makes mistakes), not SESB's own list, and the site says so on every notice. It has no title or purpose, only
time and place. A notice with no end time is a fault post ("supply interrupted at ..."), and the site treats it like
Sarawak Energy's faults: listed as in progress for a while, never "restored".

Licence: karan.sabah.io states its data is open under Creative Commons Attribution-ShareAlike 4.0. The file carries the
credit (`credit`), and the site shows it beside every notice from this file. The file is an adaptation, so it is kept
under the same licence (see docs/karan-notices.md).

How we behave: one request an hour (the feed is about 0.5 MB and has no ETag to ask politely with), an identifying
User-Agent, and the shape is checked on every download: a change of shape fails the run and keeps the last good file,
and so does any error. Not switched on until the repository variable KARAN_NOTICES is "on".
"""

import hashlib
import json
import os
import re
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import requests

from .config import user_agent
from .sesb import NO_AREAS, clean, normalise_area

HOME_URL = "https://karan.sabah.io/"
FEED_URL = "https://karan.sabah.io/endpoint.incidents.json.php"
LICENCE_URL = "https://creativecommons.org/licenses/by-sa/4.0/"
OUT_KEY = "notices/sesb-posts.json"
SCHEMA = 1

LOCAL = ZoneInfo("Asia/Kuching")            # Malaysia time, UTC+8
KEEP_AFTER_END = timedelta(hours=48)        # a finished notice stays listed for two days, as SESB's own do
OPEN_AFTER_START = timedelta(hours=12)      # a post with no end time stays listed this long (same rule the site applies)
FUTURE_LIMIT = timedelta(days=21)           # a start further ahead than this is a misreading
PAST_LIMIT = timedelta(days=14)             # ... and so is one this far back
DUPLICATE_WITHIN = 600                      # seconds: one announcement read from both Facebook and X
SOURCE_STALE_AFTER = timedelta(hours=24)    # SESB posts around the clock; a day without a new post is karan standing still
MAX_PLACES = 1500
TIMEOUT = 60
ATTEMPTS = 3

# Facebook and X ids are digits only; the site builds a link from them, so nothing else is accepted.
_DIGITS = re.compile(r"^\d{6,25}$")
_POST_TIME = re.compile(r"\[(\d{9,11})-")           # "[1796951534-SESBCareline/posts/..." : when karan recorded the post


class KaranError(Exception):
    """karan.sabah.io could not be read, or its feed no longer looks the way this module expects."""


def enabled() -> bool:
    """The step runs only when the repository variable KARAN_NOTICES is "on" (a kill switch that needs no deploy)."""
    return os.environ.get("KARAN_NOTICES", "").strip().lower() in ("on", "1", "true", "yes")


def make_session() -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": user_agent(), "Accept": "application/json"})
    return s


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _local_iso(ts: int) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).astimezone(LOCAL).isoformat()


# ── Reading the feed ──────────────────────────────────────────────────────

def fetch(session) -> bytes:
    """The feed. Anything but a 200 is retried where asking again can help, then raises KaranError."""
    problem = "no answer"
    for attempt in range(ATTEMPTS):
        try:
            r = session.get(FEED_URL, timeout=TIMEOUT)
        except requests.RequestException as e:
            problem = type(e).__name__
        else:
            if r.status_code == 200:
                return r.content
            problem = f"HTTP {r.status_code}"
            if r.status_code < 500 and r.status_code != 429:
                break                                   # a client error will not get better by asking again
        if attempt + 1 < ATTEMPTS:
            time.sleep(2 * (attempt + 1))
    raise KaranError(f"feed: {problem}")


def parse_feed(content: bytes) -> tuple[dict, list]:
    """(meta, entries). A different top-level shape is an error, never "no notices"."""
    try:
        data = json.loads(content.decode("utf-8-sig"))
    except ValueError:
        raise KaranError("feed: not JSON") from None
    meta = data.get("meta") if isinstance(data, dict) else None
    cron = data.get("cron") if isinstance(data, dict) else None
    if not isinstance(meta, dict) or not isinstance(cron, (dict, list)):
        raise KaranError("feed: no 'meta' and 'cron'")
    entries = list(cron.values()) if isinstance(cron, dict) else list(cron)
    return meta, entries


# ── One notice ────────────────────────────────────────────────────────────

def _int(v) -> int | None:
    """A unix time as a whole number of seconds in a sensible range, else None. karan writes them as strings."""
    try:
        n = int(float(v))
    except (TypeError, ValueError, OverflowError):
        return None
    return n if 1_500_000_000 < n < 2_500_000_000 else None


def _post_id(v) -> str | None:
    s = str(v).strip() if v not in (None, False, "") else ""
    return s if _DIGITS.match(s) else None


def _recorded(block: dict) -> int | None:
    """When karan recorded the post, from the id it keeps for it; else when X says the post was made."""
    start_id = block.get("ID.start") if isinstance(block.get("ID.start"), dict) else {}
    m = _POST_TIME.search(str(start_id.get("fbid") or ""))
    if m and _int(m.group(1)):
        return int(m.group(1))
    x = _post_id(block.get("x_post_id"))
    if x:                                               # X's ids carry their time: milliseconds since 2010-11-04, in the high bits
        return _int(((int(x) >> 22) + 1288834974657) // 1000)
    return None


# A village with a numbered part is announced as "Kampung Timbua 1 & 2". Text recognition reads the "&" (and a comma) as
# a digit, so it arrives as "Kampung Timbua 182" or "... 14283". A run of three or more digits after a name is not a real
# number there (except after the words below, where one is), so the run is cut off and the village name is kept.
_NUMBERED_WORDS = {"LOT", "NO", "NOMBOR", "PT", "BLOK", "KM", "PETI", "JALAN", "LORONG", "BATU", "FASA", "PHASE"}


def _tidy_place(name: str) -> tuple[str, bool]:
    m = re.fullmatch(r"(.*[A-Za-z])\s+\d{3,}", name)
    if not m:
        return name, False
    rest = m.group(1)
    if rest.split()[-1].upper().rstrip(".") in _NUMBERED_WORDS:
        return name, False
    return rest, True


def _good_place(name: str) -> bool:
    """Text recognition now and then makes a place of a number or a stray letter: those are left out."""
    return len(re.findall(r"[A-Za-z]", name)) >= 3


def build(entries: list, now: datetime) -> tuple[list, dict, int | None]:
    """The notices worth listing at `now` (oldest start first), counts for the status line, and the newest time karan
    recorded a post. Entries of one district with the same start and end are one notice with the places joined."""
    counts = {"entries": 0, "notices": 0, "skipped": 0, "dropped_places": 0, "duplicates": 0, "cleaned_places": 0}
    groups: dict[tuple, dict] = {}
    newest = None
    for entry in entries:
        blocks = entry.get("blocks") if isinstance(entry, dict) else None
        district = normalise_area(clean(entry.get("loc_main"))) if isinstance(entry, dict) else ""
        place = clean(entry.get("loc_area")) if isinstance(entry, dict) else ""
        if not isinstance(blocks, list):
            counts["skipped"] += 1
            continue
        for block in blocks:
            counts["entries"] += 1
            if not isinstance(block, dict):
                counts["skipped"] += 1
                continue
            rec = _recorded(block)
            if rec and (newest is None or rec > newest):
                newest = rec
            start, end = _int(block.get("start")), _int(block.get("end"))
            if not district or start is None:
                counts["skipped"] += 1
                continue
            if end is not None and end <= start:
                end = None                              # a misreading: treated as "no end time stated"
            when = datetime.fromtimestamp(start, timezone.utc)
            if when > now + FUTURE_LIMIT or when < now - PAST_LIMIT:
                counts["skipped"] += 1
                continue
            last = datetime.fromtimestamp(end, timezone.utc) if end is not None else when + OPEN_AFTER_START
            if last < now - KEEP_AFTER_END:
                continue                                # long finished: not listed, and not counted as a problem
            g = groups.setdefault((district, start, end), {"places": [], "x": Counter(), "fb": Counter(), "rec": rec})
            place, was_cut = _tidy_place(place)
            if was_cut:
                counts["cleaned_places"] += 1
            if place.upper() in NO_AREAS or not _good_place(place):
                counts["dropped_places"] += 1
            elif place not in g["places"]:
                g["places"].append(place)
            for key, field in (("x", "x_post_id"), ("fb", "fb_post_id")):
                pid = _post_id(block.get(field))
                if pid:
                    g[key][pid] += 1
            if rec and (g["rec"] is None or rec < g["rec"]):
                g["rec"] = rec                          # the first post that announced it
    # The same announcement is often read twice, once from Facebook and once from X, a minute or so apart: one notice.
    # (Same district, same places, same end, start within ten minutes.)
    merged: list[tuple] = []
    for key in sorted(groups, key=lambda k: (k[0], ", ".join(groups[k]["places"]), k[2] is None, k[2] or 0, k[1])):
        district, start, end = key
        g = groups[key]
        last = merged[-1] if merged else None
        if last and last[0] == district and last[3]["places"] == g["places"] and last[2] == end and abs(start - last[1]) <= DUPLICATE_WITHIN:
            for field in ("x", "fb"):
                last[3][field].update(g[field])
            if g["rec"] and (last[3]["rec"] is None or g["rec"] < last[3]["rec"]):
                last[3]["rec"] = g["rec"]
            counts["duplicates"] += 1
            continue
        merged.append((district, start, end, g))
    notices = []
    for district, start, end, g in merged:
        text = ", ".join(g["places"])
        cut = len(text) > MAX_PLACES
        if cut:
            head = text[:MAX_PLACES]
            stop = head.rfind(",")
            text = (head[:stop] if stop > MAX_PLACES // 2 else head).rstrip(" ,;")
        n = {
            "id": hashlib.sha1(f"posts|{district}|{start}|{end}".encode()).hexdigest()[:10],
            "type": "planned" if end is not None else "unplanned",
            "src": "posts",
            "area": district,
            "start": _local_iso(start),
            "end": _local_iso(end) if end is not None else None,
            "kind": "other",
            "places": text,
            "published": _iso(datetime.fromtimestamp(g["rec"], timezone.utc)) if g["rec"] else None,
        }
        if cut:
            n["places_cut"] = True
        if g["x"]:
            n["post_x"] = g["x"].most_common(1)[0][0]
        if g["fb"]:
            n["post_fb"] = g["fb"].most_common(1)[0][0]
        notices.append(n)
    notices.sort(key=lambda n: (n["start"], n["area"], n["id"]))
    counts["notices"] = len(notices)
    return notices, counts, newest


def source_is_stale(out: dict, now: datetime) -> bool:
    """karan has recorded no new SESB post for a day: our copy is only as good as theirs."""
    newest = out.get("newest_published_utc")
    return not newest or now - datetime.fromisoformat(newest.replace("Z", "+00:00")) > SOURCE_STALE_AFTER


# ── One run ───────────────────────────────────────────────────────────────

def run(put_json, session, now: datetime | None = None) -> dict:
    """Read the feed and rebuild notices/sesb-posts.json. On any failure nothing is written (R2 keeps the last good
    file) and KaranError is raised. Returns what happened, for the status line."""
    now = now or datetime.now(timezone.utc)
    meta, entries = parse_feed(fetch(session))
    notices, counts, newest = build(entries, now)
    total = counts["entries"] + counts["skipped"]
    if counts["skipped"] > max(5, total // 10):
        raise KaranError(f"{counts['skipped']} of {total} entries could not be read: the feed format may have changed")
    out = {
        "schema": SCHEMA,
        "provider": "sesb_posts",
        "name": "SESB's posts on Facebook and X, read by karan.sabah.io",
        "source_url": HOME_URL,
        "generated_utc": _iso(now),
        "checked_utc": _iso(now),
        # The nearest thing karan has to "its files last changed": the newest SESB post it has recorded.
        "source_changed_utc": _iso(datetime.fromtimestamp(newest, timezone.utc)) if newest else None,
        "newest_published_utc": _iso(datetime.fromtimestamp(newest, timezone.utc)) if newest else None,
        "counts": counts,
        "credit": {"name": "karan.sabah.io (Kinabalu Coders)", "url": HOME_URL,
                   "licence": "CC BY-SA 4.0", "licence_url": LICENCE_URL},
        "notices": notices,
    }
    put_json(OUT_KEY, out)
    return {"result": "updated", "notices": len(notices), "counts": counts, "source_stale": source_is_stale(out, now), "out": out}
