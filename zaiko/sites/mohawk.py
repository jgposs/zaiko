"""COMOLI at Mohawk General Store — mohawkgeneralstore.com (Los Angeles)

Another stockist with its own site key and state; see neighbour.py for why
shops carrying the same brand are never merged.

Shopify. From reading the feed in Dec 2026:

- Every product has Color (position 1) and Size (position 2). Each product
  carries a single colour today, but the option is there, so the feed is read
  per colour: if the shop ever lists two colours on one handle, a restock in
  the second one is still news rather than masked by the first.
- The men's collection includes the Ten c x COMOLI pieces on the Italian
  scale (IT48–IT52). Those can't collide with a target of 4 or 5. The shop
  also has a combined `comoli` collection; the men's one is what's watched.
"""

from __future__ import annotations

from .shopify import ShopifyCollectionAdapter

STORE = "https://www.mohawkgeneralstore.com"


class Mohawk(ShopifyCollectionAdapter):
    key = "mohawk-comoli"
    label = "COMOLI (Mohawk)"
    base_url = STORE
    listing_url = f"{STORE}/collections/comoli-men"
    target_sizes = ("4", "5")
    accept_language = "en"
    split_by_colour = True
