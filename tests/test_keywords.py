"""Unit tests for the heuristics (no browser needed).

The URLs and labels below are patterns seen on real dealer platforms
(DealerOn, Dealer.com, Dealer Inspire, custom sites).
"""
from dealer_inquiry.keywords import (classify_field, confirmation_snippets, find_vin, rank_ctas, rank_inventory_links,
                                     rank_vdp_links, same_site, score_form, score_inventory_link, score_submit_button,
                                     score_vdp_link)

HOME = "https://www.example-motors.com/"


def test_same_site_handles_www_and_subdomains():
    assert same_site("https://example-motors.com/new-inventory/", HOME)
    assert same_site("https://shop.example-motors.com/x", HOME)
    assert not same_site("https://www.other-dealer.com/", HOME)
    assert not same_site("mailto:sales@example-motors.com", HOME)


def test_find_vin():
    assert find_vin("/new-Fishers-2024-GMC-HUMMER+EV+SUV-3X-1GKB0RDC9RU106636") == "1GKB0RDC9RU106636"
    assert find_vin("/inventory/new-2025-honda-civic-2hgfe2f20sh512345/") == "2HGFE2F20SH512345"
    assert find_vin("/new/Toyota/2025-Toyota-Camry-2ae8c4b9ac181c2e4c0ad0c1d8bd0ff7.htm") is None  # 32-char hash


def test_inventory_link_scoring():
    good = [("https://www.example-motors.com/searchnew.aspx", "2957 New Cars"),
            ("https://www.example-motors.com/new-inventory/index.htm", "Shop New"),
            ("https://www.example-motors.com/new-vehicles/", "New Vehicles"),
            ("https://www.example-motors.com/cars/new-inventory", "New Inventory"),
            ("https://www.example-motors.com/inventory?type=new", "Browse"),
            ("https://www.example-motors.com/search/new-honda/?tp=new", "New \u25bc"),   # Dealer eProcess
            ("https://www.example-motors.com/inventory/new", "View All New Vehicles")]   # Team Velocity
    bad = [("https://www.example-motors.com/searchused.aspx", "Pre-Owned Vehicles"),
           ("https://www.example-motors.com/new-vehicle-specials/", "New Specials"),
           ("https://www.example-motors.com/contactus.html", "new vehicle inventory"),
           ("https://www.example-motors.com/searchnew.aspx", "No Payments for 90 Days"),
           ("https://www.other-dealer.com/new-inventory/", "New Inventory"),
           ("https://www.example-motors.com/new/Toyota/2025-Toyota-Camry-ab12.htm", "2025 Toyota Camry")]
    for href, text in good:
        assert score_inventory_link(href, text, HOME) >= 7, (href, text)
    for href, text in bad:
        assert score_inventory_link(href, text, HOME) < 7, (href, text)


def test_rank_inventory_links_merges_duplicates():
    links = [{"href": HOME + "searchnew.aspx", "text": "New", "visible": True, "i": 3},
             {"href": HOME + "searchnew.aspx", "text": "New Vehicles", "visible": False, "i": 40},
             {"href": HOME + "new-vehicle-specials/", "text": "New Specials", "visible": True, "i": 5}]
    ranked = rank_inventory_links(links, HOME)
    assert [r["href"] for r in ranked] == [HOME + "searchnew.aspx"]
    assert ranked[0]["count"] == 2


def test_vdp_link_scoring():
    inv = HOME + "searchnew.aspx"
    good = [HOME + "new-Plainfield-2025-Ford-Mustang-EcoBoost+Premium-1FA6P8TH7S5114367",
            HOME + "new/Toyota/2025-Toyota-Camry-Mechanicsburg-2ae8c4b9ac181c2e4c0ad0c1d8bd0ff7.htm",
            HOME + "inventory/new-2025-honda-civic-sedan-lx-2hgfe2f20sh512345/",
            HOME + "inventory/New-2025-Nissan-Versa-1_6_SV-3N1CN8EV4SL888889-2901",
            HOME + "vehicle-details/2026-kia-sportage-lx-5xyk33dg1tg123456",
            HOME + "viewdetails/new/3tykd5hn6tt060350/2026-toyota-tacoma-double-cab?type=lease",
            HOME + "auto/new-2026-lexus-ux-300h/126735579/"]
    bad = [HOME + "inventory/window-sticker/3N1CN8EV4SL888889",
           HOME + "used/Toyota/2019-Toyota-Camry-abc.htm",
           HOME + "inventory/used-2019-honda-accord-1hgcv1f30ka012345/",
           HOME + "searchnew.aspx?year=2025&make=ford",
           HOME + "finance/apply?vin=1FA6P8TH7S5114367"]
    for href in good:
        assert score_vdp_link(href, "2025 Vehicle", inv) >= 7, href
    for href in bad:
        assert score_vdp_link(href, "2025 Vehicle", inv) < 7, href


def test_rank_vdp_prefers_first_listing():
    inv = HOME + "new-inventory/index.htm"
    links = [{"href": HOME + "new/Ford/2025-Ford-F-150-a.htm", "text": "2025 Ford F-150", "visible": True, "i": 1},
             {"href": HOME + "new/Ford/2025-Ford-Edge-b.htm", "text": "2025 Ford Edge", "visible": True, "i": 2}]
    assert rank_vdp_links(links, inv)[0]["href"].endswith("F-150-a.htm")


def test_cta_ranking():
    items = [{"text": "Value Your Trade", "tag": "button", "y": 100},
             {"text": "Contact Us", "tag": "a", "href": "/contact-us/", "y": 10},
             {"text": "Get ePrice", "tag": "a", "href": "#", "y": 300},
             {"text": "Confirm Availability", "tag": "button", "y": 200},
             {"text": "Apply for Financing", "tag": "a", "href": "/finance/", "y": 120},
             {"text": "Chat Now", "tag": "button", "y": 900},
             {"text": "Text a link", "tag": "div", "y": 150},
             {"text": "Confirm Availability", "tag": "button", "y": 2000}]
    ranked = rank_ctas(items)
    assert [r["text"] for r in ranked] == ["Confirm Availability", "Get ePrice", "Contact Us"]
    assert ranked[0]["y"] == 200   # the main vehicle's button, not the "similar vehicles" one


def test_field_classification():
    cases = {
        "first_name": [{"label": "*First Name:"}, {"label": "First", "name": "input_1.3"}, {"name": "contact.firstName"},
                       {"autocomplete": "given-name"}],
        "last_name": [{"label": "Last", "name": "input_1.6"}, {"placeholder": "Last Name"}, {"name": "txtLastName"}],
        "full_name": [{"placeholder": "Name"}, {"label": "Your Name"}],
        "email": [{"type": "email"}, {"label": "*Email:"}, {"name": "ctl00$Lead$txtEmail"}],
        "phone": [{"type": "tel"}, {"label": "Phone Number"}, {"placeholder": "Mobile"}],
        "zip": [{"label": "Zip Code"}, {"name": "postalCode"}],
        "comments": [{"tag": "textarea", "type": "textarea", "label": "Questions / Comments"}],
        "contact_method": [{"tag": "select", "type": "select", "label": "Preferred Contact Method"}],
        "consent": [{"type": "checkbox", "label": "I agree to the Terms and Privacy Policy"}],
        "marketing": [{"type": "checkbox", "label": "Sign me up for special offers"}],
        "honeypot": [{"name": "website"}, {"placeholder": "Email", "honeypot": True}],
        "sensitive": [{"label": "Social Security Number"}, {"label": "Date of Birth"}],
        "other": [{"label": "Company Name"}, {"label": "Trade-in Mileage"}, {"placeholder": "How did you hear about us?"}],
    }
    for kind, fields in cases.items():
        for f in fields:
            f.setdefault("type", "text")
            f.setdefault("tag", "input")
            assert classify_field(f) == kind, (kind, f)


def _field(kind_label, **kw):
    return {"label": kind_label, "type": kw.get("type", "text"), "tag": kw.get("tag", "input"), "visible": True}


def test_form_scoring_prefers_lead_form():
    lead = {"fields": [_field("First Name"), _field("Last Name"), _field("Email", type="email"),
                       _field("Phone", type="tel"), _field("Comments", tag="textarea", type="textarea")],
            "buttons": [{"text": "Submit", "type": "submit", "tag": "button"}], "text": "Confirm Availability"}
    newsletter = {"fields": [_field("Email", type="email")], "buttons": [{"text": "Subscribe", "type": "submit"}],
                  "text": "Subscribe to our newsletter"}
    test_drive = {"fields": [_field("Date", type="date"), _field("Email", type="email")],
                  "buttons": [{"text": "Book", "tag": "button"}], "text": "Schedule a Test Drive", "in_dialog": True}
    login = {"fields": [_field("Email", type="email"), _field("Password", type="password")],
             "buttons": [{"text": "Sign in"}], "text": "Sign in", "has_password": True}
    assert score_form(lead) >= 10
    assert score_form(newsletter) < 10
    assert score_form(test_drive, is_new=True) < 10
    assert score_form(login) < 0


def test_submit_button_scoring():
    assert score_submit_button({"text": "Submit", "type": "submit"}) > 0
    assert score_submit_button({"text": "Send Request", "tag": "span"}) > 0
    assert score_submit_button({"text": "Close", "type": "button"}) < 0
    assert score_submit_button({"text": "×", "aria": "Close"}) < 0


def test_confirmation_snippets():
    assert confirmation_snippets("Thank You!\nYour request has been submitted.")
    assert confirmation_snippets("Thanks for contacting us! We will get in touch with you shortly.")
    assert confirmation_snippets("Success! We've received your request.")
    assert not confirmation_snippets("Please enter a valid email address")
    assert not confirmation_snippets("By submitting your information, you consent to be contacted.")


def test_div_message_button_is_a_cta():
    ranked = rank_ctas([{"text": "Print", "tag": "div"}, {"text": "Send us a message", "tag": "div"},
                        {"text": "Claim Trade-In Bonus Offer", "tag": "span"}])
    assert [r["text"] for r in ranked] == ["Send us a message"]
