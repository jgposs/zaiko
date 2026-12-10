"""COMOLI at COVERCHORD — coverchord.com (Tokyo)

A third shop for a brand already watched, so its own site key and state for
the reasons in neighbour.py: separate size runs, separate sell-through, and a
merged entry would let one shop's sold-out hide the other's restock.

Shopify. What is specific to this store, from reading its feed in Dec 2026:

- Options are named in Japanese (カラー, サイズ). The base class matches サイズ;
  this is the shop it was written for in practice.
- Most products come in two colours (BLACK and BROWN on the same handle), so
  colour is part of the identity — see `split_by_colour` in shopify.py.
- The English storefront lives under `/en`. The feed answers there with
  English titles, and product pages open there, so both use the prefix.
- The collection is COMOLI only. A knit cap is "ONE SIZE", which can't be
  mistaken for a 4.
"""

from __future__ import annotations

from .shopify import ShopifyCollectionAdapter

STORE = "https://coverchord.com"
LOCALE = "/en"


class Coverchord(ShopifyCollectionAdapter):
    key = "coverchord-comoli"
    label = "COMOLI (COVERCHORD)"
    base_url = STORE
    listing_url = f"{STORE}{LOCALE}/collections/comoli"
    product_url_prefix = f"{STORE}{LOCALE}/products"
    target_sizes = ("4", "5")
    accept_language = "en"
    split_by_colour = True
