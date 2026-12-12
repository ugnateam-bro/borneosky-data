# Sabah outage notices from SESB's posts, read through karan.sabah.io (built and switched on 12 Dec 2026)

SESB's own outage portal (see `sesb-notices.md`) stopped getting new notices in early November 2026: the newest
notice in its files was created on 2 Nov, although the files are still rebuilt every day. SESB itself kept announcing
power cuts as pictures ("NOTIS PENUTUPAN BEKALAN") on its Facebook page `SESBCareline` and on X `@CarelineSesb`.
**karan.sabah.io** (a free open-data service by Kinabalu Coders, a volunteer group, not SESB) reads those posts, runs
text recognition on the pictures and publishes one JSON feed. This pipeline step reads that feed once an hour.

Why not read X ourselves: SESB posts about 48 times a day, which at X's pay-per-read price is about US$8 a month,
above the owner's US$5 cap (owner, 12 Dec 2026: too costly). Facebook cannot be read at all (its API is for page
admins only, and we never scrape it). karan.sabah.io already does the reading, for free.

## What runs

- `scripts/ingest_karan.py`, from the hourly workflow (step id `karan`), makes **one request an hour** to
  `https://karan.sabah.io/endpoint.incidents.json.php` (about 0.5 MB; the server allows caching for 5 minutes and sends
  no ETag, so there is nothing to ask politely with). `borneosky/karan.py` does the work.
- The feed has one entry per district and place over a rolling window of a few days, each with start, end (often
  missing), the ids of SESB's post on X and on Facebook, and when karan recorded the post. No purpose or title.
- Output, to R2: `notices/sesb-posts.json`, in the same shape as `notices/sesb.json` (schema 1): one notice per district
  with the same start and end (places joined), `src: "posts"`, `type` `planned` (has an end) or `unplanned` (no end time: a
  fault post), `post_x` and `post_fb` (digits only: the site builds the links from them), `published` (when karan
  recorded the first post), plus `credit` (karan.sabah.io, CC BY-SA 4.0) and `newest_published_utc` (the newest post karan
  has recorded: the nearest thing to "its files last changed").
- The same announcement read from both Facebook and X a minute apart is one notice. Place names that are only digits or
  stray letters (text recognition mistakes) are left out and counted. A village followed by a run of three or more digits
  ("Kampung Timbua 182" is really "1 & 2", the & read as an 8) loses the digits and keeps the village; numbers after
  LOT, NO, BLOK, JALAN and the like stay (`_tidy_place`, counted as `cleaned_places`).
- Kept: current, coming, or ended in the last 48 hours; a start more than 14 days back or 21 days ahead is a misreading.
- **The site merges the two sources** (`mergeSabah` in `src/lib/notices.ts`): SESB's portal list, then these notices on a
  third tab, "SESB's posts". The same work is counted once if the portal ever lists it again (same district, start within
  an hour).

## When it goes wrong

- A failed run (no answer, not JSON, no `meta`/`cron`, or more than 10% of entries unreadable) **uploads nothing**:
  R2 keeps the last good file, the step turns the run red, and `checked_utc` stops moving, so the site says "we last reached
  karan.sabah.io N hours ago".
- If karan has recorded no new SESB post for a day (`SOURCE_STALE_AFTER`), the run records a soft failure and the site says
  so on the board. karan is run by volunteers and went silent between December 2021 and 2026: never trust it more than its
  own freshness.
- `meta.json` gets a `sesb_posts` source ("SESB posts on Facebook and X (read by karan.sabah.io)", delayed after 6 hours).
- The site never says "No notices" for Sabah unless a list that is actually updating says so (`sabahHealth`): if SESB's
  portal has added nothing for 14 days and karan is stale, unavailable or off, the page says "Not updating" and "We can't
  list SESB's notices right now". That check also works with this step off, once `sesb.json` carries
  `newest_source_notice_utc` (added to `borneosky/sesb.py` on 12 Dec 2026).

## Switching on and off

- **Data:** repository Settings, Secrets and variables, Actions, **Variables**: `KARAN_NOTICES` = `on`. Anything else
  stops the step at once, with no deploy. R2 keeps the last file; delete `notices/sesb-posts.json` as well if karan.sabah.io or
  Kinabalu Coders ask us to stop.
- **Site:** `sesbPostsLive` in `src/lib/features.json` (needs `noticesLive`). It publishes the third tab, the credit and
  the legal wording (About, Terms) together. Switch the data variable on first so the file exists on day one; until it does,
  the board says "SESB's posts could not be read just now".
- Local run without R2: `python scripts/ingest_karan.py --dry-run` writes `out/notices/sesb-posts.json`. For the site:
  copy it into `private/public/dev-data/notices/` and open `/outages?s=sabah&k=power&devnotices` on the dev server.

## Licence and credit

karan.sabah.io says its work is "open source, open data" under **Creative Commons Attribution-ShareAlike 4.0**. We credit
karan.sabah.io (Kinabalu Coders) and the licence beside every list (and link to SESB's own post on each notice). Because
`notices/sesb-posts.json` is an adaptation of that data it is shared under the same licence: the Terms (section 6)
say so and except this one file from the bulk-download limit in section 8. SESB's announcements themselves belong to SESB.
No letter was sent to Kinabalu Coders; a courtesy note to them is sensible and costs nothing. No Facebook or X content
passes through our servers: karan's feed has ids and text of places only.

## Known limits

- Text recognition makes mistakes: a village number replaced by a few stray digits (cut off as above), dropped places, a missed post.
  Every notice links to SESB's own post so the picture can be checked; the page says so.
- A Paitan notice for 12 Dec seen on SESB's X account was not in the feed on 12 Dec (one spot check of two; the other, Beaufort
  14 Dec, matched exactly). Absence is never proof of no outage.
- Posts with no end time are fault posts; the same fault can be posted again later and is then listed twice.
- Share buttons are not offered for these notices (the share text says "SESB" is the source).
- The history recorder (`borneosky/history.py`) does not store this file.

## Tests

`python scripts/test_karan.py` (no network): the shape of a notice; credit and keys; places joined; ids digits-only; fault
posts; district names; garbled places; long lists; the window; freshness; failures write nothing; retries; format change;
byte-order mark; the switch; the User-Agent and one request per run. Site side: `npm run test:notices` (reading, merging,
health, switch, words in three languages) and `npm run test:legal`.
