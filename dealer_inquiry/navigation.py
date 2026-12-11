"""Steps 2 and 3: homepage -> new-vehicle inventory -> one vehicle detail page."""
from __future__ import annotations

import re
from typing import Callable, Dict, List, Tuple
from urllib.parse import urljoin, urlparse

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page

from . import page_scripts as js
from .browser import dismiss_overlays, goto, safe_eval, wait_out_challenge, wait_until
from .keywords import (INVENTORY_NEGATIVE, INVENTORY_THRESHOLD, VDP_NEGATIVE, looks_like_vdp, rank_inventory_links,
                       rank_vdp_links, same_site, score_inventory_link, strip_fragment)


class StepError(Exception):
    """A step failed; `stage` says which one (reported in the results)."""

    def __init__(self, stage: str, message: str):
        super().__init__(message)
        self.stage = stage


class BlockedError(StepError):
    """The site put up a bot check that did not clear by itself."""


# Used only if no link on the homepage looks like the new-inventory page. These are
# the listing paths of the most common dealer website platforms (DealerOn,
# Dealer.com, Dealer Inspire, Sincro, ...), joined to the homepage the user gave.
FALLBACK_INVENTORY_PATHS = [
    "/searchnew.aspx",
    "/new-inventory/index.htm",
    "/new-vehicles/",
    "/new-inventory/",
    "/inventory/new/",
    "/VehicleSearchResults?search=new",
    "/new-cars/",
    "/search/new/",
]

NAV_MENU_RE = re.compile(r"^(new|new vehicles|new inventory|shop|shop new|inventory|vehicles|shop vehicles|"
                         r"showroom|cars)$", re.I)


def collect_links(page: Page) -> List[Dict]:
    return safe_eval(page.main_frame, js.COLLECT_LINKS, default=[]) or []


def check_not_blocked(page: Page, stage: str) -> None:
    problem = wait_out_challenge(page)
    if problem:
        raise BlockedError(stage, f"site showed a {problem} that did not clear by itself; "
                                  "the tool does not solve bot checks")


def find_inventory_links(page: Page, homepage: str) -> List[Dict]:
    """Rank homepage links by how much they look like the new-inventory link.

    Menus are usually in the DOM even when collapsed, so reading every <a> finds
    them. If nothing qualifies, hover the top-level menu items (some menus are
    rendered on hover) and look again.
    """
    ranked = rank_inventory_links(collect_links(page), page.url or homepage)
    if ranked:
        return ranked
    items = safe_eval(page.main_frame, js.COLLECT_CLICKABLES, default=[]) or []
    for it in items:
        if NAV_MENU_RE.match((it.get("text") or "").strip()):
            try:
                page.main_frame.locator(f'[data-dlq="{it["mid"]}"]').first.hover(timeout=2000)
                page.wait_for_timeout(500)
            except PlaywrightError:
                continue
    return rank_inventory_links(collect_links(page), page.url or homepage)


def wait_for_vehicle_links(page: Page, timeout_s: float = 20) -> List[Dict]:
    """Inventory pages render their listings with JavaScript and often lazy-load,
    so poll for vehicle links, scrolling down a screen at a time between polls."""
    state = {"scrolls": 0}

    def poll():
        ranked = rank_vdp_links(collect_links(page), page.url)
        if ranked:
            return ranked
        if state["scrolls"] < 8:
            state["scrolls"] += 1
            try:
                page.mouse.wheel(0, 900)
            except PlaywrightError:
                pass
        return None

    return wait_until(page, poll, timeout_s, interval_s=1.0) or []


def sub_listing_links(page: Page, current_url: str) -> List[str]:
    """On an inventory page that shows model tiles instead of cars (e.g.
    /inventory/new -> /inventory/new/nissan/rogue), the links one level down."""
    base = urlparse(current_url).path.rstrip("/")
    seen, found = set(), []
    for link in collect_links(page):
        href = strip_fragment(link.get("href") or "")
        if not href or href in seen or not same_site(href, current_url):
            continue
        p = urlparse(href)
        if p.path.rstrip("/") == base or looks_like_vdp(href):
            continue
        if INVENTORY_NEGATIVE.search(p.path) or VDP_NEGATIVE.search(p.path):
            continue
        deeper = bool(base) and p.path.startswith(base + "/")
        if not deeper and score_inventory_link(href, link.get("text") or "", current_url) < INVENTORY_THRESHOLD:
            continue
        seen.add(href)
        found.append((0 if link.get("visible") else 1, link.get("i", 0), href))
    found.sort()
    return [h for _, _, h in found]


def _vehicles_here_or_one_level_down(page: Page, log: Callable[[str], None]) -> List[Dict]:
    vehicles = wait_for_vehicle_links(page, timeout_s=6)
    if vehicles:
        return vehicles
    subs = sub_listing_links(page, page.url)
    if not subs:                       # no model tiles: maybe the listing is just slow
        vehicles = wait_for_vehicle_links(page, timeout_s=14)
        if vehicles:
            return vehicles
        subs = sub_listing_links(page, page.url)
    start = page.url
    for sub in subs[:2]:
        log(f"no vehicle links on {start}; trying the listing one level down: {sub}")
        try:
            goto(page, sub)
        except PlaywrightError:
            continue
        check_not_blocked(page, "inventory")
        vehicles = wait_for_vehicle_links(page, timeout_s=15)
        if vehicles:
            return vehicles
    return []


def open_new_inventory(page: Page, homepage: str, log: Callable[[str], None]) -> Tuple[str, List[Dict]]:
    """From the homepage, open the new-vehicle inventory page.

    Returns the inventory URL and the ranked vehicle-detail links found on it.
    """
    candidates = find_inventory_links(page, homepage)
    log(f"inventory link candidates: {[(c['text'][:30], c['href'], c['total']) for c in candidates[:4]]}")
    tried = set()
    for cand in candidates[:4]:
        href = cand["href"]
        if href in tried:
            continue
        tried.add(href)
        try:
            goto(page, href)
        except PlaywrightError as exc:
            log(f"could not open {href}: {str(exc).splitlines()[0]}")
            continue
        check_not_blocked(page, "inventory")
        dismiss_overlays(page)
        vehicles = _vehicles_here_or_one_level_down(page, log)
        if vehicles:
            return page.url, vehicles
        log(f"no vehicle links on {href}")

    # Fallback: try the listing paths that common dealer platforms use.
    log("no usable inventory link on the homepage; trying common inventory paths")
    for path in FALLBACK_INVENTORY_PATHS:
        url = urljoin(homepage, path)
        if url in tried:
            continue
        tried.add(url)
        try:
            resp = goto(page, url, timeout_ms=30000)
        except PlaywrightError:
            continue
        if resp is not None and resp.status >= 400:
            continue
        check_not_blocked(page, "inventory")
        vehicles = wait_for_vehicle_links(page, timeout_s=12)
        if vehicles:
            return page.url, vehicles
    raise StepError("inventory", "could not find a new-vehicle inventory page with vehicle listings")


def open_vehicle(page: Page, vehicle: Dict, log: Callable[[str], None]) -> str:
    """Open one vehicle's detail page and return its URL."""
    log(f"opening vehicle: {vehicle['text'][:60]!r} -> {vehicle['href']}")
    goto(page, vehicle["href"])
    check_not_blocked(page, "vehicle")
    dismiss_overlays(page)
    return page.url
