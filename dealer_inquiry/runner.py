"""Runs the four steps for one dealership homepage and returns a SiteResult."""
from __future__ import annotations

import os
import re
import time
from dataclasses import asdict, dataclass, field
from typing import Dict, List, Optional
from urllib.parse import urlparse

from playwright.sync_api import Browser
from playwright.sync_api import Error as PlaywrightError

from . import page_scripts as js
from .browser import (captcha_state, dismiss_overlays, goto, looks_blocked, record_dialogs, safe_eval, screenshot,
                      wait_out_challenge)
from .config import LeadInfo, RunOptions
from .forms import fill_form, find_inquiry_form, submit_and_confirm
from .navigation import BlockedError, StepError, open_new_inventory, open_vehicle


@dataclass
class SiteResult:
    homepage: str
    status: str = "failed"   # confirmed | submitted_unconfirmed | dry_run | blocked | failed
    confirmed: bool = False
    stage: str = "homepage"  # last step reached: homepage, inventory, vehicle, form, submit, done
    inventory_url: str = ""
    vehicle_url: str = ""
    vehicle: str = ""
    form_opened_by: str = ""
    fields_filled: Dict[str, str] = field(default_factory=dict)
    evidence: str = ""
    error: str = ""
    network: List[str] = field(default_factory=list)
    screenshots: List[str] = field(default_factory=list)
    duration_s: float = 0.0
    log: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict:
        return asdict(self)


def normalize_url(url: str) -> str:
    url = url.strip()
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url
    return url


def _slug(url: str) -> str:
    host = urlparse(url).netloc or url
    return re.sub(r"[^A-Za-z0-9.-]+", "_", host).strip("_") or "site"


def run_one(browser: Browser, url: str, lead: LeadInfo, opts: RunOptions) -> SiteResult:
    url = normalize_url(url)
    res = SiteResult(homepage=url)
    started = time.time()
    shots = os.path.join(opts.out_dir, _slug(url))
    if opts.screenshots:
        os.makedirs(shots, exist_ok=True)

    def log(msg: str) -> None:
        line = f"[{time.time() - started:5.1f}s] {msg}"
        res.log.append(line)
        if opts.verbose:
            print(f"    {line}", flush=True)

    def stage(name: str) -> None:
        if time.time() - started > opts.timeout_s:
            raise StepError(res.stage, f"time budget of {opts.timeout_s}s used up")
        res.stage = name

    def shot(page, name: str) -> None:
        if opts.screenshots:
            p = screenshot(page, os.path.join(shots, name))
            if p:
                res.screenshots.append(p)

    context = browser.new_context(
        viewport={"width": 1366, "height": 900},
        locale="en-US",
        timezone_id="America/New_York",
    )
    context.set_default_timeout(15000)
    context.set_default_navigation_timeout(45000)
    page = context.new_page()
    record_dialogs(page)
    try:
        # Step 1: homepage
        stage("homepage")
        resp = goto(page, url)
        problem = wait_out_challenge(page)
        if problem or looks_blocked(page, None):
            raise BlockedError("homepage", f"site refused the automated browser (HTTP {resp.status if resp else '?'}, "
                                           f"{problem or 'title ' + repr(page.title())})")
        log(f"homepage loaded: {page.url}")
        closed = dismiss_overlays(page)
        if closed:
            log(f"closed overlays: {closed}")
        shot(page, "1-homepage.png")

        # Step 2: new-vehicle inventory
        stage("inventory")
        res.inventory_url, vehicles = open_new_inventory(page, page.url, log)
        log(f"inventory page: {res.inventory_url} ({len(vehicles)} vehicle links)")
        shot(page, "2-inventory.png")

        # Step 3: a vehicle detail page with an inquiry form
        found = None
        for vehicle in vehicles[: opts.max_vehicles]:
            stage("vehicle")
            try:
                res.vehicle_url = open_vehicle(page, vehicle, log)
            except PlaywrightError as exc:
                log(f"could not open vehicle page: {str(exc).splitlines()[0]}")
                continue
            res.vehicle = safe_eval(page.main_frame, js.VEHICLE_TITLE, default="") or vehicle["text"]
            shot(page, "3-vehicle.png")
            stage("form")
            found = find_inquiry_form(page, log)
            if found:
                break
            log("no inquiry form on this vehicle page; trying the next vehicle")
        if not found:
            raise StepError("form", "no inquiry form found on the vehicle detail page(s)")
        res.form_opened_by = found.via
        log(f"form found (score {found.score}) via {found.via!r}")

        # Step 4: fill and submit
        filled_ids: set = set()
        res.fields_filled = fill_form(found.frame, found.form, lead, res.vehicle, log, already=filled_ids)
        log(f"filled: {res.fields_filled}")
        values = " ".join(res.fields_filled.values())
        if lead.email not in values and lead.phone_digits not in re.sub(r"\D", "", values):
            raise StepError("form", "could not fill the e-mail or phone field")
        shot(found.page, "4-form-filled.png")

        cap = captcha_state(found.page)
        if cap:
            res.status = "blocked"
            raise StepError("form", f"form requires solving a {cap}; the tool does not solve CAPTCHAs")

        if opts.dry_run:
            res.status, res.stage = "dry_run", "done"
            res.evidence = "dry run: form filled, submit not clicked"
            return res

        stage("submit")
        outcome = submit_and_confirm(found, lead, res.vehicle, filled_ids, log)
        res.network = outcome.network
        res.evidence = outcome.evidence
        shot(found.page, "5-after-submit.png")
        if outcome.blocked_by:
            res.status = "blocked"
            res.error = f"site asked for a {outcome.blocked_by} after submit; the tool does not solve CAPTCHAs"
        elif outcome.confirmed:
            res.status, res.confirmed, res.stage = "confirmed", True, "done"
        elif outcome.submitted:
            res.status = "submitted_unconfirmed"
            res.error = "; ".join(outcome.errors[:3])
        else:
            res.error = "; ".join(outcome.errors[:3]) or "could not submit the form"
    except StepError as exc:
        res.error = str(exc)
        if exc.stage:
            res.stage = exc.stage
        if isinstance(exc, BlockedError):
            res.status = "blocked"
        log(f"stopped at {res.stage}: {exc}")
        try:
            shot(page, "x-stopped.png")
        except Exception:
            pass
    except PlaywrightError as exc:
        res.error = f"browser error during {res.stage}: {str(exc).splitlines()[0][:200]}"
        log(res.error)
    except Exception as exc:  # keep going with the next site whatever happens
        res.error = f"unexpected {type(exc).__name__} during {res.stage}: {exc}"
        log(res.error)
    finally:
        res.duration_s = round(time.time() - started, 1)
        try:
            context.close()
        except Exception:
            pass
    return res
