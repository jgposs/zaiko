# Decisions

Why things are the way they are, including the parts that were wrong first.
Newest last.

## Engine + adapters, rather than one script per brand

The monitor began as a single Comoli script. Generalising it as "core engine,
one adapter per brand" was chosen over copying the script because the valuable
part isn't the parsing — it's the careful failure handling, and that should
exist once. A brand is now one file and one registry line.

## An adapter's contract is `collect()`, not `parse_page()`

The first version of the contract assumed every site works like Comoli: a
listing, then one request per product. Graphpaper is Shopify and needs neither —
one JSON request returns the whole catalogue. Rather than bend Graphpaper into
the wrong shape, the contract became "yield what's in stock, however you like",
which is the only thing the two sites genuinely have in common.

## Three-valued stock, not two

`None` (couldn't read) is deliberately distinct from `[]` (read, nothing in
stock). This is the single most important decision in the codebase and the one
most often got wrong. See `docs/ARCHITECTURE.md`.

## Safety lives in the engine

Size normalisation was originally done per-adapter and moved to the engine after
noticing that a new adapter spelling sizes differently from its own
`target_sizes` would match nothing, silently, forever. The general rule: the
adapter is the thing most likely to be written quickly and wrongly, so it should
own as little as possible.

## Daily, not every 30 minutes

The monitor ran `*/30 * * * *` from May to August 2026, which exhausted the
private repo's Actions minutes and got the account billing-blocked on 19 August.
The block went unnoticed for six days — the monitor had simply stopped running
while appearing to be fine.

The schedule is now daily. Making the repo public removed the cost constraint,
so a higher frequency is affordable again, but the README's "note on use" asks
forks not to hammer small brands and it would be poor form to ignore that
ourselves. Daily suits how these labels drop.

## Seeding

`state.json` was never committed under the old setup, so a fresh checkout
treated the entire catalogue as new — 164 alerts across ~21 pushes on first run.
`--seed` records current stock without notifying. The cost is that anything
in stock at seed time is invisible until it sells out and returns.

## Public repo, MIT

Made public partly for free Actions minutes, partly to share the approach. The
licence is for the warranty disclaimer more than the permission grant: this is a
script that makes requests to other people's sites, and it should say plainly
that it comes with no warranty.

The README leads with a "note on use" for the same reason — the politeness
settings are load-bearing, and a fork that turns the frequency up would be a
real nuisance to a business that never asked to be monitored.

---

## Mistakes, and what they cost

Kept because the pattern in them is more useful than any individual fix.

**The monitor was dead for six days and nothing said so.** A billing block
produced runs that completed in two seconds with no runner. Silence looked
exactly like "nothing in your size". Everything in the failure-alarm design
descends from this.

**Alerts were generated, undelivered, and recorded as seen.** Three separate
paths: a refused Pushover push, an alarm firing after products were already
staged, and an exception midway through `collect()`. In each case the run
reported success and the alert was gone forever. Fixed by the rule that an
unhealthy run restores the state it started with.

**`last_seen` was stamped every run.** Added for pruning; it made `state.json`
produce a ~260-line diff daily with no stock having moved, destroying the git
history that the file is committed *for*. Now refreshed only once a week.
The lesson generalised: **before adding a field to a state entry, ask what it
does to the diff of an unchanged run.**

**A reshuffled list counted as a change.** Immediately after the `last_seen`
fix, the next run still committed a diff: the same sizes had come back in a
different order and `changed_at` was stamped for it. Sizes are now compared as
sets. Two non-changes writing themselves into the history in two days is the
argument for the standing question — **any write to a state entry must justify
itself against the diff of an unchanged run.**

**A test passed for the wrong reason — twice.** First, an assertion of the form
`url in body` passed trivially against an empty string. Second, the test for the
`last_seen` fix compared two runs that both landed in the same second, so
second-resolution timestamps matched even while being rewritten. Both were
caught only by mutation testing.

Hence the standing rule: **after fixing something, break it again and watch the
test fail.** A green suite is evidence of nothing until you've seen it go red
for the reason you expect.

**The schedule was described from the file, not the run history.** The workflow
said daily, so it was called daily — but the repo had actually been running
every 30 minutes until a week earlier. Read what a system *did*, not only what
its config says it should do.

**A deleted Shopify collection answers 200 with an empty list.** Found while
adding the Neighbour store, by asking the live site for a collection that
doesn't exist rather than assuming it would 404. Every status-code check in the
world would have called that feed healthy, and the run would have recorded
COMOLI as sold out in every size at that shop and then said nothing again. It
was already handled — `total == 0` raises `SiteLooksBroken` — but by accident
rather than intent, and untested. Now both. The general form: **ask what a
watched thing's disappearance actually looks like on the wire, and check that
the code can tell it from an ordinary quiet day.**

**One brand can need two adapters.** COMOLI is watched at its own mailorder and
at a stockist. They are separate site keys with separate state, because a
garment sold out in Japan and in stock in Vancouver is not one fact, and
merging them would silence the shop that has it.

**A null size became the string "None", and that read as success.** Found by
reviewing the Shopify adapter for null dereferences rather than by anything
going wrong. `variant.get("option2", "")` returns the default only when the key
is *absent*; Shopify sends the key with a null value, so `str()` turned it into
`"None"` — a size token that normalises fine, matches no target, and leaves the
product recorded as read-and-uninteresting. Every other bug of this shape in
this repo has been an adapter returning `[]` where it meant `None`; this one
returned a populated list, which is worse, because a non-empty answer looks
healthier than an empty one. It had never fired in the wild — 310 state entries,
zero `NONE` values — and would have stayed invisible when it did.

The generalisation, which is now the third variant of the same lesson: **the
dangerous failure is not the one that returns nothing, it is the one that
returns something plausible.** `[]` for unknown, the colour where the size
should be, and `"None"` for a null are all the same mistake — a confident
answer the adapter had no right to give.

## December 2026: COMOLI only, an alarm for stuck pages, and a check-in

James reported no COMOLI alerts "in a while" and asked for Graphpaper and the
other non-COMOLI brands to go. Graphpaper and KENT were removed; Neighbour
stays, since it only watches COMOLI. The adapter layer and
`ShopifyCollectionAdapter` stay for future brands.

**What the diagnosis found.** Every scheduled run since October was green, and
the 9 December log read 17 comoli.jp products and 59 at Neighbour with zero
failures. The last comoli.jp alert was 4 September (Surplus L/S T-shirt, size
4); Neighbour's last was 5 November (two items in size 4), and Pushover
accepted it. In state history, no comoli.jp product gained a 4 or 5 after
September, and the winter arrivals were first recorded with size 4 already
absent. So the monitor was not broken in any way the logs or state can show.
Most likely the drops sold out in size 4 before a once-a-day run saw them.
Runs also fire between 2 and 14 hours after the 00:05 JST schedule.

The logs did show something unexplained: several products list sizes 1 and 3
with 2 neither in stock nor sold out. That could be the shop or the parser.
One way the parser could drop a size like that was found and fixed (the
full-width digit trap in `ADDING_A_BRAND.md`). Whether that is what happens on
the live pages was **not verified**, because the sandbox can't reach comoli.jp.

**The real gap was that the question couldn't be answered.** Nothing in the
monitor could tell "a quiet autumn" from "silently not working". Two changes
close it:

- **A product unreadable for `UNREADABLE_ALARM_DAYS` is named in an alarm.**
  Below `MAX_FAILURE_RATIO` a broken page used to be skipped every day while
  the run reported healthy. That garment had stopped being watched, and the
  only trace was a `[SKIP]` line. A one-time `unreadable_since` marker holds
  the date; it never churns, so an unchanged run is still byte-identical.
- **A weekly check-in.** This reverses the "No heartbeat" known gap in
  `ROADMAP.md`. One quiet push a week was judged a fair cost for silence that
  can be trusted, and it covers the failures no alarm can send: Actions not
  running and Pushover not delivering. It reads nothing from the shops, so it
  costs them nothing.

One test had passed for the wrong reason while it was being written, the
pattern this repo keeps meeting. "No check-in on a seed run" counted pushes,
but seed mode's sender only prints, so it could not fail. Mutation testing
caught it, and it now checks what was printed.


## December 2026: three more COMOLI stockists, and full-width sizes

James asked for shops that sometimes get COMOLI in a 4 or 5. Of six Shopify
candidates he chose COVERCHORD (Tokyo; he knows the shop), Mohawk General
Store (LA; size 4 in stock the day it was checked) and Incu (Sydney; 4 and 5
in stock on several items). Harresoe, Collect Store and DIVERSE were also
found and left for later.

**New: per-colour reading in the Shopify base.** COVERCHORD lists BLACK and
BROWN on one handle. Mohawk and Incu use one colour per handle today but
declare the option, so they split too. Read as one product, a 4 in either colour keeps "4 in
stock" true, so Black/4 selling out while Brown/4 arrives changes nothing and
sends nothing. `split_by_colour` makes each colour its own Stock, keyed by the
lowest variant id of that colour (`?variant=`), which is stable run to run and
opens the right colour from the push. Neighbour doesn't set it, so its state
keys are unchanged.

**Fixed: `normalize_size` didn't fold full-width digits.** Found while reading
DIVERSE's feed, where one parka's size 4 is `４`. comoli.py already folded
NFKC on its own, but nothing else did, so any other shop typing sizes by hand
would read a 4 in stock as "nothing in your size": a green run, and silence.
NFKC in the shared normaliser is a no-op on ASCII, and `state.json` held no
non-ASCII sizes, so no existing entry changes.

**Not seeded on purpose.** Seeding hides whatever is in stock at seed time. The
point of adding these shops is the size 4s they have, so the first run is left
to announce them; the collections are small (Mohawk had 15 products, Incu
about 20).
