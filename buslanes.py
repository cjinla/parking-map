"""Warn when a curb is on a mapped bus lane or next to a DASH stop.

LADOT's ABLE cameras on DASH buses mail warnings for vehicles in a bus lane or
a bus stop. This does not change the yes / no / permit answer. A loaded city
map with no hit is "clear". A missing map, or the short fallback list with no
hit, is "unknown" — absence from an incomplete list is not a free pass.
"""
import math

ABLE_URL = "https://www.ladottransit.com/news/able-automated-bus-lane-enforcement/"
WARNINGS_SINCE = "November 2, 2026"
FINES_START = "January 2, 2027"
FINE = "$293"
LANE_SOURCE_URL = "https://maps.lacity.org/arcgis/rest/services/Mapping/NavigateLA/MapServer/158"
LANE_SOURCE_NAME = "NavigateLA Bus Priority Lanes (Existing)"
STOP_SOURCE_URLS = (
    "https://maps.lacity.org/lahub/rest/services/LADOT/MapServer/13",
    "https://maps.lacity.org/arcgis/rest/services/Mapping/NavigateLA/MapServer/164",
)
STOP_SOURCE_NAME = "LADOT Downtown DASH Stops and NavigateLA Community DASH Stops"
FALLBACK_SOURCE = (
    "Approximate corridors named on NavigateLA Bus Priority Lanes (Existing): "
    "Alvarado St, Grand Av, Olive St, 5th St, 6th St, Figueroa St, Aliso St, Sepulveda Bl. "
    "These are straight lines between the published limits, not the city curb geometry. "
    "Used only when that layer does not load."
)
LANE_METERS = 40
FALLBACK_METERS = 90
STOP_METERS = 30

# [lng, lat] endpoints. Hours and limits are the values the city layer published.
# The lines are only a fallback when the layer itself does not download.
FALLBACK = (
    {"name": "Alvarado St", "limits": "Temple St to 7th St",
     "operation": "NB 3:00 PM - 7:00 PM Weekdays; SB 7:00 AM to 10:00 AM Weekdays",
     "coordinates": [[-118.27555, 34.07055], [-118.27835, 34.05955]]},
    {"name": "Sepulveda Bl", "limits": "Weddington St to Rayen St",
     "operation": "NB/SB At All Times",
     "coordinates": [[-118.4670, 34.1645], [-118.4675, 34.2285]]},
    {"name": "Grand Av", "limits": "Hope Pl to Pico Bl",
     "operation": "SB 7:00 AM - 7:00 PM Weekdays",
     "coordinates": [[-118.2498, 34.0553], [-118.2648, 34.0392]]},
    {"name": "Olive St", "limits": "Pico Bl to 2nd St",
     "operation": "NB 7:00 AM - 7:00 PM Weekdays",
     "coordinates": [[-118.2615, 34.0398], [-118.2470, 34.0545]]},
    {"name": "Aliso St", "limits": "Spring St to Alameda St",
     "operation": "EB At All Times",
     "coordinates": [[-118.2415, 34.0558], [-118.2375, 34.0562]]},
    {"name": "5th St", "limits": "Central Av to Hope St",
     "operation": "WB 7:00 AM - 7:00 PM Weekdays",
     "coordinates": [[-118.2385, 34.0445], [-118.2575, 34.0505]]},
    {"name": "6th St", "limits": "Flower St to Central Av",
     "operation": "EB 7:00 AM - 7:00 PM Weekdays",
     "coordinates": [[-118.2585, 34.0490], [-118.2388, 34.0435]]},
    {"name": "Figueroa St", "limits": "23rd St to Wilshire Bl",
     "operation": "NB At All Times",
     "coordinates": [[-118.2715, 34.0328], [-118.2610, 34.0505]]},
)

FINE_SENTENCE = (
    "LADOT ABLE cameras on DASH buses mail a warning when a car is in a bus lane or a bus stop. "
    "Warning notices started " + WARNINGS_SINCE + ". " + FINE + " citations start " + FINES_START + "."
)


def fallback_lanes():
    """Corridor lines used only when the city layer did not load."""
    out = []
    for item in FALLBACK:
        out.append({
            "name": item["name"], "limits": item["limits"], "operation": item["operation"],
            "geom": {"type": "LineString", "coordinates": item["coordinates"]},
            "source": FALLBACK_SOURCE, "buffer_m": FALLBACK_METERS,
        })
    return out


def _meters(lat, lng, lat2, lng2):
    r = math.pi / 180
    h = math.sin((lat2 - lat) * r / 2) ** 2 + math.cos(lat * r) * math.cos(lat2 * r) * math.sin((lng2 - lng) * r / 2) ** 2
    return 12742000 * math.asin(min(1, math.sqrt(h)))


def geom_distance_m(lat, lng, geom):
    """Meters from a point to a line. None when the geometry is not a line."""
    if not geom:
        return None
    gtype = geom.get("type")
    coords = geom.get("coordinates") or []
    if gtype == "LineString":
        lines = [coords]
    elif gtype == "MultiLineString":
        lines = coords
    else:
        return None
    k = math.cos(lat * math.pi / 180) * 111320
    px, py = lng * k, lat * 110574
    best = None
    for line in lines:
        for (x1, y1), (x2, y2) in zip(line, line[1:]):
            ax, ay, bx, by = x1 * k, y1 * 110574, x2 * k, y2 * 110574
            dx, dy = bx - ax, by - ay
            denom = dx * dx + dy * dy
            t = 0 if denom == 0 else max(0, min(1, ((px - ax) * dx + (py - ay) * dy) / denom))
            dist = math.hypot(px - ax - t * dx, py - ay - t * dy)
            best = dist if best is None else min(best, dist)
    return best


def unknown_result(detail):
    return {
        "status": "unknown", "alert": False, "headline": "Bus lane: Unknown",
        "detail": detail, "warning": "", "name": "", "limits": "", "operation": "",
        "distance_m": None, "stop_name": "", "stop_route": "", "stop_distance_m": None,
        "source": "", "source_url": LANE_SOURCE_URL, "able_url": ABLE_URL,
        "warnings_since": WARNINGS_SINCE, "fines_start": FINES_START, "fine": FINE,
    }


def _lane_sentence(lane, meters):
    where = lane.get("name") or "a mapped bus lane"
    if lane.get("limits"):
        where += " (" + lane["limits"] + ")"
    hours = lane.get("operation") or "hours are on the sign, not in this row"
    approx = " This line is approximate, not the painted lane." if "Approximate" in (lane.get("source") or "") else ""
    return (f"This spot is about {int(round(meters))} m from the mapped bus lane {where}. "
            f"Hours on the city map: {hours}.{approx} Do not stop in the bus lane.")


def _stop_sentence(stop, meters):
    name = stop.get("name") or "a DASH stop"
    route = (" on " + stop["route"]) if stop.get("route") else ""
    return f"A DASH bus stop is about {int(round(meters))} m away ({name}{route}). Do not park in the bus stop."


def assess(lat, lng, lanes, stops, lane_coverage, stop_coverage, lane_note="", stop_note=""):
    """lanes and stops are already limited to a nearby box."""
    lane_hit = None
    for lane in lanes or []:
        dist = geom_distance_m(lat, lng, lane.get("geom"))
        if dist is None:
            continue
        limit = lane.get("buffer_m") or LANE_METERS
        if dist <= limit and (lane_hit is None or dist < lane_hit[0]):
            lane_hit = (dist, lane)
    stop_hit = None
    for stop in stops or []:
        try:
            dist = _meters(lat, lng, float(stop["lat"]), float(stop["lng"]))
        except (KeyError, TypeError, ValueError):
            continue
        if dist <= STOP_METERS and (stop_hit is None or dist < stop_hit[0]):
            stop_hit = (dist, stop)
    base = {
        "source_url": LANE_SOURCE_URL, "able_url": ABLE_URL,
        "warnings_since": WARNINGS_SINCE, "fines_start": FINES_START, "fine": FINE,
        "lane_coverage": lane_coverage or "missing", "stop_coverage": stop_coverage or "missing",
    }
    if lane_hit or stop_hit:
        parts = []
        name = limits = operation = source = ""
        distance_m = stop_name = stop_route = None
        stop_distance_m = None
        if lane_hit:
            distance_m, lane = lane_hit[0], lane_hit[1]
            name, limits, operation = lane.get("name") or "", lane.get("limits") or "", lane.get("operation") or ""
            source = lane.get("source") or LANE_SOURCE_NAME
            parts.append(_lane_sentence(lane, distance_m))
        if stop_hit:
            stop_distance_m, stop = stop_hit[0], stop_hit[1]
            stop_name, stop_route = stop.get("name") or "", stop.get("route") or ""
            if not source:
                source = stop.get("source") or STOP_SOURCE_NAME
            parts.append(_stop_sentence(stop, stop_distance_m))
        status = "both" if lane_hit and stop_hit else "lane" if lane_hit else "stop"
        detail = " ".join(parts) + " " + FINE_SENTENCE + " Check the red curb and the sign. Posted signs override this app."
        headline = "Bus lane camera" if status != "stop" else "Bus stop camera"
        warning = headline + ". " + detail
        base.update(status=status, alert=True, headline=headline, detail=detail, warning=warning,
                    name=name, limits=limits, operation=operation, distance_m=None if distance_m is None else int(round(distance_m)),
                    stop_name=stop_name or "", stop_route=stop_route or "",
                    stop_distance_m=None if stop_distance_m is None else int(round(stop_distance_m)),
                    source=source)
        return base
    lanes_known = lane_coverage == "loaded"
    stops_known = stop_coverage == "loaded"
    if lanes_known and stops_known:
        detail = ("No mapped bus-priority lane within 40 m, and no mapped DASH stop within 30 m. "
                  "A Metro stop, a red curb, or a sign can still ban parking. This is not a promise the curb is legal.")
        base.update(status="clear", alert=False, headline="No mapped bus lane or DASH stop here",
                    detail=detail, warning="", name="", limits="", operation="", distance_m=None,
                    stop_name="", stop_route="", stop_distance_m=None, source=LANE_SOURCE_NAME)
        return base
    bits = []
    if lanes_known:
        bits.append("No mapped bus-priority lane within 40 m.")
    elif lane_coverage == "fallback":
        bits.append("The city bus-lane geometry did not load. The short list of known corridors does not include this spot, so a bus lane here is Unknown.")
    else:
        bits.append("The city bus-lane map is not loaded, so a bus lane here is Unknown.")
    if stops_known:
        bits.append("No mapped DASH stop within 30 m.")
    else:
        bits.append("The DASH stop list is not loaded, so a bus stop here is Unknown.")
    extra = " ".join(p for p in (lane_note, stop_note) if p)
    detail = " ".join(bits)
    if extra:
        detail += " " + extra
    detail += " " + FINE_SENTENCE
    found = unknown_result(detail)
    found.update(base)
    found["status"] = "unknown"
    found["alert"] = False
    return found
