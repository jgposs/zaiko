#!/usr/bin/env python3
"""End-to-end run() tests with the network stubbed out. No real requests."""

import json
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from _bootstrap import check, report

from zaiko import config, runner
from zaiko.sites import ADAPTERS
from zaiko.sites.base import SiteLooksBroken, SiteUnavailable, Stock, SiteAdapter
from zaiko.sites.comoli import Comoli
from zaiko.sites.coverchord import Coverchord
from zaiko.sites.neighbour import Neighbour
from zaiko.state import load_state

# ── Harness ─────────────────────────────────────────────────────────────
LISTING = """
<a href="/mailorder/jacket">REVERSIBLE JACKET COLOR BLACK</a>
<a href="/mailorder/tee">THIN COTTON TEE COLOR WHITE</a>
<a href="/mailorder/form">ORDER FORM</a>
"""
JACKET = "https://www.comoli.jp/mailorder/jacket"
TEE = "https://www.comoli.jp/mailorder/tee"

PAGES = {
    "https://www.comoli.jp/mailorder": LISTING,
    # size 4 available, 5 sold out
    JACKET: '<p>2<span>/</span></p><p>4<span>/</span></p>'
            '<p><span class="td_line-through">5</span></p>',
    # nothing we care about
    TEE: '<p>1<span>/</span></p><p>2</p>',
}

sent: list = []
priorities: list = []
delivery_ok = [True]          # flip to simulate Pushover refusing


def fake_notify(title, message, url="", url_title="", priority=0):
    sent.append((title, message, url))
    priorities.append(priority)
    return delivery_ok[0]


runner.notify = fake_notify
# The weekly check-in fires on Sundays (JST). Off by default so the push
# counts below don't depend on what day the suite runs; it has its own tests.
real_heartbeat_due = runner._heartbeat_due
runner._heartbeat_due = lambda now: False
runner.have_credentials = lambda: True
runner.fetch = lambda session, url: PAGES.get(url)

comoli = Comoli()
comoli.request_delay = 0

tmp = Path(tempfile.mkdtemp())
config.STATE_FILE = tmp / "state.json"

# Each phase registers exactly the adapters it means to exercise, so a real
# adapter can't wander into an unrelated assertion.
ADAPTERS.clear()
ADAPTERS["comoli"] = comoli


def run_comoli(**kw) -> int:
    sent.clear()
    return runner.run(site_keys=["comoli"], **kw)


def sizes_for(url, site="comoli"):
    return load_state()[site][url]["sizes"]


# ── Run 1: first ever run — size 4 on the jacket should alert ───────────
rc = run_comoli()
check("run 1 exit code", rc, 0)
check("run 1 sent exactly one notification", len(sent), 1)
check("run 1 alert names the jacket", "REVERSIBLE JACKET" in sent[0][1], True)
check("run 1 alert is for size 4", "size 4" in sent[0][1], True)
check("run 1 did not alert on the tee", "TEE" in sent[0][1], False)
check("run 1 title carries the brand", sent[0][0].startswith("COMOLI:"), True)
check("state file written", config.STATE_FILE.exists(), True)
check("state is keyed by site", list(load_state()), ["comoli"])
check("state records when it last saw the product",
      "last_seen" in load_state()["comoli"][JACKET], True)

# ── Run 2: nothing changed — must stay silent ───────────────────────────
rc = run_comoli()
check("run 2 exit code", rc, 0)
check("run 2 is silent (no re-announcement)", len(sent), 0)

# The state file must be byte-identical after a run where nothing moved.
# Otherwise every daily run commits a diff touching every product, and the
# git history of state.json — the record of what actually dropped and when —
# becomes unreadable.
#
# The clock has to advance between the two runs or this passes for the wrong
# reason: back-to-back runs land in the same second, so second-resolution
# timestamps match even when they are being rewritten every time.
class AdvancingClock:
    """datetime stand-in for runner: one minute per run."""
    def __init__(self, start):
        self.t = start

    def now(self, tz=None):
        self.t += timedelta(minutes=1)
        return self.t


real_datetime, runner.datetime = runner.datetime, AdvancingClock(
    datetime.now(timezone.utc))
run_comoli()
unchanged = config.STATE_FILE.read_bytes()
run_comoli()
check("an unchanged run leaves the state file byte-identical",
      config.STATE_FILE.read_bytes(), unchanged)

# Same sizes in a different order is not a stock change. Sites don't promise
# a stable variant order, and recording a reshuffle as a change writes noise
# into the history that exists to record real ones.
reordered = dict(PAGES)
reordered[JACKET] = ('<p><span class="td_line-through">5</span></p>'
                     '<p>4<span>/</span></p><p>2<span>/</span></p>')
real_fetch = runner.fetch
runner.fetch = lambda session, url: reordered.get(url)
run_comoli()
check("a reordered size list is not treated as a change",
      config.STATE_FILE.read_bytes(), unchanged)
runner.fetch = real_fetch
runner.datetime = real_datetime

# ── Run 3: size 5 restocks on the jacket ────────────────────────────────
PAGES[JACKET] = "<p>2<span>/</span></p><p>4<span>/</span></p><p>5</p>"
rc = run_comoli()
check("run 3 alerts on the restock", len(sent), 1)
check("run 3 alerts for size 5 only", "size 5" in sent[0][1], True)

# ── Run 4: a page fails to load — must NOT be treated as sold out ───────
real_pages = dict(PAGES)
runner.fetch = lambda session, url: None if url.endswith("/jacket") else real_pages.get(url)
rc = run_comoli()
check("run 4 exit code stays healthy", rc, 0)
check("run 4 stays silent when a page fails", len(sent), 0)
check("run 4 preserved the failed product's sizes", sizes_for(JACKET), ["2", "4", "5"])

# ── Run 5: page recovers unchanged — must not look like a restock ───────
runner.fetch = lambda session, url: real_pages.get(url)
rc = run_comoli()
check("run 5 no false restock after recovery", len(sent), 0)

# ── Run 6: a product page returns 200 but with no size markup ───────────
# This is a soft 404 / interstitial / redesign. It must read as "unknown",
# not as "sold out", or the day it recovers becomes a fake restock.
real_pages[JACKET] = "<div>Just a moment...</div>"
rc = run_comoli()
check("run 6 exit code stays healthy", rc, 0)
check("run 6 is silent on an unreadable page", len(sent), 0)
check("run 6 kept the jacket's sizes", sizes_for(JACKET), ["2", "4", "5"])
real_pages[JACKET] = PAGES[JACKET]
rc = run_comoli()
check("run 6b no fake restock once the page returns", len(sent), 0)

# ── Run 7: the whole site's markup changes ──────────────────────────────
for key in list(real_pages):
    if key != "https://www.comoli.jp/mailorder":
        real_pages[key] = "<div>no sizes here any more</div>"
before_break = dict(load_state()["comoli"])
rc = run_comoli()
check("run 7 exit code signals failure", rc, 1)
check("run 7 fired an alarm", len(sent), 1)
check("run 7 alarm text", "unreadable" in sent[0][0] or "broken" in sent[0][0], True)
# The critical part: a broken run must not overwrite the memory, or the day
# the site comes back every product reads as a restock.
check("run 7 left the state exactly as it was",
      load_state()["comoli"], before_break)

for key in list(real_pages):
    if key != "https://www.comoli.jp/mailorder":
        real_pages[key] = PAGES[key]
rc = run_comoli()
check("run 7b no fake-restock flood after the site recovers", len(sent), 0)
check("run 7b run is healthy again", rc, 0)

# ── Run 8: listing structure changes — alarm, state untouched ───────────
real_pages["https://www.comoli.jp/mailorder"] = "<div>nothing</div>"
before = dict(load_state()["comoli"])
rc = run_comoli()
check("run 8 exit code signals failure", rc, 1)
check("run 8 alarmed on empty listing", "broken" in sent[0][0], True)
check("run 8 preserved state", load_state()["comoli"], before)
real_pages["https://www.comoli.jp/mailorder"] = LISTING

# ── Run 9: site unreachable entirely ────────────────────────────────────
runner.fetch = lambda session, url: None
rc = run_comoli()
check("run 9 exit code signals failure", rc, 1)
check("run 9 alarmed on unreachable site", "unreachable" in sent[0][0], True)
check("run 9 preserved state", load_state()["comoli"], before)
runner.fetch = lambda session, url: real_pages.get(url)

# ── Run 10: most pages unreadable, a few fine — partial degradation ─────
# Used to pass as a healthy run, reporting only the handful it could read.
MANY = {"https://www.comoli.jp/mailorder":
        "".join(f'<a href="/mailorder/p{i}">ITEM {i}</a>' for i in range(10))}
for i in range(10):
    MANY[f"https://www.comoli.jp/mailorder/p{i}"] = "<p>4</p>"
config.STATE_FILE = tmp / "partial.json"
runner.fetch = lambda session, url: MANY.get(url)
rc = run_comoli()
check("run 10 baseline healthy", rc, 0)

# p0 now reads differently; everything else fails. The one product we could
# read must NOT keep its new value, because we don't trust this run.
MANY["https://www.comoli.jp/mailorder/p0"] = "<p>5</p>"
runner.fetch = lambda session, url: (MANY.get(url) if url.endswith(("mailorder", "p0"))
                                     else None)
rc = run_comoli()
check("run 10 alarms when most products fail", rc, 1)
check("run 10 said what went wrong", "unreadable" in sent[0][0], True)
check("run 10 discarded the one product it did read",
      sizes_for("https://www.comoli.jp/mailorder/p0"), ["4"])
MANY["https://www.comoli.jp/mailorder/p0"] = "<p>4</p>"

# ── Run 11: delivery failure must not record the alert as seen ──────────
config.STATE_FILE = tmp / "delivery.json"
runner.fetch = lambda session, url: real_pages.get(url)
delivery_ok[0] = False
rc = run_comoli()
check("run 11 exit code signals failure", rc, 1)
check("run 11 attempted the push", len(sent), 1)
check("run 11 wrote no state for the undelivered alert",
      load_state().get("comoli", {}), {})

delivery_ok[0] = True
rc = run_comoli()
check("run 11b the alert is re-sent once delivery works", len(sent), 1)
check("run 11b names the jacket again", "REVERSIBLE JACKET" in sent[0][1], True)
check("run 11c then goes quiet", (run_comoli(), len(sent)), (0, 0))

# ── Run 11d: an alarm midway must discard what was already staged ──────
# A feed that breaks on page 5 has already handed us four pages of products.
# Recording those and then alarming is the worst of both worlds: the alerts
# are never sent, but the stock is marked as seen, so they never fire again.
class HalfBroken(SiteAdapter):
    key = "half"
    label = "HALF"
    listing_url = "https://half.example/shop"
    target_sizes = ("4",)
    request_delay = 0

    def __init__(self):
        self.break_midway = True

    def collect(self, session, fetch):
        yield Stock("EARLY COAT", "https://half.example/p/early", ["4"])
        if self.break_midway:
            raise SiteLooksBroken("feed changed halfway through")
        yield Stock("LATE COAT", "https://half.example/p/late", ["4"])


half = HalfBroken()
ADAPTERS["half"] = half
config.STATE_FILE = tmp / "half.json"

sent.clear()
rc = runner.run(site_keys=["half"])
check("half-broken run is unhealthy", rc, 1)
check("half-broken run alarmed", "broken" in sent[0][0], True)
check("half-broken run recorded nothing at all", load_state().get("half", {}), {})

half.break_midway = False
sent.clear()
rc = runner.run(site_keys=["half"])
check("once healthy, the run succeeds", rc, 0)
check("the alert that was staged during the broken run is not lost",
      "EARLY COAT" in sent[0][1], True)
check("and the product it never reached is announced too",
      "LATE COAT" in sent[0][1], True)
del ADAPTERS["half"]

# ── Run 12: dry-run pushes nothing and writes no state ──────────────────
config.STATE_FILE = tmp / "dryrun.json"
rc = run_comoli(dry_run=True)
check("dry run is healthy", rc, 0)
check("dry run sends nothing", len(sent), 0)
check("dry run writes no state file", config.STATE_FILE.exists(), False)

# ── Run 13: missing credentials must fail loudly, not silently ──────────
config.STATE_FILE = tmp / "nocreds.json"
runner.have_credentials = lambda: False
rc = run_comoli()
check("missing credentials fails the run", rc, 1)
check("missing credentials writes no state", config.STATE_FILE.exists(), False)
check("dry run still works without credentials", run_comoli(dry_run=True), 0)
check("seeding still works without credentials", run_comoli(seed=True), 0)
runner.have_credentials = lambda: True

# ── Run 14: an unreadable state file must not be overwritten ────────────
config.STATE_FILE = tmp / "corrupt.json"
config.STATE_FILE.write_text('{"comoli": {"a": ', encoding="utf-8")
rc = run_comoli()
check("corrupt state fails the run", rc, 1)
check("corrupt state raised an alarm", "unreadable" in sent[0][0], True)
check("corrupt state file was left alone",
      config.STATE_FILE.read_text(encoding="utf-8"), '{"comoli": {"a": ')

# ── Run 15: a flood is capped instead of pushing dozens of times ────────
config.STATE_FILE = tmp / "flood.json"
FLOOD = {"https://www.comoli.jp/mailorder":
         "".join(f'<a href="/mailorder/f{i}">FLOOD ITEM NUMBER {i}</a>'
                 for i in range(300))}
for i in range(300):
    FLOOD[f"https://www.comoli.jp/mailorder/f{i}"] = "<p>4</p>"
runner.fetch = lambda session, url: FLOOD.get(url)
rc = run_comoli()
check("flood run is healthy", rc, 0)
check("flood is capped, not one push per chunk",
      len(sent) <= config.MAX_PUSHES_PER_SITE + 1, True)
check("flood says how much was held back",
      any("held back" in title for title, _, _ in sent), True)

# ── Run 16: products long gone are forgotten, and can return as new ─────
config.STATE_FILE = tmp / "prune.json"
runner.fetch = lambda session, url: real_pages.get(url)
run_comoli()
state = load_state()
old = (datetime.now(timezone.utc)
       - timedelta(days=config.STATE_TTL_DAYS + 5)).isoformat(timespec="seconds")
state["comoli"]["https://www.comoli.jp/mailorder/ancient"] = {
    "name": "LONG GONE COAT", "sizes": ["4"], "changed_at": old, "last_seen": old,
}
config.STATE_FILE.write_text(json.dumps(state), encoding="utf-8")

rc = run_comoli()
check("stale product is forgotten",
      "https://www.comoli.jp/mailorder/ancient" in load_state()["comoli"], False)
check("products seen this run are kept", JACKET in load_state()["comoli"], True)

# last_seen must still be refreshed once it goes stale, or nothing would
# ever age out of the file.
state = load_state()
state["comoli"][TEE]["last_seen"] = old
config.STATE_FILE.write_text(json.dumps(state), encoding="utf-8")
run_comoli()
check("a stale last_seen is refreshed when the product is seen again",
      load_state()["comoli"][TEE]["last_seen"] != old, True)

# A product that leaves the site and returns is genuinely new again.
state = load_state()
state["comoli"][JACKET]["last_seen"] = old
config.STATE_FILE.write_text(json.dumps(state), encoding="utf-8")
runner.fetch = lambda session, url: (LISTING if url.endswith("mailorder")
                                     else real_pages.get(url))
run_comoli()          # jacket seen again, so it is NOT pruned
check("a product seen again keeps its history", JACKET in load_state()["comoli"], True)

# ── Run 17: a slow site stops at its budget instead of being killed ─────
class FakeClock:
    """Stand-in for the time module inside runner."""
    def __init__(self):
        self.now = 0.0
    def monotonic(self):
        self.now += 100.0        # every product costs 100 seconds
        return self.now


config.STATE_FILE = tmp / "slow.json"
runner.fetch = lambda session, url: MANY.get(url)
real_time, runner.time = runner.time, FakeClock()
rc = run_comoli()
runner.time = real_time
check("a site that overruns its budget reports it", rc, 1)
check("overrun raised the time alarm",
      any("ran out of time" in title for title, _, _ in sent), True)
check("overrun still kept what it managed to read",
      len(load_state()["comoli"]) > 0, True)

# ── Multi-site: a second brand, failure isolation, crash isolation ──────
OTHER = {
    "https://example-brand.jp/shop": '<a href="/p/coat">WOOL COAT</a>',
    "https://example-brand.jp/p/coat": "<p>M</p><p>L</p>",
}
COAT = "https://example-brand.jp/p/coat"


class ExampleBrand(SiteAdapter):
    key = "example"
    label = "EXAMPLE"
    base_url = "https://example-brand.jp"
    listing_url = "https://example-brand.jp/shop"
    target_sizes = ("M", "L")
    request_delay = 0

    def collect(self, session, fetch):
        listing = fetch(session, self.listing_url)
        if listing is None:
            raise SiteUnavailable("shop page failed")
        page = fetch(session, COAT)
        if page is None:
            yield Stock("WOOL COAT", COAT, None)
            return
        # Deliberately lower-case: the engine normalises, so an adapter that
        # spells sizes differently from its targets must still match.
        yield Stock("WOOL COAT", COAT,
                    [t.lower() for t in ("M", "L") if f"<p>{t}</p>" in page])


ADAPTERS["example"] = ExampleBrand()
config.STATE_FILE = tmp / "multi.json"

ALL = dict(real_pages)
ALL["https://www.comoli.jp/mailorder"] = LISTING
ALL[JACKET] = "<p>4<span>/</span></p>"
ALL.update(OTHER)
runner.fetch = lambda session, url: ALL.get(url)

sent.clear()
rc = runner.run()
check("multi-site run is healthy", rc, 0)
check("multi-site alerted for both brands", len(sent), 2)
check("both brands present in titles",
      sorted(t.split(":")[0] for t, _, _ in sent), ["COMOLI", "EXAMPLE"])
check("state holds both sites", sorted(load_state()), ["comoli", "example"])
check("engine normalised an adapter's lower-case sizes",
      sizes_for(COAT, "example"), ["M", "L"])

# One brand down must not stop the other, and must not lose its state.
OTHER[COAT] = "<p>M</p>"           # L sells out, M steady
ALL.update(OTHER)
runner.fetch = lambda session, url: None if "comoli.jp" in url else ALL.get(url)
sent.clear()
rc = runner.run()
check("a dead site makes the run unhealthy", rc, 1)
check("the dead site alarmed once", sum("unreachable" in t for t, _, _ in sent), 1)
state = load_state()
check("healthy site still updated its state", state["example"][COAT]["sizes"], ["M"])
check("dead site kept its previous state", state["comoli"][JACKET]["sizes"], ["4"])


class Exploding(SiteAdapter):
    key = "boom"
    label = "BOOM"
    listing_url = "https://boom.example/shop"
    target_sizes = ("1",)
    request_delay = 0

    def collect(self, session, fetch):
        raise RuntimeError("adapter blew up")
        yield  # pragma: no cover - makes this a generator


ADAPTERS["boom"] = Exploding()
runner.fetch = lambda session, url: ALL.get(url)
sent.clear()
rc = runner.run()
check("a crashing adapter makes the run unhealthy", rc, 1)
check("the crash was reported", sum("crashed" in t for t, _, _ in sent), 1)
check("other sites still ran despite the crash",
      "example" in load_state() and "comoli" in load_state(), True)

del ADAPTERS["comoli"]
del ADAPTERS["example"]
del ADAPTERS["boom"]

# ── Neighbour: a second shop for a brand already watched ───────────────
nb = Neighbour()
nb.request_delay = 0
ADAPTERS["neighbour-comoli"] = nb
config.STATE_FILE = tmp / "nb.json"

NB_FEED = {"products": [
    {"handle": "comoli-shirt-black", "title": "Comoli Shirt Black",
     "options": [{"name": "Size", "position": 1}],
     "variants": [{"option1": "3", "available": True},
                  {"option1": "4", "available": False}]},
    {"handle": "wool-trousers-grey", "title": "Wool Trousers Grey",
     "options": [{"name": "Size", "position": 1}],
     "variants": [{"option1": "4", "available": True}]},
]}
NB_URL = ("https://www.shopneighbour.com/en-us/collections/comoli-mens"
          "/products.json?limit=250&page=1")
TROUSERS = "https://www.shopneighbour.com/en-us/products/wool-trousers-grey"

runner.fetch = lambda session, url: json.dumps(NB_FEED) if url == NB_URL else None
sent.clear()
rc = runner.run()
check("neighbour run is healthy", rc, 0)
check("neighbour alerted once", len(sent), 1)
check("neighbour alerted on the size 4 trousers",
      "Wool Trousers Grey" in sent[0][1], True)
check("neighbour did not alert on the size 3 shirt",
      "Comoli Shirt Black" in sent[0][1], False)
# The whole point of a separate site: the push has to say which shop, and the
# link has to open that shop's page rather than comoli.jp's.
check("the push title names the shop", "Neighbour" in sent[0][0], True)
check("the alert links to the market-prefixed product page",
      TROUSERS in sent[0][1], True)
check("neighbour stored the size under its own site key",
      sizes_for(TROUSERS, "neighbour-comoli"), ["4"])

NB_FEED["products"][0]["variants"][1]["available"] = True
sent.clear()
rc = runner.run()
check("neighbour alerts when the shirt restocks in 4", len(sent), 1)
check("that alert is the shirt", "Comoli Shirt Black" in sent[0][1], True)

sent.clear()
check("neighbour is silent when nothing changed", (runner.run(), len(sent)), (0, 0))

# A malformed feed must alarm and leave the memory intact. (These ran against
# Graphpaper until it was removed; the Shopify reader they guard is shared.)
before_nb = dict(load_state()["neighbour-comoli"])
runner.fetch = lambda session, url: "<html>not json</html>"
sent.clear()
rc = runner.run()
check("a non-JSON feed alarms", rc, 1)
check("that alarm says the monitor may be broken", "broken" in sent[0][0], True)
check("the broken feed did not touch saved stock",
      load_state()["neighbour-comoli"], before_nb)

runner.fetch = lambda session, url: json.dumps({"items": []})
sent.clear()
check("an unexpected JSON shape alarms", runner.run(), 1)

runner.fetch = lambda session, url: None
sent.clear()
rc = runner.run()
check("an unreachable feed alarms", rc, 1)
check("that alarm says unreachable", "unreachable" in sent[0][0], True)

# The trap this store actually sets. A collection that is renamed, unpublished
# or deleted answers HTTP 200 with an empty product list — not a 404 — which
# is indistinguishable from a healthy feed to anything that only checks the
# status code. Recorded rather than alarmed, it would mark every garment sold
# out, then stay quiet forever with the monitor apparently fine.
before_nb = dict(load_state()["neighbour-comoli"])
runner.fetch = lambda session, url: json.dumps({"products": []})
sent.clear()
rc = runner.run()
check("neighbour alarms when the collection returns no products", rc, 1)
check("that alarm says the monitor may be broken", "broken" in sent[0][0], True)
check("the empty collection did not touch saved stock",
      load_state()["neighbour-comoli"], before_nb)

# The same shape one page deep: page 1 fine, page 2 empty, which is simply
# the end of the collection and must stay healthy.
runner.fetch = lambda session, url: json.dumps(
    NB_FEED if url == NB_URL else {"products": []})
sent.clear()
check("an empty second page is the end of the feed, not a fault",
      (runner.run(), len(sent)), (0, 0))

# ── An unreadable size must not pass as a healthy "not your size" ──────
# The feed names Size at a position its variants leave null. Read literally
# that yields the string "None", which normalises to a size matching nothing —
# so the product would be recorded as successfully checked, alert nothing, and
# go quiet while possibly sitting in stock in a 4.
config.STATE_FILE = tmp / "nb2.json"
BAD = {"handle": "sleeping-shirt", "title": "Sleeping Shirt",
       "options": [{"name": "Size", "position": 2}],
       "variants": [{"option1": "4", "option2": None, "available": True}]}
GOOD = {"handle": "wool-trousers-grey", "title": "Wool Trousers Grey",
        "options": [{"name": "Size", "position": 1}],
        "variants": [{"option1": "4", "available": True}]}
BAD_URL = "https://www.shopneighbour.com/en-us/products/sleeping-shirt"

runner.fetch = lambda session, url: json.dumps(
    {"products": [BAD, GOOD]}) if url == NB_URL else json.dumps({"products": []})
sent.clear()
rc = runner.run()
check("a half-unreadable run is still healthy", rc, 0)
check("the readable product still alerted", len(sent), 1)
check("that alert is the trousers", "Wool Trousers Grey" in sent[0][1], True)
# The point: no sizes were recorded for the product we couldn't read, so it is
# re-derived next run instead of being remembered as checked-and-uninteresting.
# (It does get an entry, holding only when the trouble started — see below.)
check("the unreadable product has no recorded sizes",
      "sizes" in load_state()["neighbour-comoli"].get(BAD_URL, {}), False)
check("but it is marked as unreadable",
      "unreadable_since" in load_state()["neighbour-comoli"].get(BAD_URL, {}), True)

# And when the whole feed reads that way, it is not a quiet day — it is a run
# that understood nothing, and has to say so.
config.STATE_FILE = tmp / "nb3.json"
runner.fetch = lambda session, url: json.dumps(
    {"products": [BAD]}) if url == NB_URL else json.dumps({"products": []})
sent.clear()
rc = runner.run()
check("a wholly unreadable feed alarms", rc, 1)
check("the alarm says the products were unreadable",
      "unreadable" in sent[0][0], True)
check("nothing was written for it", load_state().get("neighbour-comoli", {}), {})

# ── An adapter that finds nothing to watch must alarm, not go quiet ────
# A delisted product, a renamed handle or a filter that stops matching all
# end the same way: a "healthy" run that checked nothing. (Guarded by KENT's
# tests until KENT was removed; the guard itself is the runner's.)
del ADAPTERS["neighbour-comoli"]


class Empty(SiteAdapter):
    key = "empty"
    label = "EMPTY"
    listing_url = "https://empty.example/shop"
    target_sizes = ("4",)
    request_delay = 0

    def collect(self, session, fetch):
        return iter(())


ADAPTERS["empty"] = Empty()
config.STATE_FILE = tmp / "empty.json"
sent.clear()
rc = runner.run()
check("an adapter that yields nothing alarms", rc, 1)
check("that alarm says it produced nothing", "returned nothing" in sent[0][0], True)
del ADAPTERS["empty"]

# ── A product that stays unreadable must be named, not skipped forever ──
# One unreadable page is skipped quietly, which is right for a blip. But a page
# that changed shape stays unreadable, and below MAX_FAILURE_RATIO the run
# still looks healthy every day — so that garment silently stops being
# watched. After UNREADABLE_ALARM_DAYS it has to be named.
ADAPTERS.clear()
ADAPTERS["comoli"] = comoli
config.STATE_FILE = tmp / "stuck.json"
STUCK = {
    "https://www.comoli.jp/mailorder": LISTING,
    JACKET: "<p>2<span>/</span></p><p>4<span>/</span></p>",
    TEE: "<p>1<span>/</span></p>",
}
runner.fetch = lambda session, url: STUCK.get(url)
check("stuck: baseline run is healthy", run_comoli(), 0)

STUCK[JACKET] = "<div>page redesigned, no size rows</div>"
check("stuck: day one of an unreadable page is still healthy", run_comoli(), 0)
check("stuck: and silent", len(sent), 0)
marker = load_state()["comoli"][JACKET].get("unreadable_since")
check("stuck: the day trouble started is recorded", bool(marker), True)
check("stuck: the jacket's sizes are untouched", sizes_for(JACKET), ["2", "4"])

# No churn: a product that stays broken must not rewrite its marker daily, or
# every run of a broken page commits a diff. The clock has to move between the
# runs or this passes for the wrong reason (same-second timestamps).
real_datetime, runner.datetime = runner.datetime, AdvancingClock(
    datetime.now(timezone.utc))
before_bytes = config.STATE_FILE.read_bytes()
run_comoli()
runner.datetime = real_datetime
check("stuck: a still-broken page leaves the state file byte-identical",
      config.STATE_FILE.read_bytes(), before_bytes)

# Age the marker past the threshold.
state = load_state()
state["comoli"][JACKET]["unreadable_since"] = (
    datetime.now(timezone.utc)
    - timedelta(days=config.UNREADABLE_ALARM_DAYS, minutes=1)
).isoformat(timespec="seconds")
config.STATE_FILE.write_text(json.dumps(state), encoding="utf-8")
before_stuck = load_state()["comoli"]

rc = run_comoli()
check("stuck: an unreadable-for-days product makes the run unhealthy", rc, 1)
check("stuck: exactly one push, the alarm", len(sent), 1)
check("stuck: the alarm says it can't read a product",
      "can't read 1 product" in sent[0][0], True)
check("stuck: the alarm names the product",
      "REVERSIBLE JACKET" in sent[0][1], True)
check("stuck: the state is kept as it was, marker included",
      load_state()["comoli"], before_stuck)

# Recovery: no fake restock, and the marker goes.
STUCK[JACKET] = "<p>2<span>/</span></p><p>4<span>/</span></p>"
rc = run_comoli()
check("stuck: recovery is healthy", rc, 0)
check("stuck: recovery is not a fake restock", len(sent), 0)
check("stuck: recovery clears the marker",
      "unreadable_since" in load_state()["comoli"][JACKET], False)

# A product that leaves the listing while marked is not "unreadable" — it is
# gone, and pruning handles it. Alarming on it would be a false alarm daily.
STUCK[JACKET] = "<div>broken</div>"
run_comoli()
state = load_state()
state["comoli"][JACKET]["unreadable_since"] = "2020-01-01T00:00:00+00:00"
config.STATE_FILE.write_text(json.dumps(state), encoding="utf-8")
STUCK["https://www.comoli.jp/mailorder"] = '<a href="/mailorder/tee">TEE</a>'
check("stuck: a marked product that left the site doesn't alarm",
      (run_comoli(), len(sent)), (0, 0))

# A product never read successfully still alerts as new once it can be read.
config.STATE_FILE = tmp / "stuck-new.json"
STUCK["https://www.comoli.jp/mailorder"] = LISTING
STUCK[JACKET] = "<div>broken</div>"
run_comoli()
STUCK[JACKET] = "<p>4</p>"
run_comoli()
check("stuck: a never-read product alerts as new once readable",
      len(sent) == 1 and "REVERSIBLE JACKET" in sent[0][1], True)

# ── Weekly heartbeat: silence is only trustworthy if it is checked ──────
from zaiko.config import HEARTBEAT_UTC_OFFSET_HOURS, HEARTBEAT_WEEKDAY  # noqa: E402

# 2026-12-12 15:30 UTC is Sunday 00:30 in Japan; Saturday everywhere west.
sunday_jst = datetime(2026, 12, 12, 15, 30, tzinfo=timezone.utc)
check("heartbeat is due early Sunday JST even though it's Saturday in UTC",
      real_heartbeat_due(sunday_jst), True)
check("heartbeat is not due on Saturday JST",
      real_heartbeat_due(sunday_jst - timedelta(hours=1)), False)
check("heartbeat is still due on a run that fires 14 hours late",
      real_heartbeat_due(sunday_jst + timedelta(hours=14)), True)

runner._heartbeat_due = lambda now: True
config.STATE_FILE = tmp / "heartbeat.json"
STUCK[JACKET] = "<p>2<span>/</span></p>"
# Seed mode's sender only prints, so counting pushes would pass whether or not
# the check-in was attempted. Look at what it printed instead.
import contextlib, io  # noqa: E402
seed_out = io.StringIO()
with contextlib.redirect_stdout(seed_out):
    runner.run(seed=True)        # all sites: a --site run would skip it anyway
check("heartbeat: never on a seed run", "check-in" in seed_out.getvalue(), False)

sent.clear(); priorities.clear()
rc = runner.run()
check("heartbeat: a healthy Sunday run sends exactly the check-in",
      (rc, [t for t, _, _ in sent]), (0, ["Zaiko: weekly check-in"]))
check("heartbeat: it says how many products were read",
      "COMOLI: 2 read, 0 unreadable, 0 alert(s)" in sent[0][1], True)
check("heartbeat: it is low priority", priorities, [-1])
before_hb = config.STATE_FILE.read_bytes()
runner.run()
check("heartbeat: it writes nothing to the state file",
      config.STATE_FILE.read_bytes(), before_hb)

sent.clear()
runner.run(site_keys=["comoli"])
check("heartbeat: not on a single-site run", len(sent), 0)

# A broken site shows up in the check-in too, not only in its own alarm.
runner.fetch = lambda session, url: None
sent.clear()
rc = runner.run()
check("heartbeat: a failing site still gets a check-in",
      any("check-in" in t for t, _, _ in sent), True)
check("heartbeat: and the check-in flags it",
      "COMOLI: ⚠️ failed" in [m for t, m, _ in sent if "check-in" in t][0], True)
runner.fetch = lambda session, url: STUCK.get(url)

# A check-in that doesn't arrive means alerts wouldn't either.
delivery_ok[0] = False
sent.clear()
check("heartbeat: an undelivered check-in fails the run", runner.run(), 1)
delivery_ok[0] = True
runner._heartbeat_due = lambda now: False

# ── Seed mode: record current stock silently, then stay quiet ───────────
ADAPTERS.clear()
ADAPTERS["comoli"] = comoli
FRESH = {
    "https://www.comoli.jp/mailorder": LISTING,
    JACKET: "<p>4<span>/</span></p><p>5</p>",
    TEE: "<p>1<span>/</span></p>",
}
runner.fetch = lambda session, url: FRESH.get(url)
config.STATE_FILE = tmp / "seeded.json"

sent.clear()
rc = runner.run(seed=True)
check("seed run is healthy", rc, 0)
check("seed run pushes nothing", len(sent), 0)
check("seed run still wrote state", sizes_for(JACKET), ["4", "5"])

sent.clear()
check("run after seeding is silent", (runner.run(), len(sent)), (0, 0))

FRESH[TEE] = "<p>1<span>/</span></p><p>4</p>"
sent.clear()
rc = runner.run()
check("restock after seeding still alerts", len(sent), 1)
check("that alert is the tee in size 4",
      "TEE" in sent[0][1] and "size 4" in sent[0][1], True)

# ── COVERCHORD: colour handoff, and a full-width size ───────────────────
# Read across colours, a 4 moving from BLACK to BROWN keeps "4 in stock" true
# and sends nothing. Per colour, the BROWN restock is its own news.
ADAPTERS.clear()
cc = Coverchord()
cc.request_delay = 0
ADAPTERS["coverchord-comoli"] = cc
config.STATE_FILE = tmp / "cc.json"

CC_FEED = {"products": [
    {"handle": "vcl-c4508", "title": "WAFFLE ZIP PARKA",
     "options": [{"name": "カラー", "position": 1}, {"name": "サイズ", "position": 2}],
     "variants": [
         {"id": 11, "option1": "BLACK", "option2": "4", "available": True},
         {"id": 21, "option1": "BROWN", "option2": "4", "available": False}]},
    {"handle": "vcl-p4517", "title": "REVERSIBLE PANTS",
     "options": [{"name": "カラー", "position": 1}, {"name": "サイズ", "position": 2}],
     "variants": [
         {"id": 31, "option1": "BLACK", "option2": "3", "available": True},
         {"id": 32, "option1": "BLACK", "option2": "４", "available": False}]},
]}
CC_URL = "https://coverchord.com/en/collections/comoli/products.json?limit=250&page=1"
BLACK = "https://coverchord.com/en/products/vcl-c4508?variant=11"
BROWN = "https://coverchord.com/en/products/vcl-c4508?variant=21"
runner.fetch = lambda session, url: json.dumps(CC_FEED) if url == CC_URL else None

sent.clear()
rc = runner.run()
check("coverchord run is healthy", rc, 0)
check("coverchord alerted on black 4 only",
      (len(sent), BLACK in sent[0][1], BROWN in sent[0][1]), (1, True, False))
check("the push title names coverchord", "COVERCHORD" in sent[0][0], True)
check("brown is recorded as sold out, separately", sizes_for(BROWN, "coverchord-comoli"), [])

v = CC_FEED["products"][0]["variants"]
v[0]["available"], v[1]["available"] = False, True
sent.clear()
rc = runner.run()
check("black selling out while brown arrives still alerts", len(sent), 1)
check("that alert is the brown parka", BROWN in sent[0][1], True)

# A hand-typed full-width ４ coming into stock must alert like a 4.
CC_FEED["products"][1]["variants"][1]["available"] = True
sent.clear()
rc = runner.run()
check("a full-width ４ restock alerts", len(sent), 1)
check("that alert is the pants in size 4",
      "REVERSIBLE PANTS" in sent[0][1] and "size 4" in sent[0][1], True)
check("the full-width size is stored as ASCII",
      sizes_for("https://coverchord.com/en/products/vcl-p4517?variant=31",
                "coverchord-comoli"), ["3", "4"])

sent.clear()
check("coverchord is silent when nothing changed", (runner.run(), len(sent)), (0, 0))

report("All end-to-end checks passed.")
