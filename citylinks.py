"""Official Los Angeles payment, citation, and tow pages.

Meter inventory rows have a space id, not a ParkMobile zone. The zone is printed
on the meter sticker. Text-to-pay (77447) is the number LADOT publishes.

Garage prices are opened on SpotHero, ParkWhiz, and PayByPhone. This app does
not scrape those sites and does not take a card. A partner quote API stays off
unless both GARAGE_QUOTE_API_KEY and GARAGE_QUOTE_API_URL are set.
"""
import json, os, urllib.error, urllib.request
from urllib.parse import quote, urlencode

METER_PAY = "https://ladotparking.org/parking-meters/la-express-park-and-parking-in-la/"
PARKMOBILE_LA = "https://parkmobile.io/parking/locations/ca/los-angeles-parking"
TEXT_PAY_NUMBER = "77447"
PAY_CITATION = "https://ladotparking.org/adjudication-division/pay-a-citation/"
PAYTIX = "https://paytix.etimsportal.com/"
CONTEST = "https://ladotparking.org/contact-us/"
TOW_LOOKUP = "https://ladotparking.org/adjudication-division/booted-towed-vehicles/"
ENFORCEMENT = "https://ladotparking.org/parking-enforcement/"
ABLE = "https://www.ladottransit.com/news/able-automated-bus-lane-enforcement/"
COUNCIL_SWEEP = "https://lms.lacity.gov/files/24-1219-S1"
PAYBYPHONE = "https://www.paybyphone.com/"
QUOTE_OFF = ("Upfront prices are on SpotHero, ParkWhiz, and PayByPhone. A partner quote API is off "
             "until GARAGE_QUOTE_API_KEY and GARAGE_QUOTE_API_URL are both set.")


def text_pay_url(zone):
    zone = "".join(ch for ch in str(zone or "") if ch.isdigit())
    if not zone:
        return None
    return "sms:" + TEXT_PAY_NUMBER + "&body=" + zone


PARKMOBILE_SEARCH = "https://app.parkmobile.io/search/"
SPOTHERO = "https://spothero.com/"
PAYMENT_NEEDS = (
    "This app does not charge a card. A real payment would need a merchant account, "
    "a ParkMobile or LADOT partner API, and a map from the city's space id to the pay-by-phone zone. "
    "None of those are connected. No API key is stored here. "
    "Garage reservation prices are on SpotHero, ParkWhiz, and PayByPhone. "
    "A partner quote API stays off unless GARAGE_QUOTE_API_KEY and GARAGE_QUOTE_API_URL are set."
)


def payment_options(space_id=None, zone=None, lat=None, lng=None):
    links = [
        {"name": "ParkMobile search", "url": PARKMOBILE_SEARCH, "kind": "meter"},
        {"name": "LADOT: Park Smarter and ParkMobile", "url": METER_PAY, "kind": "meter"},
        {"name": "ParkMobile in Los Angeles", "url": PARKMOBILE_LA, "kind": "meter"},
        {"name": "SpotHero lots and garages", "url": SPOTHERO, "kind": "lot"},
    ]
    sms = text_pay_url(zone)
    if sms:
        links.insert(0, {"name": "Text zone " + "".join(ch for ch in str(zone) if ch.isdigit()) + " to " + TEXT_PAY_NUMBER,
                         "url": sms, "kind": "meter"})
    return {
        "space_id": space_id,
        "zone": "".join(ch for ch in str(zone) if ch.isdigit()) if zone else None,
        "lat": lat, "lng": lng,
        "links": links,
        "note": "The city meter list has a space id, not the pay-by-phone zone. The text is prefilled when you type the zone from the sticker. SpotHero is for lots and garages, not the curb meter.",
        "integration": PAYMENT_NEEDS,
    }


def help_links():
    return [
        {"name": "Pay a parking citation", "url": PAY_CITATION},
        {"name": "PayTix (LADOT app payment portal)", "url": PAYTIX},
        {"name": "Contest a citation (initial review)", "url": CONTEST},
        {"name": "Booted and towed vehicles", "url": TOW_LOOKUP},
        {"name": "Parking enforcement", "url": ENFORCEMENT},
        {"name": "Council file 24-1219-S1 (street-sweeping audit)", "url": COUNCIL_SWEEP},
        {"name": "LADOT ABLE bus lane cameras", "url": ABLE},
    ]


def sweeping_refund_links():
    """Official pages for a sweeping ticket. The council file is the audit instruction."""
    return [
        {"name": "Contest a citation (initial review)", "url": CONTEST},
        {"name": "Pay a parking citation", "url": PAY_CITATION},
        {"name": "Council file 24-1219-S1 (street-sweeping audit)", "url": COUNCIL_SWEEP},
        {"name": "Parking enforcement", "url": ENFORCEMENT},
    ]


def sweeping_refund_copy():
    return {
        "title": "Street-sweeping tickets LADOT is auditing",
        "summary": (
            "LADOT has said it is auditing street-sweeping citations and will reimburse paid citations "
            "it decides were issued in error. Council file 24-1219-S1 asks LADOT for that review. "
            "This app can compare the ticket’s date, time, and place to the sweeping schedule and holiday "
            "rules it already uses. It does not decide a refund. If the times do not match, the ticket "
            "may qualify, contest here."
        ),
        "links": sweeping_refund_links(),
    }


def _local_stamp(dt):
    return dt.strftime("%Y-%m-%dT%H:%M")


def _offset_stamp(dt):
    text = dt.isoformat(timespec="minutes")
    return text


def _destination_title(label):
    words = []
    for raw in (label or "").replace("&", " ").split():
        token = "".join(ch for ch in raw if ch.isalnum())
        if token:
            words.append(token[:1].upper() + token[1:].lower())
        if len(words) >= 5:
            break
    return "-".join(words) if words else "Los-Angeles-Parking"


def reservation_links(lat, lng, start, end, label=""):
    """Deep links that open a reservation search. No scraping, no payment, no API key."""
    lat_s, lng_s = f"{float(lat):.6f}", f"{float(lng):.6f}"
    start_local, end_local = _local_stamp(start), _local_stamp(end)
    start_off, end_off = _offset_stamp(start), _offset_stamp(end)
    title = _destination_title(label)
    spothero = "https://spothero.com/search?" + urlencode({
        "latitude": lat_s, "longitude": lng_s, "starts": start_local, "ends": end_local,
    })
    parkwhiz = "https://www.parkwhiz.com/destination/" + quote(title) + "/?" + urlencode({
        "lat": lat_s, "lng": lng_s, "start": start_off, "end": end_off,
    })
    place = label or "this pin"
    return [
        {"name": "SpotHero prices · " + place, "url": spothero, "kind": "reservation",
         "note": "Opens SpotHero’s search for this pin and time. The price on that page is theirs."},
        {"name": "ParkWhiz prices · " + place, "url": parkwhiz, "kind": "reservation",
         "note": "Opens ParkWhiz’s search for this pin and time. The price on that page is theirs."},
        {"name": "PayByPhone", "url": PAYBYPHONE, "kind": "reservation",
         "note": "PayByPhone does not publish a map link that takes a pin and a time without an API key. This opens PayByPhone so you can search there."},
    ]


def quotes_configured():
    return bool(os.environ.get("GARAGE_QUOTE_API_KEY", "").strip() and os.environ.get("GARAGE_QUOTE_API_URL", "").strip())


def _quote_request(lat, lng, start, end):
    key = os.environ.get("GARAGE_QUOTE_API_KEY", "").strip()
    base = os.environ.get("GARAGE_QUOTE_API_URL", "").strip()
    start_s, end_s = _offset_stamp(start), _offset_stamp(end)
    if "parkwhiz.com" in base:
        query = urlencode({
            "q": f"coordinates:{float(lat):.6f},{float(lng):.6f}",
            "start_time": start_s, "end_time": end_s, "distance": "0.6",
        })
    else:
        query = urlencode({"lat": f"{float(lat):.6f}", "lng": f"{float(lng):.6f}", "start": start_s, "end": end_s})
    sep = "&" if "?" in base else "?"
    return urllib.request.Request(base + sep + query, headers={
        "Authorization": "Bearer " + key,
        "Accept": "application/json",
        "User-Agent": "la-parking-app/1.0",
    })


def _price_text(price):
    if price is None:
        return None
    if isinstance(price, dict):
        price = price.get("USD") or price.get("formatted") or price.get("price")
    if isinstance(price, (int, float)):
        return "$" + f"{price:.2f}".rstrip("0").rstrip(".")
    text = str(price).strip()
    return text[:40] if text else None


def _quotes_from_json(data):
    rows = data if isinstance(data, list) else []
    if isinstance(data, dict):
        rows = data.get("quotes") or data.get("data") or data.get("_embedded", {}).get("pw:quotes") or []
        if not rows and data.get("name"):
            rows = [data]
    out = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        location = item.get("location") if isinstance(item.get("location"), dict) else {}
        name = item.get("name") or location.get("name") or "Garage"
        price = item.get("price") if item.get("price") is not None else item.get("total")
        if price is None:
            options = item.get("purchase_options") or []
            if options and isinstance(options[0], dict):
                price = options[0].get("price")
        url = item.get("url") or item.get("purchase_url")
        shown = _price_text(price)
        out.append({"name": str(name)[:80], "price": shown, "url": url if isinstance(url, str) else None})
        if len(out) >= 8:
            break
    return out


def fetch_quotes(lat, lng, start, end, opener=None):
    """Live quotes only when a partner key is configured. Off by default."""
    if not quotes_configured():
        return {"enabled": False, "quotes": [], "note": QUOTE_OFF}
    req = _quote_request(lat, lng, start, end)
    opener = opener or urllib.request.urlopen
    try:
        raw = opener(req, timeout=8)
        if hasattr(raw, "__enter__"):
            with raw as handle:
                body = handle.read()
        else:
            body = raw.read()
        if isinstance(body, str):
            body = body.encode()
        data = json.loads(body.decode() or "[]")
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError, ValueError):
        return {"enabled": True, "quotes": [],
                "note": "The quote service did not answer. Prices are still on the reservation links."}
    return {"enabled": True, "quotes": _quotes_from_json(data),
            "note": "Prices below are from the partner API you configured. This app still does not charge a card."}


def car_pay(zone, lat=None, lng=None, park_id=None):
    """Hands-free pay is a prefilled text or a ParkMobile link. This app does not charge a card."""
    digits = "".join(ch for ch in str(zone or "") if ch.isdigit()) or None
    sms = text_pay_url(digits)
    if digits:
        message = f"Text {digits} to {TEXT_PAY_NUMBER} to pay or extend. You may still need to tap Send. This app does not charge a card."
        action, open_url = "sms", sms
    else:
        message = "No zone is saved. Open ParkMobile, or type the zone from the meter sticker in Park LA and tap Pay / extend."
        action, open_url = "parkmobile", PARKMOBILE_SEARCH
    return {
        "zone": digits, "number": TEXT_PAY_NUMBER, "sms": sms, "sms_body": digits,
        "parkmobile_url": PARKMOBILE_SEARCH, "meter_page": METER_PAY,
        "park_id": park_id, "lat": lat, "lng": lng,
        "message": message, "action": action, "open_url": open_url,
        "sms_label": (f"Text {digits} to {TEXT_PAY_NUMBER}") if digits else None,
        "carplay": (
            "This website cannot run on the CarPlay screen. "
            "Siri can run the Pay meter shortcut, which opens a text to 77447 or opens ParkMobile. "
            "iOS usually still asks you to tap Send. The shortcut does not run itself when CarPlay disconnects."
        ),
    }
