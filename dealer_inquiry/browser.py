"""Browser helpers: navigation, robust clicking, overlays, frames, CAPTCHA detection."""
from __future__ import annotations

import re
import time
from typing import Iterable, List, Optional

from playwright.sync_api import Frame, Page
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeout

from . import page_scripts as js
from .keywords import CHALLENGE_TEXT_RE, CHALLENGE_TITLE_RE, is_dismiss_button

BLOCKED_TITLE_RE = re.compile(r"access denied|attention required|just a moment|forbidden|request blocked|"
                              r"are you a robot|pardon our interruption|security check", re.I)

# Third-party analytics/ads traffic that says nothing about the form submission.
NOISE_HOSTS = re.compile(r"google-analytics|googletagmanager|doubleclick|facebook|fbcdn|bing\.com|clarity\.ms|"
                         r"hotjar|newrelic|nr-data|segment|optimizely|adsrvr|criteo|tiktok|snapchat|pinterest|"
                         r"linkedin|twitter|quantserve|scorecardresearch|demdex|omtrdc|cookielaw|onetrust|"
                         r"accessibe|acsbapp|sentry|datadog|fullstory|mouseflow|crazyegg|liveperson|gubagoo|"
                         r"carnow|activengage|podium|recaptcha|gstatic", re.I)


def record_dialogs(page: Page) -> List[str]:
    """Accept JavaScript alert()/confirm() boxes so they never block the run, and
    remember their text (some sites say "Thank you" in an alert)."""
    existing = getattr(page, "_dlq_dialogs", None)
    if existing is not None:
        return existing
    messages: List[str] = []
    setattr(page, "_dlq_dialogs", messages)

    def handler(dialog):
        messages.append(dialog.message or "")
        try:
            if dialog.type in ("alert", "confirm"):
                dialog.accept()
            else:
                dialog.dismiss()
        except PlaywrightError:
            pass

    page.on("dialog", handler)
    return messages


# Chat / texting widgets often ask for name + e-mail + phone before a chat starts.
# They look like lead forms but are not the vehicle inquiry, so their iframes are skipped.
CHAT_HOSTS = re.compile(r"gubagoo|carnow|activengage|podium|livechat|liveperson|drift|intercom|tawk|zendesk|"
                        r"contactatonce|conversations|messenger|smooch|purecars-chat|sms", re.I)


def goto(page: Page, url: str, timeout_ms: int = 45000):
    """Navigate and wait until the page is usable (not necessarily fully idle)."""
    resp = page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
    settle(page)
    return resp


def settle(page: Page, idle_ms: int = 6000) -> None:
    """Give client-side rendering a moment. Dealer sites rarely reach true network idle
    (chat widgets, trackers), so a timeout here is expected and ignored."""
    try:
        page.wait_for_load_state("load", timeout=idle_ms)
    except PlaywrightError:
        pass
    try:
        page.wait_for_load_state("networkidle", timeout=idle_ms)
    except PlaywrightError:
        pass


def looks_blocked(page: Page, status: Optional[int]) -> bool:
    try:
        title = page.title()
    except PlaywrightError:
        title = ""
    return (status in (403, 429, 503)) or bool(BLOCKED_TITLE_RE.search(title or ""))


def challenge_state(page: Page) -> Optional[str]:
    """Describe a bot-check interstitial (Cloudflare "Just a moment...", etc.) or None."""
    try:
        title = page.title() or ""
    except PlaywrightError:
        title = ""
    if CHALLENGE_TITLE_RE.search(title):
        return f"bot-check page titled {title!r}"
    text = safe_eval(page.main_frame, "() => (document.body ? document.body.innerText : '').slice(0, 3000)",
                     default="") or ""
    m = CHALLENGE_TEXT_RE.search(text)
    if m:
        return f"bot-check page ({m.group(0)!r})"
    return None


def wait_out_challenge(page: Page, timeout_s: float = 20) -> Optional[str]:
    """If the page is a bot check, give it time to clear by itself (some do, in a
    normal browser window). Never clicks anything. Returns a description if it is
    still there afterwards, else None."""
    if not challenge_state(page):
        return None
    if wait_until(page, lambda: "clear" if not challenge_state(page) else None, timeout_s, interval_s=1.0):
        settle(page, 4000)
        return None
    return challenge_state(page) or "bot-check page"


def visible_frames(page: Page) -> List[Frame]:
    """Main frame first, then child frames whose <iframe> element is visible."""
    frames = [page.main_frame]
    for fr in page.frames:
        if fr == page.main_frame or fr.is_detached():
            continue
        try:
            el = fr.frame_element()
            box = el.bounding_box()
            if box and box["width"] > 40 and box["height"] > 40 and el.is_visible():
                frames.append(fr)
        except PlaywrightError:
            continue
    return frames


def safe_eval(frame: Frame, script: str, arg=None, default=None):
    try:
        return frame.evaluate(script, arg) if arg is not None else frame.evaluate(script)
    except PlaywrightError:
        return default


def click(frame: Frame, mid: str, timeout_ms: int = 5000) -> bool:
    """Click an element tagged by page_scripts. Falls back to force-click and a DOM
    click when a cookie banner or chat bubble covers it."""
    loc = frame.locator(f'[data-dlq="{mid}"]').first
    for attempt in ("normal", "force", "dom"):
        try:
            if attempt == "normal":
                loc.click(timeout=timeout_ms)
            elif attempt == "force":
                loc.click(timeout=timeout_ms, force=True)
            else:
                loc.evaluate("el => el.click()")
            return True
        except PlaywrightError:
            continue
    return False


def dismiss_overlays(page: Page, max_clicks: int = 4) -> List[str]:
    """Close cookie banners and promotional pop-ups before interacting.

    Only buttons that sit in a dialog or a fixed/sticky layer are considered, and
    the privacy-preserving option (reject / necessary only / close) is preferred;
    "accept all" is never clicked.
    """
    clicked: List[str] = []
    try:
        page.keyboard.press("Escape")
    except PlaywrightError:
        pass
    items = safe_eval(page.main_frame, js.COLLECT_CLICKABLES, default=[]) or []
    for it in items:
        if len(clicked) >= max_clicks:
            break
        if not (it.get("in_dialog") or it.get("fixed")):
            continue
        href = (it.get("href") or "").strip()
        if href and not href.startswith(("#", "javascript")):
            continue
        if is_dismiss_button(it):
            if click(page.main_frame, it["mid"], timeout_ms=2000):
                clicked.append(it.get("text") or it.get("aria") or "?")
                page.wait_for_timeout(400)
    return clicked


def same_page_or_popup(page: Page, pages_before: List[Page]) -> Page:
    """If the last click opened a new tab, switch to it; otherwise stay."""
    new = [p for p in page.context.pages if p not in pages_before and not p.is_closed()]
    if not new:
        return page
    popup = new[-1]
    record_dialogs(popup)
    try:
        popup.wait_for_load_state("domcontentloaded", timeout=15000)
    except PlaywrightError:
        pass
    settle(popup, 4000)
    return popup


def captcha_state(page: Page) -> Optional[str]:
    """Report an interactive CAPTCHA the tool cannot (and will not) solve.

    Invisible reCAPTCHA / v3 badges are fine; a visible "I'm not a robot" box or
    an image challenge is not. Returns a short description or None.
    """
    for fr in page.frames:
        url = fr.url or ""
        kind = None
        if re.search(r"recaptcha/(api2|enterprise)/anchor", url) and "size=invisible" not in url:
            kind = "reCAPTCHA checkbox"
        elif re.search(r"recaptcha/(api2|enterprise)/bframe", url):
            kind = "reCAPTCHA challenge"
        elif "hcaptcha.com" in url and ("checkbox" in url or "challenge" in url):
            kind = "hCaptcha"
        elif "challenges.cloudflare.com" in url:
            kind = "Cloudflare Turnstile"
        if not kind:
            continue
        try:
            el = fr.frame_element()
            box = el.bounding_box()
            if el.is_visible() and box and box["width"] > 60 and box["height"] > 40:
                return kind
        except PlaywrightError:
            continue
    return None


def screenshot(page: Page, path: str) -> Optional[str]:
    try:
        page.screenshot(path=path, timeout=10000)
        return path
    except PlaywrightError:
        return None


def wait_until(page: Page, predicate, timeout_s: float, interval_s: float = 0.5):
    """Poll predicate() until it returns something truthy or time runs out.

    Uses page.wait_for_timeout (not time.sleep) so Playwright keeps processing
    page events such as JavaScript alert() dialogs while we wait.
    """
    end = time.time() + timeout_s
    while True:
        try:
            value = predicate()
        except (PlaywrightError, PlaywrightTimeout):
            value = None
        if value:
            return value
        if time.time() >= end:
            return None
        try:
            page.wait_for_timeout(int(interval_s * 1000))
        except PlaywrightError:
            time.sleep(interval_s)
