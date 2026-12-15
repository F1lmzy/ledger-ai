"""Reverse pricing dependencies shared with 5A issue and clause previews."""

import re
from collections import defaultdict


def pricing_edges(keys):
    keys = set(keys)
    principals = {k for k in keys if k.startswith(("safe:", "cap:"))}
    cash = {k for k in keys if k.startswith("cash:") or k == "lead_cash"}
    if not principals and not (cash and {"post_money", "pool_percent"} <= keys):
        return {}
    edges = defaultdict(set)
    for key in principals:
        edges[key].add("safe_dilution_fraction")
    for key in ("common_outstanding", "plan_reserve", "safe_dilution_fraction"):
        edges[key].add("safe_company_capitalization")
    for name in {k.split(":", 1)[1] for k in principals}:
        price = "safe_price:" + name
        shares = "safe_shares:" + name
        edges["safe_company_capitalization"].add(price)
        edges[price].add(shares)
        edges[shares].update(("post_closing_fd", "exhibit_a"))
    for key in cash:
        edges[key].add("committed_cash_total")
    for key in ("committed_cash_total", "post_money", "pool_percent"):
        edges[key].add("residual_ownership_fraction")
    for key in ("common_outstanding", "options_outstanding", "residual_ownership_fraction"):
        edges[key].add("post_closing_fd")
    edges["post_closing_fd"].update(("cash_share_price", "target_available_pool"))
    edges["target_available_pool"].add("pool_increase")
    edges["plan_reserve"].add("pool_increase")
    edges["pool_increase"].add("new_plan_reserve")
    for key in cash:
        shares = "cash_shares:" + key
        edges["cash_share_price"].add(shares)
        edges[shares].add("exhibit_a")
    for key in keys:
        if key.startswith("position:"):
            edges[key].add("exhibit_a")
    return edges


def clause_references(text, affected):
    if "exhibit_a" in affected and re.search(r"\bexhibit\s+a\b", text, re.I):
        yield "exhibit_a"
    if "cash_share_price" in affected and re.search(
        r"\b(?:purchase price.{0,100}per share|price per share|per.share price)\b", text, re.I
    ):
        yield "cash_share_price"
    if "safe_company_capitalization" in affected and re.search(
        r"\b(?:conversion (?:price|shares)|safe price|converting securities)\b", text, re.I
    ):
        yield "safe_company_capitalization"
    if "pool_increase" in affected and re.search(r"\b(?:option pool|pool increase)\b", text, re.I):
        yield "pool_increase"
