"""LAFD Red Flag parking restrictions.

The city map is the posted streets (where the red and white signs stand).
The status comes from https://lafd.org/redflag. A National Weather Service
Red Flag Warning is only a fallback when that page cannot be read, and it is
not treated as an LAFD parking ban. If neither source can be read, the result
is unknown. Unknown is not an all-clear.
"""
import json, re, urllib.error, urllib.request
from datetime import datetime, timedelta

LAFD_URL = "https://lafd.org/redflag"
NWS_URL = "https://api.weather.gov/alerts/active?area=CA&event=Red%20Flag%20Warning"
ZONE_URL = "https://maps.lacity.org/arcgis/rest/services/Mapping/NavigateLA/MapServer/119"
ZONE_NAME = "NavigateLA Red Flag Restricted Areas"
ZONE_NOTE = ("LAFD says more than 1,700 red and white signs are posted on these streets. "
             "The city layer is the street segments, not one point per sign.")
NOT_CLEAR = "This is not an all-clear."
MATCH_METERS = 40

_test_status = None
_cache = {"at": None, "status": None}
CACHE_SECONDS = 600


def set_status_for_tests(status):
    """Tests pass a status dict, or None to use the live page again."""
    global _test_status
    _test_status = status


def _unknown(summary, source=""):
    return {
        "status": "unknown", "source": source, "source_url": LAFD_URL,
        "checked": "", "starts_at": None, "starts_text": "", "summary": summary,
    }


def _clocks(text):
    found = []
    for match in re.finditer(r"\b(\d{1,2})(?::(\d{2}))?\s*([ap])\.?\s*m\.?", text or "", re.I):
        hour = int(match.group(1))
        minute = int(match.group(2) or 0)
        if hour > 12 or minute > 59:
            continue
        ap = match.group(3).lower()
        hour24 = hour % 12 + (12 if ap == "p" else 0)
        found.append((hour24, minute, f"{hour}:{minute:02d} {'AM' if ap == 'a' else 'PM'}"))
    return found


def _combine_clock(now, hour, minute):
    start = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if start <= now - timedelta(minutes=1):
        start = start + timedelta(days=1)
    return start


def parse_lafd_html(html, now):
    """Read the status line LAFD prints on lafd.org/redflag."""
    raw = html or ""
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", "replace")
    checked = ""
    stamp = re.search(r'<time[^>]*datetime="([^"]+)"', raw, re.I)
    if stamp:
        checked = stamp.group(1)
    text = re.sub(r"<[^>]+>", " ", raw)
    text = re.sub(r"\s+", " ", text)
    match = re.search(r"RED FLAG PARKING RESTRICTIONS [^.]{0,180}", text, re.I)
    if not match:
        return _unknown("LAFD’s Red Flag page did not include a status line. " + NOT_CLEAR, "lafd")
    clause = match.group(0).upper()
    window = text[match.start():match.start() + 220]
    clocks = _clocks(window)
    base = {"source": "lafd", "source_url": LAFD_URL, "checked": checked or now.isoformat(),
            "starts_at": None, "starts_text": ""}
    if "NOT IN EFFECT" in clause:
        base.update(status="clear", summary="LAFD says Red Flag parking restrictions are not in effect.")
        return base
    scheduled = "WILL" in clause or "BEGIN" in clause or "START" in clause
    if scheduled:
        if clocks:
            start = _combine_clock(now, clocks[0][0], clocks[0][1])
            base.update(status="scheduled", starts_at=start.isoformat(), starts_text=clocks[0][2],
                        summary="LAFD says Red Flag parking restrictions start at " + clocks[0][2] + ".")
        else:
            base.update(status="scheduled", summary="LAFD says Red Flag parking restrictions are about to start. The page did not give a clock time.")
        return base
    if "IN EFFECT" in clause:
        base.update(status="in_effect", summary="LAFD says Red Flag parking restrictions are in effect.")
        return base
    return _unknown("LAFD’s Red Flag page was read, but the status line was not one this app knows. " + NOT_CLEAR, "lafd")


def parse_nws(payload):
    """A Red Flag Warning for Los Angeles County. None when the feed has no such warning."""
    features = (payload or {}).get("features") or []
    for feature in features:
        props = feature.get("properties") or {}
        event = props.get("event") or ""
        area = props.get("areaDesc") or ""
        if "Red Flag" not in event:
            continue
        if "Los Angeles" not in area:
            continue
        return {
            "status": "nws", "source": "nws", "source_url": "https://api.weather.gov/alerts/active",
            "checked": props.get("sent") or "", "starts_at": props.get("onset") or None, "starts_text": "",
            "summary": ("The National Weather Service has a Red Flag Warning that includes Los Angeles County. "
                        "LAFD’s parking page could not be read. A weather warning is not the same as an LAFD parking ban. "
                        + NOT_CLEAR),
        }
    return None


def combine(lafd, lafd_error, nws, nws_error):
    """Prefer a readable LAFD status. Never turn a failed check into an all-clear."""
    if lafd and lafd.get("status") != "unknown":
        return lafd
    if lafd and lafd.get("status") == "unknown":
        if nws:
            merged = dict(lafd)
            merged["summary"] = lafd["summary"] + " " + nws["summary"]
            return merged
        return lafd
    if nws:
        return nws
    if nws_error is None and not lafd_error:
        return _unknown("Red Flag status could not be checked. " + NOT_CLEAR)
    if lafd_error and nws_error is None:
        return _unknown("LAFD’s Red Flag page could not be read. The weather service has no Red Flag Warning for Los Angeles County right now. " + NOT_CLEAR, "nws")
    return _unknown("LAFD’s Red Flag page could not be read, and the weather-service backup could not be read either. " + NOT_CLEAR)


def _read(opener, url, accept):
    req = urllib.request.Request(url, headers={
        "User-Agent": "la-parking-app/1.0 (red-flag-status)",
        "Accept": accept,
    })
    try:
        raw = opener(req, timeout=12)
        if hasattr(raw, "__enter__"):
            with raw as handle:
                body = handle.read()
        else:
            body = raw.read()
        if isinstance(body, bytes):
            body = body.decode("utf-8", "replace")
        return body, None
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        return None, str(exc)[:160]


def fetch_status(now, opener=None):
    opener = opener or urllib.request.urlopen
    html, lafd_error = _read(opener, LAFD_URL, "text/html")
    lafd = parse_lafd_html(html, now) if html else None
    if lafd and lafd.get("status") != "unknown":
        return lafd
    body, nws_error = _read(opener, NWS_URL, "application/geo+json")
    nws = None
    if body:
        try:
            nws = parse_nws(json.loads(body))
        except json.JSONDecodeError:
            nws_error = "The weather service did not return status JSON."
    return combine(lafd, lafd_error, nws, nws_error)


def get_status(now, opener=None, force=False):
    if _test_status is not None:
        return _test_status
    cached = _cache.get("status")
    cached_at = _cache.get("at")
    if not force and cached and cached_at and (now - cached_at).total_seconds() < CACHE_SECONDS:
        return cached
    status = fetch_status(now, opener)
    _cache["at"] = now
    _cache["status"] = status
    return status


def explain(zone, status):
    """What to show for one pin. `zone` comes from the street map. `status` comes from LAFD."""
    if not zone or not zone.get("in_zone"):
        return {
            "in_zone": False, "map": (zone or {}).get("map") or "missing", "street": "",
            "distance_m": None, "status": "not_posted", "warning": "", "push": "",
            "ban": False, "starts_at": None, "starts_text": "", "source": "", "source_url": LAFD_URL,
            "level": "none",
        }
    status = status or {}
    code = status.get("status") or "unknown"
    street = zone.get("street") or "this posted street"
    out = {
        "in_zone": True, "map": "loaded", "street": street, "distance_m": zone.get("distance_m"),
        "status": code, "source": status.get("source") or "", "source_url": status.get("source_url") or LAFD_URL,
        "checked": status.get("checked") or "", "starts_at": status.get("starts_at"),
        "starts_text": status.get("starts_text") or "", "ban": False, "level": "unknown",
    }
    if code == "in_effect":
        out.update(ban=True, level="ban",
                   warning=(f"Red Flag Day. Parking is banned on {street}. Cars on a posted Red Flag street "
                            "are ticketed and towed while LAFD’s restrictions are in effect."),
                   push="Red Flag parking restrictions are in effect. Move your car off this street or it could get towed.")
    elif code == "scheduled":
        when = out["starts_text"] or "the time LAFD posted"
        out.update(level="soon",
                   warning=(f"Red Flag Day starts at {when}. {street} is a posted Red Flag street. "
                            "Move the car before then or it could get towed."),
                   push=f"Red Flag Day starts at {when}. Move your car off this street or it could get towed.")
    elif code == "clear":
        out.update(level="posted",
                   warning=(f"{street} is a posted Red Flag street. LAFD says parking restrictions are not in effect. "
                            "When a Red Flag Day is declared, cars here are towed."),
                   push="")
    else:
        summary = status.get("summary") or ("Red Flag status could not be checked. " + NOT_CLEAR)
        out.update(level="unknown",
                   warning=(summary + f" {street} is a posted Red Flag street. " + NOT_CLEAR +
                            " If the red and white sign is on this curb, do not assume you can stay."),
                   push="")
    return out


def notify(parks, status, send, claim):
    """Push once per parked car per declaration. `claim(park_id, key)` is True the first time."""
    if not status or status.get("status") not in ("in_effect", "scheduled"):
        return 0
    key = status.get("status", "") + "|" + (status.get("starts_at") or status.get("checked") or "")[:19]
    sent = 0
    for park in parks or []:
        explained = explain({"in_zone": True, "street": park.get("street") or "this posted street"}, status)
        if not explained.get("push"):
            continue
        if not park.get("endpoint"):
            claim(park["id"], key)
            continue
        if not claim(park["id"], key):
            continue
        payload = {
            "title": "Red Flag Day", "body": explained["push"], "tag": "redflag-" + park["id"][:8],
            "url": "/?park=" + park["id"], "urgent": True, "level": "final", "requireInteraction": True,
            "renotify": True,
        }
        ok = send({"endpoint": park["endpoint"], "p256dh": park.get("p256dh"), "auth": park.get("auth")}, payload)
        if ok:
            sent += 1
        # claim already recorded. A failed send is not retried for this declaration,
        # because the open app still shows the warning and a retry storm would nag.
    return sent
