"""Compare a street-sweeping ticket to this app's schedule. Never a refund decision."""
from rules import WEEKDAYS, active, holiday_name, rule_topic, sweeping_holiday_name, weeks_phrase
import citylinks


def _hm(minutes):
    h24, mi = divmod(int(minutes) % 1440, 60)
    ap = "AM" if h24 < 12 else "PM"
    h = h24 % 12 or 12
    return f"{h}:{mi:02d} {ap}"


def _days(rule):
    return ", ".join(WEEKDAYS[d] for d in rule.days)


def _window(rule, when):
    return {
        "label": rule.label,
        "days": _days(rule),
        "start": _hm(rule.start),
        "end": _hm(rule.end),
        "weeks": weeks_phrase(getattr(rule, "weeks", None)),
        "in_effect": bool(active(rule, when)),
        "on_the_clock": bool(active(rule, when, ignore_holidays=True)),
    }


def _span(window):
    text = window["days"] + " " + window["start"] + "–" + window["end"]
    if window.get("weeks"):
        text += ", " + window["weeks"]
    return text


def clean_citation(raw):
    keep = "".join(ch for ch in str(raw or "") if ch.isalnum() or ch in "- ")
    return " ".join(keep.split())[:40]


def qualify(rules, when, address="", citation="", lat=None, lng=None, data_note=""):
    """Say whether the ticket may be one LADOT is auditing. Do not decide a refund."""
    citation = clean_citation(citation)
    sweeps = sorted((r for r in rules or [] if rule_topic(r) == "sweep"),
                    key=lambda r: (min(r.days) if r.days else 9, r.start))
    holiday = holiday_name(when.date())
    sweep_holiday = sweeping_holiday_name(when.date())
    suspended = bool(holiday or sweep_holiday)
    windows = [_window(r, when) for r in sweeps]
    on_clock = [w for w in windows if w["on_the_clock"]]
    in_effect = [w for w in windows if w["in_effect"]]
    try:
        stamp = when.strftime("%a %b %-d, %Y %-I:%M %p")
    except ValueError:
        stamp = when.strftime("%a %b %d, %Y %I:%M %p")
    links = citylinks.sweeping_refund_links()
    schedule = "; ".join(_span(w) for w in windows) or "No sweeping window in the city data for this curb."
    if data_note:
        verdict, headline = "unknown", "Sweeping schedule: Unknown"
        detail = (data_note + " This app cannot compare the ticket to a schedule until that data is loaded. "
                  "Contest here. This is not a decision that LADOT will refund the ticket.")
    elif suspended and (on_clock or sweeps):
        name = holiday or sweep_holiday
        verdict, headline = "may_qualify", "This may qualify, contest here."
        detail = (f"{name}: street sweeping is not enforced that day in this app’s holiday rules. "
                  "A sweeping ticket then may qualify, contest here. "
                  "This is not a decision that LADOT will refund it.")
    elif not sweeps:
        verdict, headline = "may_qualify", "This may qualify, contest here."
        detail = ("This app has no street-sweeping window for this curb. If the ticket is for street sweeping, "
                  "it may qualify, contest here. The posted sign can still restrict parking. "
                  "This is not a decision that LADOT will refund it.")
    elif not on_clock:
        verdict, headline = "may_qualify", "This may qualify, contest here."
        detail = ("The sweeping hours this app has for this curb do not cover " + stamp + ". "
                  "A sweeping ticket then may qualify, contest here. "
                  "This is not a decision that LADOT will refund it. The schedule on file: " + schedule + ".")
    else:
        shown = in_effect or on_clock
        phrase = _span(shown[0])
        verdict = "no_mismatch_shown"
        headline = "No mismatch in this app’s sweeping schedule. Contest here if the sweeper did not come."
        detail = ("The schedule this app has shows street sweeping then (" + phrase + "). "
                  "That is not proof the sweeper came, and it is not a decision on a refund. "
                  "LADOT has said it is auditing sweeping tickets and will reimburse paid ones it finds were issued in error. "
                  "Contest here.")
    holiday_label = holiday or sweep_holiday or ""
    evidence = _evidence(when, address, citation, lat, lng, headline, detail, schedule, holiday_label, links, verdict)
    return {
        "verdict": verdict, "headline": headline, "detail": detail, "schedule": schedule,
        "holiday": holiday_label, "windows": windows, "links": links, "evidence": evidence,
        "citation": citation or None, "address": address or "", "lat": lat, "lng": lng,
        "at": when.isoformat(),
        "disclaimer": "This is not a decision that LADOT will refund the ticket. Posted signs override this app.",
    }


def _evidence(when, address, citation, lat, lng, headline, detail, schedule, holiday, links, verdict):
    lines = [
        "Los Angeles street-sweeping ticket check",
        "This file is what the app showed. It is not a refund approval and not a copy of the citation.",
        "",
        "Ticket time: " + when.isoformat(),
        "Place: " + (address or ""),
        "Location: " + (f"{lat}, {lng}" if lat is not None and lng is not None else ""),
        "Citation number: " + (citation or "(not entered)"),
        "Holiday: " + (holiday or "none in this app’s list"),
        "Sweeping schedule in this app: " + schedule,
        "",
        headline,
        detail,
        "",
        "Result code: " + verdict,
        "",
        "Contest and city pages:",
    ]
    for item in links:
        lines.append("- " + item["name"] + ": " + item["url"])
    lines += [
        "",
        "LADOT told the City Council it is auditing street-sweeping citations and will reimburse paid citations it determines were issued in error (Council file 24-1219-S1). This app does not make that determination.",
        "Posted signs override this app. Data may be out of date.",
    ]
    return "\n".join(lines) + "\n"
