#!/usr/bin/env python3
"""Checks for borneosky/karan.py with made-up answers shaped like karan.sabah.io's feed. No network, no R2:
    python scripts/test_karan.py
Places and districts are invented ("Contoh", "Ujian"); nothing here is a real post."""

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from borneosky import karan  # noqa: E402

karan.time.sleep = lambda s: None          # retries should not slow the checks

NOW = datetime(2026, 12, 12, 2, 0, tzinfo=timezone.utc)                 # 10:00 in Malaysia, Saturday 12 Dec
T = lambda h, m=0, day=12: int(datetime(2026, 12, day, h, m, tzinfo=timezone.utc).timestamp())   # unix time, UTC


def block(start, end, x="2131200000000000001", fb="1600000000000001", rec=None, **extra):
    rec = rec if rec is not None else (start if start is not None else T(1)) - 3600
    b = {"ID.start": {"uuid": f"1-[{rec}-SESBCareline/posts/{fb}/photo/1]", "inid": "1", "fbid": f"[{rec}-SESBCareline/posts/{fb}/photo/1]"},
         "start": str(start) if start is not None else None, "end": str(end) if end is not None else None,
         "sources": ["x", "facebook"], "x_post_id": x, "fb_post_id": fb, "duration": False}
    b.update(extra)
    return b


def entry(district, place, *blocks):
    return {"loc_id": "1", "loc_main": district, "loc_area": place, "blocks": list(blocks)}


def feed(*entries, meta=None):
    cron = {f"{e['loc_main']}-{i}": e for i, e in enumerate(entries)}
    return json.dumps({"meta": meta or {"now": T(2), "count.raw": len(entries)}, "cron": cron}).encode()


class Resp:
    def __init__(self, status=200, body=b""):
        self.status_code, self.content = status, body


class Session:
    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []

    def get(self, url, headers=None, timeout=None):
        self.calls.append(url)
        a = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(a, Exception):
            raise a
        return a


class Store:
    def __init__(self):
        self.objs, self.puts = {}, 0

    def put(self, key, obj):
        self.objs[key] = json.loads(json.dumps(obj))
        self.puts += 1


def go(session, now=NOW):
    store = Store()
    return karan.run(store.put, session, now=now), store


def ok(*entries, **kw):
    return Session(Resp(200, feed(*entries, **kw)))


# ── One notice ────────────────────────────────────────────────────────────

def test_a_notice_in_the_shape_the_site_reads():
    res, store = go(ok(entry("TAWAU", "KAMPUNG CONTOH", block(T(1), T(7), x="2131200000000000001", fb="1600000000000001"))))
    out = store.objs[karan.OUT_KEY]
    assert res["result"] == "updated" and res["notices"] == 1 and store.puts == 1
    n = out["notices"][0]
    assert n["type"] == "planned" and n["src"] == "posts" and n["kind"] == "other"
    assert n["area"] == "Tawau"
    assert n["start"] == "2026-12-12T09:00:00+08:00" and n["end"] == "2026-12-12T15:00:00+08:00"
    assert n["places"] == "KAMPUNG CONTOH"
    assert n["post_x"] == "2131200000000000001" and n["post_fb"] == "1600000000000001"
    assert n["published"] == "2026-12-12T00:00:00Z"
    assert len(n["id"]) == 10
    assert "title" not in n, "a third party's reading has no SESB title to show"


def test_the_file_says_whose_reading_it_is():
    _, store = go(ok(entry("TAWAU", "KAMPUNG CONTOH", block(T(1), T(7)))))
    out = store.objs[karan.OUT_KEY]
    assert out["schema"] == 1 and out["provider"] == "sesb_posts" and out["source_url"] == "https://karan.sabah.io/"
    assert out["credit"]["licence"] == "CC BY-SA 4.0" and "karan.sabah.io" in out["credit"]["name"]
    assert out["generated_utc"] == out["checked_utc"] == "2026-12-12T02:00:00Z"
    assert out["newest_published_utc"] == out["source_changed_utc"] == "2026-12-12T00:00:00Z"
    assert set(out) == {"schema", "provider", "name", "source_url", "generated_utc", "checked_utc", "source_changed_utc",
                        "newest_published_utc", "counts", "credit", "notices"}
    assert set(out["counts"]) == {"entries", "notices", "skipped", "dropped_places", "duplicates", "cleaned_places"}


def test_places_of_one_district_with_the_same_times_become_one_notice():
    res, store = go(ok(entry("RANAU", "KG ALPHA", block(T(1), T(7))), entry("RANAU", "KG BETA", block(T(1), T(7))),
                       entry("RANAU", "KG ALPHA", block(T(1), T(7))), entry("RANAU", "KG GAMMA", block(T(2), T(8)))))
    ns = store.objs[karan.OUT_KEY]["notices"]
    assert len(ns) == 2
    one = next(n for n in ns if n["start"].startswith("2026-12-12T09:00"))
    assert one["places"] == "KG ALPHA, KG BETA", "the same place twice is listed once"


def test_one_announcement_read_from_facebook_and_from_x_is_one_notice():
    a = block(T(1, 52), None, x=None, fb="1600000000000001")
    b = block(T(1, 53), None, x="2131200000000000009", fb=None)
    res, store = go(ok(entry("TAWAU", "KG ONE", a), entry("TAWAU", "KG ONE", b)))
    ns = store.objs[karan.OUT_KEY]["notices"]
    assert len(ns) == 1 and res["counts"]["duplicates"] == 1
    assert ns[0]["post_fb"] == "1600000000000001" and ns[0]["post_x"] == "2131200000000000009", "both links are kept"
    assert ns[0]["start"] == "2026-12-12T09:52:00+08:00", "the earlier start"
    # Different places, a different end, or more than ten minutes apart: not the same announcement.
    for other in (entry("TAWAU", "KG TWO", block(T(1, 53), None)), entry("TAWAU", "KG ONE", block(T(1, 53), T(5))), entry("TAWAU", "KG ONE", block(T(2, 5), None))):
        _, store = go(ok(entry("TAWAU", "KG ONE", a), other))
        assert len(store.objs[karan.OUT_KEY]["notices"]) == 2, other
    # Another district is never merged.
    _, store = go(ok(entry("TAWAU", "KG ONE", a), entry("KUNAK", "KG ONE", b)))
    assert len(store.objs[karan.OUT_KEY]["notices"]) == 2


def test_the_post_ids_are_the_commonest_and_digits_only():
    b1, b2, b3 = (block(T(1), T(7), x="2131200000000000001", fb="1600000000000001"),
                  block(T(1), T(7), x="2131200000000000001", fb="1600000000000001"),
                  block(T(1), T(7), x="javascript:alert(1)", fb="1600000000000009"))
    _, store = go(ok(entry("TAWAU", "A PLACE", b1), entry("TAWAU", "B PLACE", b2), entry("TAWAU", "C PLACE", b3)))
    n = store.objs[karan.OUT_KEY]["notices"][0]
    assert n["post_x"] == "2131200000000000001" and n["post_fb"] == "1600000000000001"
    _, store = go(ok(entry("TAWAU", "A PLACE", block(T(1), T(7), x="not-a-number", fb=False))))
    n = store.objs[karan.OUT_KEY]["notices"][0]
    assert "post_x" not in n and "post_fb" not in n, "no link is made from anything but digits"


def test_a_post_with_no_end_time_is_a_fault_post():
    _, store = go(ok(entry("BEAUFORT", "JALAN CONTOH", block(T(0, 50), None))))
    n = store.objs[karan.OUT_KEY]["notices"][0]
    assert n["type"] == "unplanned" and n["end"] is None
    # An end that is not after the start is a misreading: the same.
    _, store = go(ok(entry("BEAUFORT", "JALAN CONTOH", block(T(3), T(2)))))
    n = store.objs[karan.OUT_KEY]["notices"][0]
    assert n["type"] == "unplanned" and n["end"] is None


def test_district_names():
    _, store = go(ok(entry("W.P. LABUAN", "TAMAN CONTOH", block(T(1), T(7))), entry("KOTA KINABALU", "TAMAN UJIAN", block(T(1), T(7)))))
    assert sorted(n["area"] for n in store.objs[karan.OUT_KEY]["notices"]) == ["Kota Kinabalu", "Labuan"]


def test_garbled_places_are_left_out_and_counted():
    res, store = go(ok(entry("TAWAU", "182", block(T(1), T(7))), entry("TAWAU", "1, 28, 3", block(T(1), T(7))),
                       entry("TAWAU", "NIL", block(T(1), T(7))), entry("TAWAU", "KG REAL", block(T(1), T(7)))))
    n = store.objs[karan.OUT_KEY]["notices"][0]
    assert n["places"] == "KG REAL"
    assert res["counts"]["dropped_places"] == 3


def test_a_misread_number_after_a_village_is_cut_off_but_real_numbers_stay():
    # "Kampung Timbua 1 & 2" is read as "182", "1, 2 & 3" as "14283": the village is right, the number is not.
    names = ["KAMPUNG TIMBUA 182", "KAMPUNG PAHU PINAWANTAN 14283", "KAMPUNG MERIDI 1", "TAMAN FASA 2", "KAMPUNG LOHAN SKIM 2",
             "LOT 1234", "JALAN 1234", "BATU 12"]
    res, store = go(ok(*[entry("RANAU", n, block(T(1), T(7))) for n in names]))
    got = store.objs[karan.OUT_KEY]["notices"][0]["places"].split(", ")
    assert got == ["KAMPUNG TIMBUA", "KAMPUNG PAHU PINAWANTAN", "KAMPUNG MERIDI 1", "TAMAN FASA 2", "KAMPUNG LOHAN SKIM 2",
                   "LOT 1234", "JALAN 1234", "BATU 12"], got
    assert res["counts"]["cleaned_places"] == 2
    # Once cut, the same village from two lines is listed once.
    _, store = go(ok(entry("RANAU", "KAMPUNG TIMBUA 182", block(T(1), T(7))), entry("RANAU", "KAMPUNG TIMBUA", block(T(1), T(7)))))
    assert store.objs[karan.OUT_KEY]["notices"][0]["places"] == "KAMPUNG TIMBUA"


def test_a_very_long_list_is_cut_at_a_place():
    es = [entry("TAWAU", f"KAMPUNG NOMBOR {i:04d} CONTOH", block(T(1), T(7))) for i in range(200)]
    _, store = go(ok(*es))
    n = store.objs[karan.OUT_KEY]["notices"][0]
    assert n["places_cut"] is True and len(n["places"]) <= karan.MAX_PLACES and not n["places"].endswith(",")
    assert n["places"].rsplit(", ", 1)[-1].endswith("CONTOH"), "cut between places, not in the middle of one"


# ── The window ────────────────────────────────────────────────────────────

def test_window_order_and_what_is_left_out():
    es = [
        entry("TAWAU", "CURRENT", block(T(1), T(5))),                                        # in progress now
        entry("TAWAU", "COMING", block(T(0, 0, 14), T(6, 0, 14))),                             # two days ahead
        entry("TAWAU", "ENDED YESTERDAY", block(T(1, 0, 11), T(5, 0, 11))),                    # ended 21 hours ago: still listed
        entry("TAWAU", "LONG GONE", block(T(1, 0, 8), T(5, 0, 8))),                            # ended four days ago
        entry("TAWAU", "NO END, OLD", block(T(1, 0, 9), None)),                                # a fault post from three days ago
        entry("TAWAU", "NO END, NEW", block(T(1, 30), None)),
        entry("TAWAU", "FAR AHEAD", block(T(1, 0, 12) + 40 * 86400, T(5, 0, 12) + 40 * 86400)),  # a misreading
    ]
    res, store = go(ok(*es))
    names = [n["places"] for n in store.objs[karan.OUT_KEY]["notices"]]
    starts = [n["start"] for n in store.objs[karan.OUT_KEY]["notices"]]
    assert starts == sorted(starts), "oldest start first"
    assert set(names) == {"ENDED YESTERDAY", "CURRENT", "NO END, NEW", "COMING"}, names
    assert res["counts"]["skipped"] == 1, "only the impossible start is a problem; old notices are simply not listed"


def test_a_start_that_cannot_be_read_is_counted():
    res, _ = go(ok(entry("TAWAU", "OK ONE", block(T(1), T(7))), entry("TAWAU", "NO START", block(None, T(7)))))
    assert res["counts"]["skipped"] == 1 and res["notices"] == 1


# ── Freshness ─────────────────────────────────────────────────────────────

def test_newest_post_is_when_the_site_says_karan_last_heard_from_sesb():
    es = [entry("TAWAU", "A", block(T(1), T(7), rec=T(0, 10))), entry("TAWAU", "B", block(T(3), T(9), rec=T(1, 45)))]
    res, store = go(ok(*es))
    assert store.objs[karan.OUT_KEY]["newest_published_utc"] == "2026-12-12T01:45:00Z"
    assert res["source_stale"] is False


def test_a_day_without_a_new_post_is_reported():
    old = NOW - timedelta(hours=30)
    res, store = go(ok(entry("TAWAU", "A", block(T(1), T(7), rec=int(old.timestamp())))))
    assert res["source_stale"] is True
    # A feed with no post at all, or only old ones, is stale too: never "all quiet".
    res, store = go(ok())
    assert res["source_stale"] is True and store.objs[karan.OUT_KEY]["notices"] == []
    assert store.objs[karan.OUT_KEY]["newest_published_utc"] is None


def test_the_time_of_a_post_falls_back_to_the_time_in_its_x_id():
    b = block(T(1), T(7), x="2131200000000000001")
    b["ID.start"] = {}
    ms = (2131200000000000001 >> 22) + 1288834974657
    assert karan._recorded(b) == ms // 1000
    b["x_post_id"] = None
    assert karan._recorded(b) is None


# ── When it goes wrong ────────────────────────────────────────────────────

def test_failures_write_nothing():
    store = Store()
    for answers in (
        [Resp(500), Resp(500), Resp(500)],
        [Resp(404)],
        [requests.ConnectionError("down")],
        [Resp(200, b"<html>maintenance</html>")],
        [Resp(200, json.dumps({"something": "else"}).encode())],
        [Resp(200, json.dumps({"meta": {}, "cron": "oops"}).encode())],
        [Resp(200, b"")],
    ):
        try:
            karan.run(store.put, Session(*answers), now=NOW)
        except karan.KaranError:
            pass
        else:
            raise AssertionError(f"should have failed: {answers}")
    assert store.puts == 0


def test_retries_only_what_might_get_better():
    s = Session(Resp(503), Resp(200, feed(entry("TAWAU", "A", block(T(1), T(7))))))
    res, _ = go(s)
    assert res["notices"] == 1 and len(s.calls) == 2
    s = Session(Resp(403))
    try:
        go(s)
    except karan.KaranError as e:
        assert "403" in str(e) and len(s.calls) == 1, "a refusal is not asked again"
    else:
        raise AssertionError("403 should fail")


def test_a_feed_that_is_mostly_unreadable_is_a_format_change():
    es = [entry("TAWAU", f"P{i:02d} PLACE", block(None, T(7))) for i in range(30)] + [entry("TAWAU", "GOOD PLACE", block(T(1), T(7)))]
    try:
        go(ok(*es))
    except karan.KaranError as e:
        assert "format" in str(e)
    else:
        raise AssertionError("should have failed")


def test_a_few_unreadable_entries_are_only_counted():
    es = [entry("TAWAU", "GOOD PLACE", block(T(1), T(7))), {"loc_main": "TAWAU", "loc_area": "NO BLOCKS"}, "garbage"]
    res, _ = go(ok(*[e for e in es if isinstance(e, dict)]))
    assert res["notices"] == 1 and res["counts"]["skipped"] == 1


def test_a_byte_order_mark_is_fine():
    body = b"\xef\xbb\xbf" + feed(entry("TAWAU", "GOOD PLACE", block(T(1), T(7))))
    res, _ = go(Session(Resp(200, body)))
    assert res["notices"] == 1


# ── The switch, and who we are ────────────────────────────────────────────

def test_the_switch():
    old = os.environ.pop("KARAN_NOTICES", None)
    try:
        assert karan.enabled() is False
        for v in ("on", "ON", " on ", "1", "true", "Yes"):
            os.environ["KARAN_NOTICES"] = v
            assert karan.enabled() is True, v
        for v in ("", "off", "no", "0", "false", "maybe"):
            os.environ["KARAN_NOTICES"] = v
            assert karan.enabled() is False, v
    finally:
        os.environ.pop("KARAN_NOTICES", None)
        if old is not None:
            os.environ["KARAN_NOTICES"] = old


def test_we_say_who_we_are_and_ask_once_an_hour_for_one_file():
    s = karan.make_session()
    assert "BorneoSky" in s.headers["User-Agent"] and "borneosky.com" in s.headers["User-Agent"]
    sess = ok(entry("TAWAU", "A", block(T(1), T(7))))
    go(sess)
    assert sess.calls == [karan.FEED_URL], "one request per run"


if __name__ == "__main__":
    names = [n for n in sorted(globals()) if n.startswith("test_")]
    for name in names:
        globals()[name]()
        print(f"  ok  {name}")
    print(f"{len(names)} checks passed")
