"""End-to-end runs against the local mock dealerships in tests/sites/.

Each mock site reproduces patterns seen on real dealer platforms (see the
comment at the top of each HTML file). The local server records every POST, so
these tests check what the dealership actually received, not just what the tool
printed.
"""
import pytest
from playwright.sync_api import sync_playwright

from dealer_inquiry.config import LeadInfo, RunOptions
from dealer_inquiry.runner import run_one
from fixture_server import start_site


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as pw:
        b = pw.chromium.launch(headless=True)
        yield b
        b.close()


def _run(browser, site, tmp_path, dry_run=False):
    server, url, submissions = start_site(site)
    try:
        opts = RunOptions(dry_run=dry_run, out_dir=str(tmp_path), timeout_s=120)
        return run_one(browser, url, LeadInfo(), opts), submissions
    finally:
        server.shutdown()


def _assert_one_lead(submissions):
    real = [s for s in submissions if not s["spam"]]
    assert len(submissions) == 1 and len(real) == 1, submissions
    values = " ".join(str(v) for v in real[0]["data"].values())
    assert "test.lead@example.com" in values
    assert "Test" in values and "Lead" in values
    assert "555" in values and "0123" in values


@pytest.mark.parametrize("site,how", [
    ("alpha", "page shows"),          # DealerOn-like: modal in page-wide ASP.NET form, fetch() submit
    ("bravo", "form frame moved"),    # Dealer Inspire-like: iframe form, honeypot, masked phone, consent box
    ("charlie", "redirected"),        # Dealer.com-like: hover menu, shadow DOM listing, two-step modal form
    ("echo", "alert"),                # no inventory link (path fallback), <div> form, error + retry, alert()
    ("golf", "page shows"),           # Team Velocity-like: model tiles first, <div> "Send us a message", honeypot
])
def test_confirmed_submission(browser, tmp_path, site, how):
    result, submissions = _run(browser, site, tmp_path)
    assert result.status == "confirmed", result.log
    assert result.confirmed
    assert result.evidence.startswith(how), result.evidence
    assert result.inventory_url and result.vehicle_url
    _assert_one_lead(submissions)


def test_captcha_is_reported_not_solved(browser, tmp_path):
    result, submissions = _run(browser, "delta", tmp_path)
    assert result.status == "blocked"
    assert "CAPTCHA" in result.error
    assert submissions == []


def test_bot_check_page_is_reported_as_blocked(browser, tmp_path):
    # Dealer eProcess-like: "?tp=new" inventory link, then a Cloudflare-style page that never clears.
    result, submissions = _run(browser, "hotel", tmp_path)
    assert "/search/new-honda/" in result.inventory_url
    assert result.status == "blocked" and result.stage == "vehicle", (result.status, result.error)
    assert "bot-check" in result.error
    assert submissions == []


def test_no_false_confirmation(browser, tmp_path):
    # The page says "Thank you for visiting" before submit and never confirms.
    result, submissions = _run(browser, "foxtrot", tmp_path)
    assert result.status == "submitted_unconfirmed", (result.status, result.evidence)
    assert not result.confirmed
    assert len(submissions) == 1


def test_dry_run_sends_nothing(browser, tmp_path):
    result, submissions = _run(browser, "charlie", tmp_path, dry_run=True)
    assert result.status == "dry_run"
    assert result.fields_filled
    assert submissions == []
