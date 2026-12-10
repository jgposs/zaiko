"""COMOLI at Incu — incu.com (Sydney)

Another stockist with its own site key and state; see neighbour.py for why
shops carrying the same brand are never merged.

Shopify. From reading the feed in Dec 2026:

- Options are Colour (position 1) and Size (position 2). Incu splits colours
  into separate handles today, but the option is there, so the feed is read
  per colour like the other two stockists: two colours on one handle later
  would otherwise let one mask the other's restock.
- Every product in the collection was vendor Comoli and tagged `mens`. Incu
  is one of the few shops seen buying size 5 (jersey and waffle long sleeves).
"""

from __future__ import annotations

from .shopify import ShopifyCollectionAdapter

STORE = "https://www.incu.com"


class Incu(ShopifyCollectionAdapter):
    key = "incu-comoli"
    label = "COMOLI (Incu)"
    base_url = STORE
    listing_url = f"{STORE}/collections/comoli"
    target_sizes = ("4", "5")
    accept_language = "en"
    split_by_colour = True
