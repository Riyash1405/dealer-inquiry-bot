"""Step 4: find the inquiry form on the vehicle page, fill it, submit, confirm."""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Frame, Page

from . import page_scripts as js
from .browser import (CHAT_HOSTS, NOISE_HOSTS, captcha_state, click, record_dialogs, safe_eval,
                      same_page_or_popup, visible_frames, wait_until)
from .config import LeadInfo
from .keywords import (CONFIRM_URL_RE, ERROR_RE, FORM_THRESHOLD, classify_field, confirmation_snippets,
                       rank_ctas, same_site, score_form, score_submit_button)

Log = Callable[[str], None]

TEXT_KINDS = {"email", "phone", "first_name", "last_name", "full_name", "zip", "comments", "city", "address",
              "date", "other"}


@dataclass
class FoundForm:
    page: Page
    frame: Frame
    form: Dict
    score: int
    via: str                      # which button opened it, or "inline"


@dataclass
class SubmitResult:
    submitted: bool = False
    confirmed: bool = False
    evidence: str = ""
    blocked_by: Optional[str] = None
    errors: List[str] = field(default_factory=list)
    network: List[str] = field(default_factory=list)
    rounds: int = 0


# ---------------------------------------------------------------------------
# Finding the form
# ---------------------------------------------------------------------------

def scan(page: Page, baseline: Optional[set] = None) -> List[Tuple[int, Frame, Dict]]:
    """All form containers in all visible frames, scored, best first."""
    found = []
    for fr in visible_frames(page):
        if fr != page.main_frame and CHAT_HOSTS.search(fr.url or ""):
            continue
        forms = safe_eval(fr, js.SCAN_FORMS, default=[]) or []
        for form in forms:
            for f in form["fields"]:
                f["kind"] = classify_field(f)
            is_new = baseline is not None and (fr.url, form["cmid"]) not in baseline
            found.append((score_form(form, is_new=is_new), fr, form))
    found.sort(key=lambda t: -t[0])
    return found


def _keys(scanned) -> set:
    return {(fr.url, form["cmid"]) for _, fr, form in scanned}


def find_inquiry_form(page: Page, log: Log) -> Optional[FoundForm]:
    """Open the vehicle's inquiry form.

    Order of attempts:
      1. buttons on the page that open a form in place (modal, drawer, scroll-to),
         best label first: "Confirm Availability", "Request Info", "Get ePrice", ...
      2. a lead form already visible on the vehicle page,
      3. buttons that navigate to a separate form page.
    """
    before = scan(page)
    baseline = _keys(before)
    inline = next(((s, fr, f) for s, fr, f in before if s >= FORM_THRESHOLD), None)

    ctas = rank_ctas(safe_eval(page.main_frame, js.COLLECT_CLICKABLES, default=[]) or [])
    in_place = [c for c in ctas if not _navigates(c)]
    navigating = [c for c in ctas if _navigates(c)]
    log(f"form buttons: {[c['text'][:30] for c in ctas[:6]]}; inline form score: {inline[0] if inline else None}")

    for cta in in_place[:5]:
        found = _try_cta(page, cta, baseline, log)
        if found:
            return found

    if inline:
        s, fr, form = inline
        return FoundForm(page, fr, form, s, "inline")

    for cta in navigating[:2]:
        found = _try_cta(page, cta, baseline, log)
        if found:
            return found
    return None


def _navigates(cta: Dict) -> bool:
    href = (cta.get("href") or "").strip()
    return cta.get("tag") == "a" and bool(href) and not href.startswith(("#", "javascript"))


def _try_cta(page: Page, cta: Dict, baseline: set, log: Log) -> Optional[FoundForm]:
    label = cta.get("text") or cta.get("aria") or "?"
    context = page.context
    pages_before = list(context.pages)
    if not click(page.main_frame, cta["mid"]):
        log(f"could not click {label!r}")
        return None
    log(f"clicked {label!r}")
    page.wait_for_timeout(800)
    target = same_page_or_popup(page, pages_before)

    def poll():
        found = scan(target, baseline)
        if found and found[0][0] >= FORM_THRESHOLD:
            return found[0]
        return None

    best = wait_until(target, poll, timeout_s=8, interval_s=0.7)
    if best:
        s, fr, form = best
        # Forms in modals often finish rendering (or swap their content) a moment
        # after they appear: wait briefly, then rescan so field tags are current.
        target.wait_for_timeout(700)
        fresh = scan(target, baseline)
        same = [t for t in fresh if t[2]["cmid"] == form["cmid"] and t[1] == fr]
        if same and same[0][0] >= FORM_THRESHOLD:
            s, fr, form = same[0]
        elif fresh and fresh[0][0] >= FORM_THRESHOLD:
            s, fr, form = fresh[0]
        return FoundForm(target, fr, form, s, label)
    log(f"no form appeared after {label!r}")
    if target is page:
        try:
            page.keyboard.press("Escape")
            page.wait_for_timeout(300)
        except PlaywrightError:
            pass
    return None


# ---------------------------------------------------------------------------
# Filling
# ---------------------------------------------------------------------------

def _valid_options(f: Dict) -> List[Dict]:
    out = []
    for o in f.get("options") or []:
        if o.get("disabled") or not (o.get("value") or "").strip():
            continue
        if re.search(r"^(select|choose|please|--|\s*$)", o.get("text") or "", re.I):
            continue
        out.append(o)
    return out


def text_value(kind: str, f: Dict, lead: LeadInfo, vehicle: str) -> Optional[str]:
    if kind == "email":
        return lead.email
    if kind == "phone":
        return lead.phone_digits
    if kind == "first_name":
        return lead.first_name
    if kind == "last_name":
        return lead.last_name
    if kind == "full_name":
        return lead.full_name
    if kind == "zip":
        return lead.zip_code
    if kind == "comments":
        note = lead.comment
        if vehicle:
            note = f"{note} (Vehicle: {vehicle})"
        return note
    if kind == "city":
        return "New York"
    if kind == "address":
        return "123 Test Street"
    if kind == "date":
        return time.strftime("%Y-%m-%d", time.localtime(time.time() + 5 * 86400))
    if kind == "other":
        t = (f.get("type") or "").lower()
        return "1" if t == "number" else "Test"
    return None


def _norm_value(v: str) -> str:
    return re.sub(r"\s+", " ", (v or "")).strip().lower()


def _set_text(frame: Frame, f: Dict, value: str, kind: str) -> bool:
    loc = frame.locator(f'[data-dlq="{f["mid"]}"]').first
    maxlen = f.get("maxlength")
    if maxlen and kind != "phone" and len(value) > maxlen:
        value = value[:maxlen]

    def matches(got: str) -> bool:
        if kind == "phone":
            digits = re.sub(r"\D", "", got or "")
            return bool(digits) and (digits.endswith(value[-7:]))
        return _norm_value(got) == _norm_value(value)

    try:
        loc.scroll_into_view_if_needed(timeout=3000)
    except PlaywrightError:
        pass
    try:
        loc.fill(value, timeout=5000)
        if not matches(loc.input_value(timeout=2000)):
            # Masked inputs (phone) or key-driven widgets: type it character by character.
            loc.fill("", timeout=3000)
            loc.press_sequentially(value, delay=35, timeout=15000)
        try:
            loc.blur(timeout=2000)
        except PlaywrightError:
            pass
        if matches(loc.input_value(timeout=2000)):
            return True
    except PlaywrightError:
        pass
    # Last resort: set the value through the DOM and fire the events frameworks listen for.
    try:
        loc.evaluate(
            """(el, v) => {
                const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
                Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, v);
                el.dispatchEvent(new Event('input', { bubbles: true }));
                el.dispatchEvent(new Event('change', { bubbles: true }));
                el.dispatchEvent(new Event('blur', { bubbles: true }));
            }""",
            value,
        )
        return matches(loc.input_value(timeout=2000))
    except PlaywrightError:
        return False


def _select(frame: Frame, f: Dict, option: Dict) -> bool:
    loc = frame.locator(f'[data-dlq="{f["mid"]}"]').first
    try:
        loc.select_option(value=option["value"], timeout=4000, force=True)
        return True
    except PlaywrightError:
        try:
            loc.evaluate("""(el, v) => { el.value = v;
                el.dispatchEvent(new Event('input', { bubbles: true }));
                el.dispatchEvent(new Event('change', { bubbles: true })); }""", option["value"])
            return True
        except PlaywrightError:
            return False


def _check(frame: Frame, f: Dict) -> bool:
    loc = frame.locator(f'[data-dlq="{f["mid"]}"]').first
    try:
        loc.check(timeout=3000, force=True)
    except PlaywrightError:
        try:
            loc.evaluate("el => { if (!el.checked) el.click(); }")
        except PlaywrightError:
            return False
    try:
        return bool(loc.evaluate("el => el.checked"))
    except PlaywrightError:
        return False


def fill_form(frame: Frame, form: Dict, lead: LeadInfo, vehicle: str, log: Log,
              *, already: Optional[set] = None, fill_optional_other: bool = False) -> Dict[str, str]:
    """Fill every visible field we understand. Returns {field description: value}.

    `already` holds field ids filled in an earlier round (multi-step forms and
    retries after a validation error), so they are not typed twice.
    """
    filled: Dict[str, str] = {}
    already = already if already is not None else set()
    radios_done = set()
    for f in form["fields"]:
        if not f.get("visible") or f.get("disabled") or f["mid"] in already:
            continue
        kind = f.get("kind") or classify_field(f)
        desc = f.get("label") or f.get("placeholder") or f.get("name") or kind
        ftype = (f.get("type") or "").lower()

        if kind in ("honeypot", "ignore", "sensitive", "marketing"):
            continue

        if ftype == "checkbox":
            if kind == "consent" or f.get("required") or (fill_optional_other and f.get("invalid")):
                if _check(frame, f):
                    filled[desc[:40]] = "checked"
                    already.add(f["mid"])
            continue

        if ftype == "radio":
            group = f.get("name") or f["mid"]
            if group in radios_done:
                continue
            members = [g for g in form["fields"] if (g.get("name") or g["mid"]) == group and g.get("visible")]
            if any(g.get("checked") for g in members):
                radios_done.add(group)
                continue
            if kind != "contact_method" and not any(g.get("required") for g in members) and not fill_optional_other:
                continue
            choice = next((g for g in members if re.search(r"e-?mail", (g.get("label") or "") + " " + (g.get("value") or ""), re.I)), None)
            choice = choice or members[0]
            if _check(frame, choice):
                filled[(choice.get("label") or group)[:40]] = "selected"
                radios_done.add(group)
                already.add(choice["mid"])
            continue

        if f["tag"] == "select":
            if (f.get("value") or "").strip() and not f.get("invalid"):
                continue                      # already has a choice (e.g. a default)
            options = _valid_options(f)
            if not options:
                continue
            if kind == "contact_method":
                option = next((o for o in options if re.search(r"e-?mail", o["text"], re.I)), options[0])
            elif kind == "state":
                option = next((o for o in options if re.fullmatch(r"(ny|new york)", o["text"].strip(), re.I)), options[0])
            elif f.get("required") or f.get("invalid") or fill_optional_other:
                option = options[0]
            else:
                continue
            if _select(frame, f, option):
                filled[desc[:40]] = option["text"]
                already.add(f["mid"])
            continue

        if kind not in TEXT_KINDS:
            continue
        if kind == "other" and not (f.get("required") or f.get("invalid") or fill_optional_other):
            continue
        current = (f.get("value") or "").strip()
        if current and kind not in ("comments",) and not f.get("invalid"):
            continue                          # keep values the site pre-filled
        value = text_value(kind, f, lead, vehicle)
        if value is None:
            continue
        if kind == "comments" and current and lead.comment not in current:
            value = f"{current}\n{value}"
        if _set_text(frame, f, value, kind):
            filled[desc[:40]] = value if kind != "comments" else value[:50] + "..."
            already.add(f["mid"])
        else:
            log(f"could not fill {desc!r}")
    return filled


# ---------------------------------------------------------------------------
# Submitting and confirming
# ---------------------------------------------------------------------------

def pick_submit_button(form: Dict) -> Optional[Dict]:
    scored = [(score_submit_button(b), i, b) for i, b in enumerate(form.get("buttons") or [])]
    scored = [t for t in scored if t[0] > 0]
    if not scored:
        return None
    # Highest score; ties go to the last button (submit buttons sit at the bottom).
    scored.sort(key=lambda t: (-t[0], -t[1]))
    return scored[0][2]


def _rescan_container(frame: Frame, cmid: str, filled_ids: set) -> Optional[Dict]:
    """The same form container, re-read after a submit click.

    If that container is gone or has no visible fields left (a step-1 <div> that
    was hidden when step 2 appeared), fall back to the container that holds the
    fields we already filled, e.g. the enclosing <form>. Never a different form
    (such as a newsletter box) that shares none of our fields.
    """
    forms = safe_eval(frame, js.SCAN_FORMS, default=[]) or []
    for form in forms:
        for f in form["fields"]:
            f["kind"] = classify_field(f)
    same = next((f for f in forms if f["cmid"] == cmid), None)
    if same:
        return same
    related = [f for f in forms if {x["mid"] for x in f["fields"]} & filled_ids]
    related.sort(key=lambda f: len(f["fields"]))
    return related[0] if related else None


def _text_frames(page: Page, form_frame: Frame) -> List[Frame]:
    frames = [page.main_frame]
    if form_frame not in frames and not form_frame.is_detached():
        frames.append(form_frame)
    for fr in page.frames:
        if fr not in frames and not fr.is_detached() and same_site(fr.url or "", page.url or ""):
            frames.append(fr)
    return frames


def _snippets_by_frame(page: Page, form_frame: Frame) -> Dict[Frame, set]:
    out = {}
    for fr in _text_frames(page, form_frame):
        text = safe_eval(fr, js.VISIBLE_TEXT, default="") or ""
        out[fr] = set(confirmation_snippets(text))
    return out


def _click_submit(frame: Frame, form: Dict, log: Log) -> bool:
    button = pick_submit_button(form)
    if button and click(frame, button["mid"]):
        log(f"clicked submit button {button.get('text') or button.get('aria') or button.get('type')!r}")
        return True
    if safe_eval(frame, js.REQUEST_SUBMIT, form["cmid"], default=False):
        log("submitted with form.requestSubmit()")
        return True
    text_fields = [f for f in form["fields"] if f.get("visible") and f["tag"] == "input"]
    if text_fields:
        try:
            frame.locator(f'[data-dlq="{text_fields[-1]["mid"]}"]').first.press("Enter", timeout=3000)
            log("submitted by pressing Enter")
            return True
        except PlaywrightError:
            pass
    return False


def submit_and_confirm(found: FoundForm, lead: LeadInfo, vehicle: str, filled_ids: set, log: Log,
                       wait_s: float = 25) -> SubmitResult:
    """Click submit, then watch for proof that the site accepted the inquiry.

    Confirmation means one of:
      * a new thank-you / success message became visible (page or form iframe),
      * the browser moved to a thank-you / confirmation URL,
      * a JavaScript alert with a thank-you message.
    If validation errors appear, or the form moves to a next step, the newly
    visible fields are filled and submit is clicked again (up to 3 rounds).
    """
    page, frame, form = found.page, found.frame, found.form
    res = SubmitResult()
    url_before = page.url
    frame_url_before = frame.url
    baseline = _snippets_by_frame(page, frame)
    all_dialogs = record_dialogs(page)
    dialogs_before = len(all_dialogs)
    network: List[str] = []
    t_submit = time.time()

    def on_response(r):
        try:
            req = r.request
            if req.method in ("POST", "PUT") and not NOISE_HOSTS.search(r.url):
                network.append(f"{req.method} {r.status} {r.url[:120]}")
        except PlaywrightError:
            pass

    page.on("response", on_response)
    try:
        if not _click_submit(frame, form, log):
            res.errors.append("no submit button found")
            return res
        res.submitted = True
        res.rounds = 1
        last_round = time.time()

        while time.time() - t_submit < wait_s:
            page.wait_for_timeout(600)

            # 1. Thank-you URL.
            if page.url != url_before and CONFIRM_URL_RE.search(page.url):
                res.confirmed, res.evidence = True, f"redirected to {page.url}"
                break
            if (not frame.is_detached() and frame != page.main_frame and frame.url != frame_url_before
                    and CONFIRM_URL_RE.search(frame.url or "")):
                res.confirmed, res.evidence = True, f"form frame moved to {frame.url}"
                break
            # 2. alert("Thank you ...")
            hit = next((m for m in all_dialogs[dialogs_before:] if confirmation_snippets(m)), None)
            if hit:
                res.confirmed, res.evidence = True, f"alert: {hit[:150]}"
                break
            # 3. New confirmation text.
            new = []
            for fr, before in baseline.items():
                if fr.is_detached():
                    continue
                now = set(confirmation_snippets(safe_eval(fr, js.VISIBLE_TEXT, default="") or ""))
                new += sorted(now - before)
            for fr in _text_frames(page, frame):
                if fr not in baseline:
                    new += confirmation_snippets(safe_eval(fr, js.VISIBLE_TEXT, default="") or "")
            if new:
                res.confirmed, res.evidence = True, f"page shows: {new[0]}"
                break
            # 4. A CAPTCHA challenge we must not solve.
            cap = captcha_state(page)
            if cap and ("challenge" in cap.lower() or time.time() - t_submit > 4):
                res.blocked_by = cap
                break
            # 5. Validation errors or a next step: fill what is now visible and resubmit.
            if time.time() - last_round > 3 and res.rounds < 3 and not frame.is_detached():
                current = _rescan_container(frame, form["cmid"], filled_ids)
                if current is None:
                    continue
                errs = safe_eval(frame, js.FORM_ERRORS, form["cmid"], default={}) or {}
                messages = [m for m in errs.get("messages", []) if ERROR_RE.search(m)]
                invalid = set(errs.get("invalid") or []) | {f["mid"] for f in current["fields"] if f.get("invalid")}
                live = [f for f in current["fields"] if f.get("visible") and not f.get("disabled")]
                known = {f["mid"] for f in form["fields"] if f.get("visible")}
                # Fields that showed up after the click (multi-step forms).
                new_fields = [f for f in live if f["mid"] not in known and f["mid"] not in filled_ids
                              and f.get("kind") not in ("honeypot", "ignore", "sensitive", "marketing")]
                unfilled_invalid = [f for f in live if f["mid"] in invalid and f["mid"] not in filled_ids]
                # If the boxes we filled are empty again with no error shown, the site
                # most likely reset the form after a successful submit: never resubmit then.
                reset = [f for f in live if f["mid"] in filled_ids and f["tag"] != "select"
                         and (f.get("type") or "") not in ("checkbox", "radio") and not (f.get("value") or "").strip()]
                if messages:
                    res.errors = messages
                if (messages or new_fields or unfilled_invalid) and not (reset and not messages):
                    log(f"round {res.rounds + 1}: {len(new_fields)} new field(s), "
                        f"{len(unfilled_invalid)} invalid; errors: {messages[:3]}")
                    if messages:   # retype fields the site flagged
                        for mid in invalid:
                            filled_ids.discard(mid)
                    fill_form(frame, current, lead, vehicle, log, already=filled_ids, fill_optional_other=True)
                    if _click_submit(frame, current, log):
                        res.rounds += 1
                    form = current
                    last_round = time.time()
    finally:
        res.network = network[:10]
        try:
            page.remove_listener("response", on_response)
        except Exception:
            pass

    if res.submitted and not res.confirmed and not res.blocked_by:
        gone = not safe_eval(frame, js.IS_MARK_VISIBLE, form["cmid"], default=False) if not frame.is_detached() else True
        if gone and network:
            res.evidence = "form closed and the site accepted a POST, but showed no thank-you message"
        elif res.errors:
            res.evidence = f"validation errors: {res.errors[:3]}"
        else:
            res.evidence = "no confirmation message within %ds" % wait_s
    return res
