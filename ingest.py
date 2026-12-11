"""Download Los Angeles open data and load it into a local SQLite file.
Run:  python ingest.py        (needs internet; re-run nightly)
Field names in the city's datasets change, so every parser below is tolerant
and anything it cannot read becomes a low-confidence rule instead of a crash."""
import json, re, sqlite3, urllib.error, urllib.request
import buslanes
DB = "parking.db"
METERS = "https://data.lacity.org/resource/s49e-q6j2.json?$limit=50000"
SWEEP = ("https://services1.arcgis.com/PTh9WC0Sf2WS7AAq/ArcGIS/rest/services/"
         "Biweekly_Routes_2021/FeatureServer/0/query?where=1%3D1&outFields=*&outSR=4326&f=geojson")
PPD = "https://data.lacity.org/resource/s3st-6nwi.json?$limit=2000"
POSTED = "https://data.lacity.org/resource/krk7-ayq2.json?$limit=5000"
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]

def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "la-parking-app/1.0", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=120) as f:
            return json.load(f)
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HTTP {e.code} for {url[:100]}: {e.read()[:200]!r}")

SWEEP_ALT = "https://data.lacity.org/resource/krk7-ayq2.geojson?$limit=5000"   # city open-data copy of posted routes
SWEEP_BASE = "https://services1.arcgis.com/PTh9WC0Sf2WS7AAq/ArcGIS/rest/services/ADAPT_AMRoutes/FeatureServer"   # major-street sweeping routes (has a Day field, no times)
# Downtown and posted areas, including Skid Row. These polygons carry the posted day and the clock time.
POSTED_SWEEP = ("https://services1.arcgis.com/PTh9WC0Sf2WS7AAq/ArcGIS/rest/services/"
                "Posted_Street_Sweeping_Routes_Update/FeatureServer/0")
# The layer no longer has a Day column. Asking for it makes the whole query fail
# and the build loads zero routes. Odd_Even is the week of the month, not a curb.
POSTED_SWEEP_FIELDS = ("Route,Posted_Time,Boundaries,Posted_Day,Day_Short,Day_Number,"
                       "Weeks,Weeks_Number,Odd_Even,Route_Type")

def esri_to_geo(f):
    """Esri JSON (rings, paths, or a point) to a GeoJSON-style feature."""
    g = f.get("geometry") or {}
    rings, paths = g.get("rings"), g.get("paths")
    if rings:
        geom = {"type": "MultiPolygon", "coordinates": [[r] for r in rings]}
    elif paths:
        geom = {"type": "LineString", "coordinates": paths[0]} if len(paths) == 1 else {"type": "MultiLineString", "coordinates": paths}
    elif "x" in g and "y" in g:
        geom = {"type": "Point", "coordinates": [g["x"], g["y"]]}
    else:
        geom = None
    return {"properties": f.get("attributes") or {}, "geometry": geom}

def arcgis_features(layer_url, fields="*"):
    """Page an Esri feature layer. Stops if a page repeats, and never raises."""
    feats, offset, seen = [], 0, set()
    try:
        while True:
            data = get(f"{layer_url}/query?where=1%3D1&outFields={fields}&outSR=4326&f=json"
                       f"&resultOffset={offset}&resultRecordCount=500")
            if "error" in data:
                raise RuntimeError(str(data["error"])[:200])
            page = [esri_to_geo(f) for f in data.get("features", [])]
            keys = {json.dumps(f.get("properties"), sort_keys=True, default=str) for f in page}
            if not page or keys <= seen:
                break
            seen |= keys
            feats += page
            if len(page) < 500 or offset >= 20000:
                break
            offset += 500
    except Exception as e:
        print(f"Warning: {layer_url.rsplit('/', 2)[-2]} failed: {e}")
    return feats

def sweep_features():
    """Try the first few layers and page through results. Never crashes the build."""
    for layer in (0, 1, 2):
        feats, offset, seen = [], 0, set()
        try:
            while True:
                data = get(f"{SWEEP_BASE}/{layer}/query?where=1%3D1&outFields=*&outSR=4326&f=json"
                           f"&resultOffset={offset}&resultRecordCount=1000")
                if "error" in data: raise RuntimeError(str(data["error"])[:200])
                page = [esri_to_geo(f) for f in data.get("features", [])]
                keys = {json.dumps(f.get("properties"), sort_keys=True) for f in page}
                if not page or keys <= seen: break          # server repeated itself: stop
                seen |= keys
                feats += page
                print(f"Sweeping layer {layer}: {len(feats)} routes so far", flush=True)
                if len(page) < 1000 or offset >= 40000: break
                offset += 1000
            if feats: return feats
        except Exception as e:
            print(f"Warning: sweeping layer {layer} failed: {e}")
    try:                       # fallback: the city\'s open-data copy of the posted routes
        feats = get(SWEEP_ALT).get("features", [])
        if feats:
            print(f"Sweeping: loaded {len(feats)} routes from the open-data portal copy", flush=True)
            return feats
    except Exception as e:
        print(f"Warning: sweeping fallback failed: {e}")
    print("Warning: no sweeping data loaded")
    return []

def latlng(rec):
    v = rec.get("latlng") or rec.get("location") or {}
    if isinstance(v, dict):
        lat = v.get("latitude") or (v.get("coordinates") or [None, None])[1]
        lng = v.get("longitude") or (v.get("coordinates") or [None, None])[0]
        if lat and lng: return float(lat), float(lng)
    m = re.findall(r"-?\d+\.\d+", str(v) if v else "")
    if len(m) >= 2: return float(m[0]), float(m[1])
    if rec.get("latitude") and rec.get("longitude"): return float(rec["latitude"]), float(rec["longitude"])

def mins(txt):
    m = re.match(r"\s*(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", txt.lower())
    if not m: return None
    h = int(m[1]) % 12 + (12 if m[3] == "pm" else 0) if m[3] else int(m[1])
    return h * 60 + int(m[2] or 0)

def parse_limit(txt):
    """'2HR' -> 120. Ranges like '2HR-4HR' or '4HR-30MIN' vary by time of day, so use the smallest."""
    vals = [int(float(n) * (60 if u in ("hr", "hour") else 1))
            for n, u in re.findall(r"(\d+(?:\.\d+)?)\s*(hr|hour|min)", (txt or "").lower())]
    return min(vals) if vals else None

def parse_hours(txt):
    m = re.search(r"(\d{1,2}(?::\d{2})?\s*[ap]m?)\s*-\s*(\d{1,2}(?::\d{2})?\s*[ap]m?)", (txt or "").lower().replace("a ", "am ").replace("p ", "pm "))
    if m:
        a, b = mins(m[1].replace("a", "am").replace("amm", "am").replace("p", "pm").replace("pmm", "pm")), mins(m[2].replace("a", "am").replace("amm", "am").replace("p", "pm").replace("pmm", "pm"))
        if a is not None and b is not None: return a, b
    return 0, 1440

# Longest suffix first so "TH" is not eaten by a shorter token, and the route id keeps >= 4 characters.
_ROUTE_DAYS = (
    ("THURS", 3), ("THUR", 3), ("THU", 3), ("TUES", 1), ("TUE", 1),
    ("SATURDAY", 5), ("SUNDAY", 6), ("MONDAY", 0), ("WEDNESDAY", 2), ("FRIDAY", 4),
    ("SAT", 5), ("SUN", 6), ("MON", 0), ("WED", 2), ("FRI", 4),
    ("TH", 3), ("TU", 1), ("SA", 5), ("SU", 6), ("M", 0), ("W", 2), ("F", 4),
)

def split_route(route_no):
    """'10P136 Th' -> ('10P136', 3). Routes with no day suffix return (id, None)."""
    raw = re.sub(r"[^A-Za-z0-9]", "", route_no or "").upper()
    for suf, day in _ROUTE_DAYS:
        if raw.endswith(suf) and len(raw) - len(suf) >= 4:
            return raw[:-len(suf)], day
    return raw, None

def index_posted(rows):
    """Posted sweeping rows -> {route_id: [{days, start, end}, ...]}. Same hours share one window."""
    buckets = {}
    for rec in rows or []:
        base, day = split_route(rec.get("route_no") or rec.get("route") or "")
        if not base or day is None:
            continue
        a, b = mins(rec.get("time_start") or ""), mins(rec.get("time_end") or "")
        if a is None or b is None or a == b:
            continue
        group = buckets.setdefault(base, {}).setdefault((a, b), [])
        if day not in group:
            group.append(day)
    return {base: [{"days": sorted(days), "start": a, "end": b} for (a, b), days in sorted(groups.items())]
            for base, groups in buckets.items()}

# Approximate neighborhoods for LA Express Park’s December 1, 2026 average change.
# The meter screen is still the exact price. These boxes only decide when to mention the average.
_EXPRESS_AREAS = (
    ("Downtown", 34.030, 34.065, -118.270, -118.225,
     "In Downtown the average is about 24 to 30 cents an hour higher, depending on the time of day."),
    ("Hollywood", 34.090, 34.110, -118.355, -118.295,
     "In Hollywood the average is about 21 to 33 cents an hour higher."),
    ("Westwood", 34.052, 34.072, -118.455, -118.425,
     "In Westwood the average is about 12 to 24 cents an hour higher."),
    ("Venice", 33.968, 34.012, -118.485, -118.435,
     "In Venice the winter average is about 4 to 11 cents an hour lower than last fall and winter."),
)
EXPRESS_PARK_URL = "https://www.laexpresspark.org/new-rates-in-dtla-hollywood-and-westwood-2-2-3/"


def express_park_note(lat, lng, address, when):
    """Mention the Dec 1, 2026 average change. Does not replace the inventory price."""
    try:
        day = when.date()
    except AttributeError:
        return ""
    from datetime import date
    if day < date(2026, 12, 1):
        return ""
    area = ""
    for name, south, north, west, east, sentence in _EXPRESS_AREAS:
        if south <= lat <= north and west <= lng <= east:
            area = sentence
            break
    if not area:
        blob = (address or "").upper()
        for name, _s, _n, _w, _e, sentence in _EXPRESS_AREAS:
            if name.upper() in blob:
                area = sentence
                break
    if not area:
        return ""
    return ("LA Express Park changed demand prices on December 1, 2026. " + area +
            " The price shown here is from the LADOT meter inventory, loaded when this server is built. "
            "The meter screen is the exact price for this space.")


def meter_rules(rec):
    """The city's public feed has a limit and a price, but no enforced hours, so hours_known stays False
    unless a future version of the data adds them. Meter limits are suspended on LADOT holidays."""
    lim = parse_limit(rec.get("timelimit") or rec.get("meteredtimelimit"))
    hrs = rec.get("operatinghours") or rec.get("operating_hours") or rec.get("meter_hours")
    a, b = parse_hours(hrs)
    known = bool(hrs) and (a, b) != (0, 1440)
    if not lim: return []
    label = f"{lim}-minute limit" if lim < 60 else f"{lim // 60}-hour limit"
    rate = str(rec.get("raterange") or rec.get("rate_range") or "").strip()
    rate_type = str(rec.get("ratetype") or rec.get("rate_type") or "").strip().upper()
    return [{"kind": "limit", "days": [0, 1, 2, 3, 4, 5, 6], "start": a, "end": b, "label": label,
             "limit_min": lim, "source": "LADOT meter inventory",
             "confidence": "high" if known else "low", "hours_known": known,
             "skip_holidays": True, "also_sweep_holidays": False,
             "rate": rate, "rate_type": rate_type, "topic": "meter"}]

def flat(c):
    """Yield every [lng, lat] pair in nested GeoJSON coordinates."""
    if c and isinstance(c[0], (int, float)):
        yield c
    else:
        for x in c: yield from flat(x)

def load():
    print("Downloading meters...", flush=True)
    db = sqlite3.connect(DB)
    db.executescript("""DROP TABLE IF EXISTS meters; DROP TABLE IF EXISTS sweep;
      CREATE TABLE meters(id TEXT, lat REAL, lng REAL, address TEXT, rules TEXT);
      CREATE INDEX m_ll ON meters(lat, lng);
      CREATE TABLE sweep(id INTEGER, props TEXT, geom TEXT, minlat REAL, maxlat REAL, minlng REAL, maxlng REAL);""")
    n = 0
    for rec in get(METERS):
        p = latlng(rec)
        if p:
            db.execute("INSERT INTO meters VALUES(?,?,?,?,?)",
                       (rec.get("spaceid"), p[0], p[1], rec.get("blockface") or "", json.dumps(meter_rules(rec))))
            n += 1
    posted = {}
    try:
        posted = index_posted(get(POSTED))
        print(f"Posted sweeping schedules: {len(posted)} routes with hours", flush=True)
    except Exception as e:
        print("Warning: posted sweeping times not loaded:", e)
    s = matched = 0
    types = {}
    posted_areas = arcgis_features(POSTED_SWEEP, POSTED_SWEEP_FIELDS)
    print(f"Posted sweeping areas: {len(posted_areas)}", flush=True)
    for i, f in enumerate(posted_areas + sweep_features()):
        g = f.get("geometry") or {}
        types[g.get("type")] = types.get(g.get("type"), 0) + 1
        props = dict(f.get("properties") or {})
        if i == 0: print("Sample sweeping properties:", json.dumps(props)[:400], flush=True)
        if g.get("type") not in ("Polygon", "MultiPolygon", "LineString", "MultiLineString"): continue
        base, _day = split_route(props.get("Route") or props.get("route") or "")
        if base and base in posted:
            props["posted_times"] = posted[base]
            matched += 1
        pts = list(flat(g["coordinates"]))
        pad = 0.0004   # about 40 m, so streets (lines) still match nearby points
        db.execute("INSERT INTO sweep VALUES(?,?,?,?,?,?,?)",
                   (i, json.dumps(props), json.dumps(g),
                    min(p[1] for p in pts) - pad, max(p[1] for p in pts) + pad,
                    min(p[0] for p in pts) - pad, max(p[0] for p in pts) + pad))
        s += 1
    print("Sweeping geometry types:", types, "routes with posted hours attached:", matched, flush=True)
    db.execute("DROP TABLE IF EXISTS ppd")
    db.execute("CREATE TABLE ppd(props TEXT, geom TEXT, minlat REAL, maxlat REAL, minlng REAL, maxlng REAL)")
    p = 0
    try:                       # permit districts are optional: a failure here must not break the rest
        raw = get(PPD)
        feats = raw["features"] if isinstance(raw, dict) else [
            {"properties": {"ppdnum": rec.get("ppdnum"), "ppdname": rec.get("ppdname")},
             "geometry": rec.get("the_geom") or rec.get("geometry")} for rec in raw]
        for f in feats:
            g = f.get("geometry") or {}
            if g.get("type") not in ("Polygon", "MultiPolygon"): continue
            pts = list(flat(g["coordinates"]))
            db.execute("INSERT INTO ppd VALUES(?,?,?,?,?,?)", (json.dumps(f.get("properties") or {}), json.dumps(g),
                       min(q[1] for q in pts), max(q[1] for q in pts), min(q[0] for q in pts), max(q[0] for q in pts)))
            p += 1
    except Exception as e:
        print("Warning: permit districts not loaded:", e)
    lanes, stops, lots = load_bus_and_lots(db)
    flags = load_redflag(db)
    db.commit()
    print(f"Loaded {n} meters, {s} sweeping routes, {p} permit districts, {lanes} bus lanes, {stops} DASH stops, {lots} city lots, and {flags} Red Flag streets into {DB}")


BUS_LANES = "https://maps.lacity.org/arcgis/rest/services/Mapping/NavigateLA/MapServer/158"
BUS_LANE_FIELDS = "Proj_Name,Limits,Stat,City,Direction,Operation_Time,Length_Miles"
DASH_DOWNTOWN = "https://maps.lacity.org/lahub/rest/services/LADOT/MapServer/13"
DASH_COMMUNITY = "https://maps.lacity.org/arcgis/rest/services/Mapping/NavigateLA/MapServer/164"
DASH_FIELDS = "StopID,StopName,RouteName,RouteNameShort"
CITY_LOTS = "https://maps.lacity.org/lahub/rest/services/LADOT/MapServer/2"
LOT_FIELDS = "FacilityID,LotName,Address,Type,Hours,HourlyCost,DailyCost,Spaces,Status,Lat,Lon"


def _wgs(lng, lat):
    try:
        lng, lat = float(lng), float(lat)
    except (TypeError, ValueError):
        return None
    if abs(lat) <= 90 and abs(lng) <= 180:
        return lat, lng
    return None


def _prop(props, *names):
    for name in names:
        if props.get(name) not in (None, ""):
            return props.get(name)
    lowered = {str(k).lower(): v for k, v in props.items()}
    for name in names:
        if lowered.get(name.lower()) not in (None, ""):
            return lowered.get(name.lower())
    return ""


def _lane_active(stat):
    text = str(stat or "").strip().lower()
    if not text:
        return True
    return not any(word in text for word in ("propos", "future", "design", "concept"))


def _bbox(coords, pad):
    pts = list(flat(coords))
    return (min(p[1] for p in pts) - pad, max(p[1] for p in pts) + pad,
            min(p[0] for p in pts) - pad, max(p[0] for p in pts) + pad)


def load_bus_and_lots(db):
    """City bus lanes, DASH stops, and city-owned lots. A failed download does not undo the rest."""
    db.executescript("""
      DROP TABLE IF EXISTS buslanes; DROP TABLE IF EXISTS busstops; DROP TABLE IF EXISTS lots; DROP TABLE IF EXISTS coverage;
      CREATE TABLE buslanes(id INTEGER, name TEXT, limits TEXT, operation TEXT, geom TEXT,
        minlat REAL, maxlat REAL, minlng REAL, maxlng REAL, source TEXT);
      CREATE TABLE busstops(id TEXT, name TEXT, route TEXT, lat REAL, lng REAL, source TEXT);
      CREATE INDEX busstops_ll ON busstops(lat, lng);
      CREATE TABLE lots(id TEXT, name TEXT, address TEXT, kind TEXT, hours TEXT, spaces TEXT,
        hourly TEXT, daily TEXT, status TEXT, lat REAL, lng REAL, source TEXT);
      CREATE INDEX lots_ll ON lots(lat, lng);
      CREATE TABLE coverage(kind TEXT PRIMARY KEY, status TEXT, source TEXT, note TEXT);
    """)
    lane_feats = arcgis_features(BUS_LANES, BUS_LANE_FIELDS)
    lane_n = 0
    if lane_feats:
        for i, feat in enumerate(lane_feats):
            props = feat.get("properties") or {}
            if not _lane_active(_prop(props, "Stat")):
                continue
            geom = feat.get("geometry") or {}
            if geom.get("type") not in ("LineString", "MultiLineString"):
                continue
            try:
                box = _bbox(geom["coordinates"], 0.0012)
            except (ValueError, TypeError):
                continue
            db.execute("INSERT INTO buslanes VALUES(?,?,?,?,?,?,?,?,?,?)", (
                i, str(_prop(props, "Proj_Name"))[:120], str(_prop(props, "Limits"))[:200],
                str(_prop(props, "Operation_Time"))[:300], json.dumps(geom),
                box[0], box[1], box[2], box[3], buslanes.LANE_SOURCE_NAME))
            lane_n += 1
    if lane_n:
        db.execute("INSERT INTO coverage VALUES(?,?,?,?)", (
            "bus", "loaded", buslanes.LANE_SOURCE_NAME,
            f"{lane_n} lines from {buslanes.LANE_SOURCE_URL}"))
        print(f"Bus priority lanes: {lane_n}", flush=True)
    else:
        for i, lane in enumerate(buslanes.fallback_lanes()):
            box = _bbox(lane["geom"]["coordinates"], 0.0015)
            db.execute("INSERT INTO buslanes VALUES(?,?,?,?,?,?,?,?,?,?)", (
                i, lane["name"], lane["limits"], lane["operation"], json.dumps(lane["geom"]),
                box[0], box[1], box[2], box[3], lane["source"]))
        db.execute("INSERT INTO coverage VALUES(?,?,?,?)", (
            "bus", "fallback", "Approximate bus-priority corridors", buslanes.FALLBACK_SOURCE))
        print("Warning: bus-lane layer empty. Using the approximate corridor list.", flush=True)
    stop_sets = [("Downtown DASH Stops", arcgis_features(DASH_DOWNTOWN, DASH_FIELDS)),
                 ("Community DASH Stops", arcgis_features(DASH_COMMUNITY, DASH_FIELDS))]
    loaded_sets = [name for name, feats in stop_sets if feats]
    seen, stop_n = {}, 0
    for _name, feats in stop_sets:
        for feat in feats:
            geom = feat.get("geometry") or {}
            if geom.get("type") != "Point":
                continue
            coords = list(geom.get("coordinates") or [])[:2]
            if len(coords) < 2:
                continue
            pair = _wgs(*coords)
            if not pair:
                continue
            lat, lng = pair
            props = feat.get("properties") or {}
            name = str(_prop(props, "StopName") or "DASH stop").strip()[:180]
            route = str(_prop(props, "RouteName") or _prop(props, "RouteNameShort") or "").strip()
            key = (round(lat, 5), round(lng, 5), name.lower())
            slot = seen.get(key)
            if slot is None:
                seen[key] = {"name": name, "routes": [route] if route else [], "lat": lat, "lng": lng}
            elif route and route not in slot["routes"]:
                slot["routes"].append(route)
    for slot in seen.values():
        route = ", ".join(slot["routes"])[:180]
        db.execute("INSERT INTO busstops VALUES(?,?,?,?,?,?)", (
            str(stop_n), slot["name"], route, slot["lat"], slot["lng"], buslanes.STOP_SOURCE_NAME))
        stop_n += 1
    if stop_n:
        note = "Loaded " + " and ".join(loaded_sets) + ". " + " ".join(buslanes.STOP_SOURCE_URLS)
        db.execute("INSERT INTO coverage VALUES(?,?,?,?)", ("stops", "loaded", buslanes.STOP_SOURCE_NAME, note))
        print(f"DASH stops: {stop_n}", flush=True)
    else:
        db.execute("INSERT INTO coverage VALUES(?,?,?,?)", (
            "stops", "missing", buslanes.STOP_SOURCE_NAME, "DASH stop layers did not load."))
        print("Warning: DASH stops not loaded", flush=True)
    lot_n = 0
    lot_source = "LADOT City Owned Parking Lots"
    for feat in arcgis_features(CITY_LOTS, LOT_FIELDS):
        props = feat.get("properties") or {}
        geom = feat.get("geometry") or {}
        pair = None
        if geom.get("type") == "Point":
            pair = _wgs(*geom.get("coordinates", [None, None])[:2])
        if not pair:
            pair = _wgs(_prop(props, "Lon"), _prop(props, "Lat"))
        if not pair:
            continue
        lat, lng = pair
        db.execute("INSERT INTO lots VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", (
            str(_prop(props, "FacilityID") or lot_n)[:40],
            str(_prop(props, "LotName") or _prop(props, "Address") or "City lot")[:160],
            str(_prop(props, "Address"))[:160], str(_prop(props, "Type"))[:80],
            str(_prop(props, "Hours"))[:160], str(_prop(props, "Spaces"))[:40],
            str(_prop(props, "HourlyCost"))[:80], str(_prop(props, "DailyCost"))[:80],
            str(_prop(props, "Status"))[:40], lat, lng, lot_source))
        lot_n += 1
    if lot_n:
        db.execute("INSERT INTO coverage VALUES(?,?,?,?)", (
            "lots", "loaded", lot_source, f"{lot_n} facilities from {CITY_LOTS}"))
        print(f"City-owned lots: {lot_n}", flush=True)
    else:
        db.execute("INSERT INTO coverage VALUES(?,?,?,?)", (
            "lots", "missing", lot_source, "City-owned lot list did not load."))
        print("Warning: city lots not loaded", flush=True)
    return lane_n, stop_n, lot_n


REDFLAG_LAYER = "https://maps.lacity.org/arcgis/rest/services/Mapping/NavigateLA/MapServer/119"
REDFLAG_FIELDS = "STREET,ID,TOOLTIP"


def load_redflag(db):
    """Posted Red Flag streets. A failed download does not undo the meter load."""
    import redflag
    db.executescript("""
      DROP TABLE IF EXISTS redflag;
      CREATE TABLE redflag(id INTEGER, street TEXT, geom TEXT, minlat REAL, maxlat REAL, minlng REAL, maxlng REAL, source TEXT);
    """)
    db.execute("DELETE FROM coverage WHERE kind='redflag'")
    feats = arcgis_features(REDFLAG_LAYER, REDFLAG_FIELDS)
    count = 0
    for feat in feats:
        geom = feat.get("geometry") or {}
        if geom.get("type") not in ("LineString", "MultiLineString"):
            continue
        try:
            box = _bbox(geom["coordinates"], 0.0008)
        except (ValueError, TypeError):
            continue
        props = feat.get("properties") or {}
        street = str(_prop(props, "STREET") or _prop(props, "TOOLTIP") or "").strip()[:80]
        db.execute("INSERT INTO redflag VALUES(?,?,?,?,?,?,?,?)", (
            count, street, json.dumps(geom), box[0], box[1], box[2], box[3], redflag.ZONE_NAME))
        count += 1
    if count:
        db.execute("INSERT INTO coverage VALUES(?,?,?,?)", (
            "redflag", "loaded", redflag.ZONE_NAME, f"{count} streets. " + redflag.ZONE_NOTE))
        print(f"Red Flag streets: {count}", flush=True)
    else:
        db.execute("INSERT INTO coverage VALUES(?,?,?,?)", (
            "redflag", "missing", redflag.ZONE_NAME, "Red Flag street layer did not load. " + redflag.ZONE_NOTE))
        print("Warning: Red Flag streets not loaded", flush=True)
    return count

if __name__ == "__main__":
    load()
