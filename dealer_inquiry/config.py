"""Settings for one run: the test contact details and the run options."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass
class LeadInfo:
    """Test contact details typed into the inquiry form.

    The defaults are deliberately fake: example.com is a reserved domain and
    555-01xx is the reserved fictional phone range. The comment tells the
    dealership that the lead is a test.
    """

    first_name: str = "Test"
    last_name: str = "Lead"
    email: str = "test.lead@example.com"
    phone: str = "2015550123"
    zip_code: str = "10001"
    comment: str = (
        "TEST LEAD - automated test inquiry submitted by a QA tool. "
        "Please disregard; no follow-up is needed."
    )

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip()

    @property
    def phone_digits(self) -> str:
        return "".join(ch for ch in self.phone if ch.isdigit())


@dataclass
class RunOptions:
    headless: bool = False          # visible window: some dealer sites refuse hidden (headless) browsers
    dry_run: bool = False
    timeout_s: int = 180            # hard budget for one dealership
    out_dir: str = "results"
    channel: Optional[str] = None   # e.g. "chrome" to use an installed Google Chrome
    verbose: bool = False
    max_vehicles: int = 3           # vehicles to try if a detail page has no usable form
    screenshots: bool = True
