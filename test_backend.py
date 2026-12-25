"""Offline test: builds a tiny database by hand and checks the answers."""
import base64, json, sqlite3, os
os.environ["PARK_LIVE_SWEEP"] = "0"
from datetime import datetime
from zoneinfo import ZoneInfo
import ingest
ingest.DB = "test.db"
import server
server.DB = "test.db"
from rules import (Rule, move_by, answer, windows, apply_sign, rules_from_sign, holiday_name,
                   sweeping_holiday_name, parse_days)
import alarms
import citylinks
import signparse
import signread
import vapid_keys
from datetime import date

tz = ZoneInfo("America/Los_Angeles")
def at(s): return datetime.fromisoformat(s).replace(tzinfo=tz)

# 2-hour meter 8am-6pm every day, sweeping Wednesday 10am-12pm
rules = [Rule("limit", list(range(7)), 480, 1080, "2-hour meter", 120),
         Rule("no", [2], 600, 720, "Street sweeping")]
assert move_by(rules, at("2026-10-23T14:00"))["move_by"].startswith("2026-10-23T16:00")   # Fri 2pm -> 4pm
r = move_by(rules, at("2026-10-23T17:00"))                                                  # Fri 5pm -> 6pm meter ends, limit 7pm? no: free after 6pm
assert r["move_by"].startswith("2026-10-28T10:00"), r   # meter ends at 6pm, so next deadline is Wednesday sweeping
assert move_by(rules, at("2026-10-21T10:30"))["status"] == "no"                              # Wed sweeping
r = move_by(rules, at("2026-10-20T20:00"))                                                   # Tue 8pm free, sweeping next day 10am
assert r["move_by"].startswith("2026-10-21T10:00"), r
# end-to-end through sqlite
if os.path.exists("test.db"): os.remove("test.db")
db = sqlite3.connect("test.db")
db.executescript("CREATE TABLE meters(id,lat,lng,address,rules); CREATE TABLE sweep(id,props,geom,minlat,maxlat,minlng,maxlng);")
db.execute("INSERT INTO meters VALUES('1',34.1016,-118.3387,'HOLLYWOOD BLVD',?)",
           (json.dumps([{"kind":"limit","days":list(range(7)),"start":480,"end":1080,"label":"2-hour meter","limit_min":120,"source":"t","confidence":"high"}]),))
db.execute("CREATE TABLE ppd(props,geom,minlat,maxlat,minlng,maxlng)")
db.execute("INSERT INTO ppd VALUES('{}',?,34.0,34.2,-118.4,-118.3)",(json.dumps({"type":"Polygon","coordinates":[[[-118.4,34.0],[-118.3,34.0],[-118.3,34.2],[-118.4,34.2],[-118.4,34.0]]]}),))
db.commit()
rs, addr, conf, warns = server.lookup(34.1016, -118.3387, at("2026-10-23T14:00"))
assert len(warns) == 1
assert addr == "HOLLYWOOD BLVD" and conf == "high" and len(rs) == 1
assert ingest.parse_limit("2HR") == 120 and ingest.parse_limit("30 MIN") == 30
assert ingest.parse_hours("8AM-6PM") == (480, 1080), ingest.parse_hours("8AM-6PM")
assert ingest.parse_limit("2HR-4HR") == 120 and ingest.parse_limit("4HR-30MIN") == 30 and ingest.parse_limit("10HR") == 600
mr = ingest.meter_rules({"timelimit": "2HR"})[0]
assert mr["hours_known"] is False and mr["confidence"] == "low"
res = move_by([Rule(**mr)], at("2026-10-23T14:00"))
assert res["hours_known"] is False and "Check the sign" in res["headline"] and res["move_by"].startswith("2026-10-23T16:00"), res
body = server.assemble(34.1016, -118.3387, at("2026-10-23T14:00"))
assert body["can_park"] is True and body["answer_word"] == "Yes", body
assert body["move_by"].startswith("2026-10-23T16:00") and body["facts"]["time_limit"] == "2 hours"
assert body["timeline"][0]["date"] == "2026-10-23"
assert any(s["status"] == "limit" for s in body["timeline"][0]["segments"])
assert {g["id"] for g in body["gaps"]} >= {"sweep", "tow", "curb"}
assert "meter" not in {g["id"] for g in body["gaps"]}
os.remove("test.db")

# Overlap: tow-away beats a meter, and the earlier deadline wins.
tow = [Rule("limit", list(range(7)), 8*60, 18*60, "2-hour meter", 120, topic="meter"),
       Rule("no", list(range(5)), 8*60, 10*60, "Rush-hour tow-away", topic="tow")]
assert move_by(tow, at("2026-10-23T09:00"))["status"] == "no"
assert answer(tow, at("2026-10-23T10:30"))["move_by"].startswith("2026-10-23T12:30")
assert move_by(tow, at("2026-10-23T07:00"))["move_by"].startswith("2026-10-23T08:00")

# Overnight rule crosses midnight. Monday 2026-10-19.
night = [Rule("no", [0], 22*60, 6*60, "Overnight tow-away", topic="tow")]
assert move_by(night, at("2026-10-19T21:00"))["move_by"].startswith("2026-10-19T22:00")
assert move_by(night, at("2026-10-19T23:00"))["status"] == "no"
late = answer(night, at("2026-10-20T01:00"))
assert late["status"] == "no" and late["until"].startswith("2026-10-20T06:00"), late
assert answer(night, at("2026-10-20T06:00"))["status"] != "no"
mon = windows(night, at("2026-10-19T12:00"), 2)
assert any(s["status"] == "no" and s["start_min"] == 22*60 for s in mon[0]["segments"])
assert any(s["status"] == "no" and s["start_min"] == 0 and s["end_min"] == 6*60 for s in mon[1]["segments"])

# Sweeping is only on its weekday, and the timeline is three blocks that day.
sweep = [Rule("no", [2], 600, 720, "Street sweeping", topic="sweep")]
tl = windows(sweep, at("2026-10-20T08:00"), 4)  # Tue, Wed, Thu, Fri
assert tl[0]["weekday"] == "Tuesday" and all(s["status"] != "no" for s in tl[0]["segments"])
assert tl[1]["weekday"] == "Wednesday"
assert [(s["start_min"], s["end_min"], s["status"]) for s in tl[1]["segments"]] == [(0, 600, "ok"), (600, 720, "no"), (720, 1440, "ok")]

# Holidays. July 4 2026 is a Saturday, observed Friday July 3 as well.
assert holiday_name(date(2026, 1, 19)) == "Martin Luther King Jr. Day"
assert holiday_name(date(2026, 2, 16)) == "Presidents Day"
assert holiday_name(date(2026, 5, 25)) == "Memorial Day"
assert holiday_name(date(2026, 9, 7)) == "Labor Day"
assert holiday_name(date(2026, 10, 12)) == "Columbus Day"
assert holiday_name(date(2026, 11, 26)) == "Thanksgiving Day"
assert holiday_name(date(2026, 11, 11)) == "Veterans Day"
assert holiday_name(date(2026, 7, 4)) == "Independence Day"
assert holiday_name(date(2026, 7, 3)) == "Independence Day (observed)"
assert holiday_name(date(2026, 7, 2)) is None
assert holiday_name(date(2021, 7, 4)) == "Independence Day"
assert holiday_name(date(2021, 7, 5)) == "Independence Day (observed)"
assert holiday_name(date(2027, 12, 31)) == "New Year's Day (observed)"
assert sweeping_holiday_name(date(2026, 3, 31)) == "Cesar Chavez Day"
assert sweeping_holiday_name(date(2026, 11, 27)) == "Day after Thanksgiving"
assert holiday_name(date(2026, 3, 31)) is None

meter_h = Rule("limit", list(range(7)), 8*60, 18*60, "2-hour meter", 120, skip_holidays=True, hours_known=True, topic="meter")
sweep_h = Rule("no", [2], 600, 720, "Street sweeping", skip_holidays=True, also_sweep_holidays=True, topic="sweep")
vet = answer([meter_h, sweep_h], at("2026-11-11T10:30"))
assert vet["status"] != "no" and vet["holiday"] == "Veterans Day", vet
assert vet["move_by"].startswith("2026-11-18T10:00"), vet
mid = next(s for s in windows([meter_h, sweep_h], at("2026-11-11T10:30"), 1)[0]["segments"] if s["start_min"] <= 630 < s["end_min"])
assert mid["status"] == "ok" and "Not enforced" in mid["label"]
july3 = answer([meter_h], at("2026-07-03T10:00"))
assert july3["can_park"] is True and july3["move_by"] is None and "Independence" in july3["holiday"]
assert answer([meter_h], at("2026-07-02T10:00"))["move_by"].startswith("2026-07-02T12:00")
red = Rule("no", list(range(7)), 0, 1440, "Red curb", topic="curb")
assert answer([red], at("2026-07-04T15:00"))["status"] == "no"
cesar_meter = Rule("limit", list(range(7)), 8*60, 18*60, "2-hour meter", 120, skip_holidays=True, hours_known=True, topic="meter")
cesar_sweep = Rule("no", [1], 8*60, 10*60, "Street sweeping", skip_holidays=True, also_sweep_holidays=True, topic="sweep")
cesar = answer([cesar_meter, cesar_sweep], at("2026-03-31T09:00"))
assert cesar["status"] == "limit" and cesar["move_by"].startswith("2026-03-31T11:00"), cesar
assert "Cesar Chavez" in cesar["holiday_note"]
friday_after = answer([
    Rule("limit", list(range(7)), 8*60, 18*60, "2-hour meter", 120, skip_holidays=True, hours_known=True, topic="meter"),
    Rule("no", [4], 8*60, 12*60, "Street sweeping", skip_holidays=True, also_sweep_holidays=True, topic="sweep"),
], at("2026-11-27T10:00"))
assert friday_after["status"] == "limit" and friday_after["move_by"].startswith("2026-11-27T12:00"), friday_after
assert "Thanksgiving" in friday_after["holiday_note"]

assert parse_days("Th,F") == [3, 4] and parse_days("Tu") == [1] and parse_days("W") == [2]
assert parse_days("M") == [0] and parse_days("weekdays") == [0, 1, 2, 3, 4] and parse_days("Sunset") == []
rules_s, warn = server.sweep_from_props({"Day": "Th,F", "Boundaries": "Sherman Way"})
assert rules_s == [] and "Thursday" in warn and "Friday" in warn
rules_s, warn = server.sweep_from_props({"posted_times": [{"days": [2, 3], "start": 600, "end": 720}]})
assert rules_s[0].days == [2, 3] and rules_s[0].start == 600 and rules_s[0].also_sweep_holidays
rules_s, warn = server.sweep_from_props({"notes": "Wednesday 10:00 am - 12:00 pm"})
assert rules_s[0].days == [2] and rules_s[0].start == 600 and rules_s[0].end == 720

base, day = ingest.split_route("10P136 Th")
assert (base, day) == ("10P136", 3)
assert ingest.split_route("10P136 W")[1] == 2
assert ingest.split_route("EV231-9")[1] is None
posted = ingest.index_posted([
    {"route_no": "10P136 Th", "time_start": "8:00 AM", "time_end": "10:00 AM"},
    {"route_no": "10P136 W", "time_start": "8:00 AM", "time_end": "10:00 AM"},
])
assert posted["10P136"] == [{"days": [2, 3], "start": 480, "end": 600}]
priced = ingest.meter_rules({"timelimit": "2HR", "raterange": "$1.50", "ratetype": "FLAT"})[0]
assert priced["rate"] == "$1.50" and priced["rate_type"] == "FLAT" and priced["skip_holidays"] is True
tod = answer([Rule(**ingest.meter_rules({"timelimit": "2HR", "raterange": "$1.00 - $2.00", "ratetype": "TOD"})[0])], at("2026-10-23T14:00"))
assert tod["facts"]["meter"] == "Yes — $1.00 - $2.00 (changes by time of day)", tod["facts"]

sign = {"time_limit_min": 60, "limit_start": 480, "limit_end": 20*60, "limit_days": [0, 1, 2, 3, 4], "rate": "$1.50",
        "sweeping": [{"days": [2], "start": 600, "end": 720}],
        "tow": [{"days": [0, 1, 2, 3, 4], "start": 7*60, "end": 9*60}]}
signed = rules_from_sign(sign)
assert answer(signed, at("2026-10-21T10:30"))["status"] == "no"
assert answer(signed, at("2026-10-21T12:00"))["move_by"].startswith("2026-10-21T13:00")
enforced = rules_from_sign({"time_limit_min": 60, "limit_start": 480, "limit_end": 20*60,
                            "limit_days": [0, 1, 2, 3, 4], "holidays_enforced": True})
assert answer(enforced, at("2026-11-11T10:00"))["status"] == "limit"
city = [Rule("limit", list(range(7)), 0, 1440, "4-hour limit", 240, topic="meter", hours_known=False)]
assert apply_sign(city, {"time_limit_min": 30, "limit_start": 480, "limit_end": 1080})[0].limit_min == 30
assert apply_sign(city, {"time_limit_min": 0}) == []

alarms.SESSION_DB = "test-sessions.db"
for name in ("test-sessions.db", "test-sessions.db-wal", "test-sessions.db-shm"):
    if os.path.exists(name): os.remove(name)
assert [t["minutes_before"] for t in alarms.reminder_times(at("2026-10-23T14:10"), at("2026-10-23T14:00"))] == [5, 0]
assert [t["minutes_before"] for t in alarms.reminder_times(at("2026-10-23T14:03"), at("2026-10-23T14:00"))] == [0]
sid = alarms.upsert_sub({"endpoint": "https://push.example/abc", "keys": {"p256dh": "k", "auth": "a"}})
saved = alarms.save_park(34.1, -118.3, "HOLLYWOOD BLVD", at("2026-10-23T14:30"), "2-hour meter ends", "move", sid, at("2026-10-23T14:00"))
assert [r["minutes_before"] for r in saved["reminders"]] == [15, 5, 0]
ics = alarms.build_ics(saved["id"], at("2026-10-23T14:30"), "Move your car", "2-hour meter ends")
assert "TRIGGER:-PT15M" in ics and "TRIGGER:-PT5M" in ics and "TRIGGER:PT0S" in ics
sent = []
def fake(sub, payload):
    sent.append(payload["title"])
    return True
assert alarms.send_due(at("2026-10-23T14:15:05"), fake) == 1
assert alarms.send_due(at("2026-10-23T14:25:00"), fake) == 1
assert alarms.send_due(at("2026-10-23T14:30:00"), fake) == 1
assert sent == ["Move your car in 15 minutes", "Move your car in 5 minutes", "Move your car now"]
try:
    alarms.upsert_sub({})
    raise SystemExit("bad subscription was accepted")
except ValueError:
    pass
keys = vapid_keys.new_key_material()
assert len(keys["public_raw"]) == 65 and keys["private_pem"].startswith("-----BEGIN PRIVATE KEY-----")

# Auto-park: a Shortcut posts lat/lng with a per-phone token. No token is committed.
if os.path.exists("test.db"): os.remove("test.db")
db = sqlite3.connect("test.db")
db.executescript("""CREATE TABLE meters(id,lat,lng,address,rules);
 CREATE TABLE sweep(id,props,geom,minlat,maxlat,minlng,maxlng);
 CREATE TABLE ppd(props,geom,minlat,maxlat,minlng,maxlng);""")
db.execute("INSERT INTO meters VALUES('1',34.1016,-118.3387,'HOLLYWOOD BLVD',?)", (json.dumps([{
    "kind": "limit", "days": list(range(7)), "start": 480, "end": 1080, "label": "2-hour meter",
    "limit_min": 120, "source": "t", "confidence": "high", "hours_known": True, "topic": "meter"}]),))
db.execute("INSERT INTO meters VALUES('2',34.2,-118.2,'RED CURB',?)", (json.dumps([{
    "kind": "no", "days": list(range(7)), "start": 0, "end": 1440, "label": "Red curb", "topic": "curb"}]),))
db.commit()
server.DB = "test.db"
fresh = alarms.ensure_device()
assert alarms.valid_token(fresh) and alarms.ensure_device(fresh) == fresh
adopted = "a" * 40
assert alarms.ensure_device(adopted) == adopted
assert alarms.ensure_device("too-short") != "too-short"
code, payload = server.api_autopark({"lat": 34.1, "lng": -118.3}, "", at("2026-10-23T14:00"))
assert code == 401, payload
code, payload = server.api_autopark({"token": "b" * 40, "lat": 34.1, "lng": -118.3}, "", at("2026-10-23T14:00"))
assert code == 401
code, payload = server.api_autopark({"token": fresh}, "", at("2026-10-23T14:00"))
assert code == 400 and "lat" in payload["error"]
pushes = []
def grab(sub, payload):
    pushes.append(payload)
    return True
code, payload = server.api_autopark(
    {"token": fresh, "lat": 34.1016, "lng": -118.3387}, "", at("2026-10-23T14:00"), grab)
assert code == 200, payload
assert payload["message"] == "Parked at HOLLYWOOD BLVD, move by Fri 4:00 PM", payload
assert payload["alarm_at"].startswith("2026-10-23T16:00")
assert [r["minutes_before"] for r in payload["reminders"]] == [60, 15, 5, 0]
assert pushes == []
linked = alarms.ensure_device(sub={"endpoint": "https://push.example/auto", "keys": {"p256dh": "k", "auth": "a"}})
code, payload = server.api_autopark(
    {"lat": 34.1016, "lng": -118.3387}, "Bearer " + linked, at("2026-10-23T14:00"), grab)
assert code == 200 and pushes[-1]["title"] == "Parked", pushes
assert pushes[-1]["body"] == "Parked at HOLLYWOOD BLVD, move by Fri 4:00 PM"
again = len(pushes)
# Bluetooth disconnect, then CarPlay a minute later with a drifted GPS fix.
code, second = server.api_autopark(
    {"token": linked, "lat": 34.1035, "lng": -118.3387}, "", at("2026-10-23T14:01"), grab)
assert code == 200 and second["duplicate"] is True and second["id"] == payload["id"], second
assert len(pushes) == again
def counts(sql, args):
    conn = sqlite3.connect(alarms.SESSION_DB)
    try:
        return conn.execute(sql, args).fetchone()[0]
    finally:
        conn.close()
assert counts("SELECT COUNT(*) FROM parks WHERE device_token=? AND cancelled=0", (linked,)) == 1
assert counts("SELECT COUNT(*) FROM reminders WHERE park_id=?", (payload["id"],)) == 4
# After the window, a new departure gets its own session and its own 60 / 15 / 5 / deadline reminders.
code, later = server.api_autopark(
    {"token": linked, "lat": 34.1016, "lng": -118.3387}, "", at("2026-10-23T14:04"), grab)
assert code == 200 and later["duplicate"] is False and later["id"] != payload["id"], later
assert counts("SELECT COUNT(*) FROM reminders WHERE park_id=?", (later["id"],)) == 4
assert counts("SELECT COUNT(*) FROM reminders WHERE park_id=?", (payload["id"],)) == 4
red_token = alarms.ensure_device()
code, red = server.api_autopark(
    {"token": red_token, "lat": 34.2, "lng": -118.2}, "", at("2026-10-23T14:00"), grab)
assert code == 200 and red["message"] == "Parked at RED CURB, move now", red
empty_token = alarms.ensure_device()
code, nowhere = server.api_autopark(
    {"token": empty_token, "lat": 0, "lng": 0}, "", at("2026-10-23T14:00"), grab)
assert code == 200 and "No move-by time" in nowhere["message"]
# Escalating alerts: leads, night-before and morning for sweeping/tow, repeats, snooze, cancel.
sweep_deadline = at("2026-10-21T08:00")  # Wednesday 8 AM
planned = alarms.plan_alerts(sweep_deadline, at("2026-10-20T15:00"), "Street sweeping starts")
kinds = [a["kind"] for a in planned]
assert kinds == ["night", "morning", "60", "15", "5", "now"], kinds
assert next(a["at"] for a in planned if a["kind"] == "night") == at("2026-10-20T20:00")
assert next(a["at"] for a in planned if a["kind"] == "morning") == at("2026-10-21T07:00")
afternoon = alarms.plan_alerts(at("2026-10-21T14:00"), at("2026-10-20T12:00"), "Tow-away / no stopping starts")
assert "night" in [a["kind"] for a in afternoon] and "morning" not in [a["kind"] for a in afternoon]
late = alarms.plan_alerts(sweep_deadline, at("2026-10-20T21:00"), "Street sweeping starts")
assert "night" not in [a["kind"] for a in late] and "morning" in [a["kind"] for a in late]
early = alarms.plan_alerts(at("2026-10-21T06:30"), at("2026-10-20T18:00"), "Rush-hour tow-away starts")
assert next(a["at"] for a in early if a["kind"] == "morning") == at("2026-10-21T05:30")
custom = alarms.plan_alerts(at("2026-10-23T16:00"), at("2026-10-23T14:00"), "2-hour meter ends", {"lead_minutes": [30, 10]})
assert [a["minutes_before"] for a in custom if a["minutes_before"] is not None] == [30, 10, 0]
meter_only = alarms.plan_alerts(at("2026-10-23T16:00"), at("2026-10-23T14:00"), "2-hour meter ends")
assert [a["kind"] for a in meter_only] == ["60", "15", "5", "now"]
final = alarms.alert_content("now", "HOLLYWOOD BLVD", "Street sweeping starts", "abc")
assert final["title"] == "Move your car now" and final["requireInteraction"] is True and final["urgent"] is True and final["level"] == "final"
lead = alarms.alert_content("15", "HOLLYWOOD BLVD", "2-hour meter ends", "abc")
assert lead["title"] == "Move your car in 15 minutes" and lead["urgent"] is False
repeat = alarms.alert_content("repeat", "HOLLYWOOD BLVD", "Street sweeping starts", "abc")
assert repeat["title"] == "Still there — move the car" and repeat["requireInteraction"] is True
assert alarms.next_repeat(at("2026-10-23T16:00"), at("2026-10-23T16:00")) == at("2026-10-23T16:03")
assert alarms.next_repeat(at("2026-10-23T16:00"), at("2026-10-23T16:16")) is None
alarms.SESSION_DB = "test-alerts.db"
sid = alarms.upsert_sub({"endpoint": "https://push.example/nag", "keys": {"p256dh": "k", "auth": "a"}})
nag_park = alarms.save_park(34.1, -118.3, "HOLLYWOOD BLVD", at("2026-10-23T16:00"), "Street sweeping starts", "move", sid, at("2026-10-23T15:56"))
assert "night" not in [r["kind"] for r in nag_park["reminders"]]  # same afternoon
nag_msgs = []
def grab_nag(sub, payload):
    nag_msgs.append(payload)
    return True
assert alarms.send_due(at("2026-10-23T16:00:01"), grab_nag) == 1
assert nag_msgs[-1]["urgent"] is True and nag_msgs[-1]["requireInteraction"] is True
conn = sqlite3.connect(alarms.SESSION_DB)
queued = conn.execute("SELECT fire_at, kind FROM reminders WHERE park_id=? AND sent=0", (nag_park["id"],)).fetchall()
conn.close()
assert len(queued) == 1 and queued[0][1] == "repeat" and queued[0][0].startswith("2026-10-23T16:03"), queued
snoozed = alarms.snooze_park(nag_park["id"], at("2026-10-23T16:01"))
assert snoozed["snooze_until"].startswith("2026-10-23T16:11")
conn = sqlite3.connect(alarms.SESSION_DB)
left = conn.execute("SELECT fire_at FROM reminders WHERE park_id=? AND sent=0 AND kind='repeat'", (nag_park["id"],)).fetchall()
conn.close()
assert [row[0] for row in left] == [snoozed["snooze_until"]]
assert alarms.cancel_park(nag_park["id"]) is True
conn = sqlite3.connect(alarms.SESSION_DB)
assert conn.execute("SELECT COUNT(*) FROM reminders WHERE park_id=? AND sent=0", (nag_park["id"],)).fetchone()[0] == 0
conn.close()
assert alarms.send_due(at("2026-10-23T16:11"), grab_nag) == 0

# Sign text -> rules. Photos are not required; the vision API only supplies this text.
sweep = signparse.parse_sign_text("NO PARKING\nSTREET SWEEPING\nTUESDAY\n8AM - 10AM\n←")
assert sweep["summary"] == [
    "Street sweeping 8:00 AM–10:00 AM, Tuesday.",
    "Arrow points left. The rule applies that direction from the sign."]
assert sweep["sweeping"] == [{"days": [1], "start": 480, "end": 600}] and sweep["arrows"] == "left"
limit = signparse.parse_sign_text("2 HOUR PARKING\n8AM TO 6PM\nMONDAY - SATURDAY")
assert limit["time_limit_min"] == 120 and limit["limit_days"] == list(range(6))
assert limit["limit_start"] == 480 and limit["limit_end"] == 1080
assert limit["summary"] == ["2-hour parking, 8:00 AM–6:00 PM, Monday–Saturday."]
tow = signparse.parse_sign_text("TOW-AWAY\nNO STOPPING\n7AM - 9AM\n4PM - 7PM\nMONDAY THRU FRIDAY")
assert tow["tow"] == [{"days": list(range(5)), "start": 420, "end": 540},
                      {"days": list(range(5)), "start": 960, "end": 1140}]
assert "7:00 AM–9:00 AM and 4:00 PM–7:00 PM, Monday–Friday" in tow["summary"][0]
assert signparse.parse_sign_text("NO PARKING ANY TIME")["summary"] == ["No parking at any time."]
permit = signparse.parse_sign_text("PERMIT PARKING ONLY\n6PM - 8AM\nDAILY")
assert permit["permit"] == [{"days": list(range(7)), "start": 1080, "end": 480}]
meter = signparse.parse_sign_text("PAY AT METER\n$1.50 PER HOUR\n2 HOUR LIMIT\n8AM - 8PM\nMON - SAT")
assert meter["summary"] == ["2-hour meter, 8:00 AM–8:00 PM, Monday–Saturday, $1.50 per hour."]
one = signparse.parse_sign_text("1 HOUR PARKING\n8AM-6PM\nEXCEPT SUNDAY\nHOLIDAYS ENFORCED\n→")
assert one["time_limit_min"] == 60 and one["limit_days"] == list(range(6)) and one["holidays_enforced"] is True
assert one["arrows"] == "right" and any("Holidays are enforced." == line for line in one["summary"])
stacked = signparse.parse_sign_text(
    "NO PARKING\nSTREET SWEEPING\nWEDNESDAY\n8AM TO 10AM\n\n2 HOUR PARKING\n8AM TO 6PM\nMON - SAT")
assert stacked["sweeping"][0]["days"] == [2] and stacked["time_limit_min"] == 120
both = signparse.parse_sign_text("2 HOUR PARKING\n8AM - 6PM\n← →")
assert both["arrows"] == "both"
city = [Rule("limit", list(range(7)), 0, 1440, "2-hour limit", 120, topic="meter", hours_known=False)]
msgs = signparse.sign_conflicts(city, one)
assert msgs and "disagree" in msgs[0] and "Using the sign" in msgs[0] and "1-hour" in msgs[0]
same = signparse.parse_sign_text("2 HOUR PARKING\n8AM TO 6PM\nMONDAY - SATURDAY")
agree_city = [Rule("limit", list(range(6)), 480, 1080, "2-hour limit", 120, topic="meter", hours_known=True)]
assert signparse.sign_conflicts(agree_city, same) == []
merged = apply_sign(city, one)
assert len(merged) == 1 and merged[0].limit_min == 60 and merged[0].source == "Sign you entered"
os.environ.pop("SIGN_VISION_API_KEY", None)
assert signread.configured() is False
try:
    signread.decode_images([])
    raise SystemExit("empty photos were accepted")
except ValueError:
    pass
tiny = base64.b64encode(b"\x89PNG\r\n\x1a\n").decode()
saved_scan = signread.read_sign(signread.decode_images(["data:image/png;base64," + tiny]), [])
assert saved_scan["available"] is False and saved_scan["scan_id"] and "Type what the sign says" in saved_scan["message"]
assert signread.attach_scan(saved_scan["scan_id"], "park123") == 1
# Holiday calendar, saved permits, paid-until, nearby legal spots, crowd reports.
from rules import holiday_calendar, permit_covers
cal = {h["date"]: h for h in holiday_calendar(2026)}
assert cal["2026-01-01"]["meters_off"] and cal["2026-01-01"]["sweeping_off"]
assert cal["2026-07-03"]["meters_off"] and cal["2026-07-04"]["meters_off"]
assert cal["2026-03-31"]["sweeping_off"] and cal["2026-03-31"]["meters_off"] is False
assert cal["2026-11-26"]["meters_off"] and cal["2026-11-27"]["sweeping_off"] and cal["2026-11-27"]["meters_off"] is False
assert permit_covers("Preferential Parking District PPD 118", ["118"])
assert permit_covers("PPD 119", ["118"]) is False
assert citylinks.text_pay_url("17-126") == "sms:77447&body=17126"
assert citylinks.text_pay_url("") is None
assert any("pay-a-citation" in item["url"] for item in citylinks.help_links())
assert any("booted-towed" in item["url"] for item in citylinks.help_links())

near = sqlite3.connect("nearby.db")
near.execute("CREATE TABLE meters(id,lat,lng,address,rules)")
near.execute("INSERT INTO meters VALUES('here',34.10,-118.30,'HERE ST',?)",
             (json.dumps([{"kind":"no","days":list(range(7)),"start":0,"end":1440,"label":"Red curb","source":"t"}]),))
near.execute("INSERT INTO meters VALUES('there',34.1002,-118.30,'THERE ST',?)",
             (json.dumps([{"kind":"limit","days":list(range(7)),"start":480,"end":1080,"label":"2-hour meter","limit_min":120,"source":"t","hours_known":True}]),))
near.commit()
near.close()
server.DB = "nearby.db"
spots = server.legal_nearby(34.10, -118.30, at("2026-10-23T10:00"))
assert len(spots) == 1 and spots[0]["address"] == "THERE ST" and spots[0]["stay_minutes"] == 120, spots

alarms.SESSION_DB = "test-reports.db"
if os.path.exists("test-reports.db"): os.remove("test-reports.db")
token = alarms.ensure_device()
rep = alarms.create_report(token, 34.10, -118.30, "temp_no_parking", "Film crew", at("2026-10-23T10:00"))
blocked = server.assemble(34.10, -118.30, at("2026-10-23T10:30"))
assert blocked["status"] == "no" and blocked["can_park"] is False and "Temporary no-parking" in blocked["reason"]
again = alarms.confirm_report(token, rep["id"], at("2026-10-23T10:31"))
assert again["already"] is True and again["confirms"] == 1
other = alarms.ensure_device()
confirmed = alarms.confirm_report(other, rep["id"], at("2026-10-23T10:32"))
assert confirmed["confirms"] == 2 and confirmed["already"] is False
for n in range(4):
    alarms.create_report(token, 34.11, -118.31, "broken_meter", str(n), at("2026-10-23T10:40"))
try:
    alarms.create_report(token, 34.11, -118.31, "enforcement", "sixth", at("2026-10-23T10:50"))
    raise SystemExit("abuse limit did not fire")
except ValueError:
    pass
spots = server.legal_nearby(34.10, -118.30, at("2026-10-23T10:30"))
assert spots == []

paid_park = alarms.save_park(34.1, -118.3, "THERE ST", at("2026-10-23T12:00"), "2-hour meter", "Move by noon",
                             None, at("2026-10-23T10:00"), token)
moved = alarms.reschedule_paid(paid_park["id"], at("2026-10-23T14:00"), at("2026-10-23T10:05"))
assert moved["ok"] and moved["alarm_at"].startswith("2026-10-23T14:00")
assert [r["kind"] for r in moved["reminders"]] == ["60", "15", "5", "now"]
sweep_park = alarms.save_park(34.1, -118.3, "THERE ST", at("2026-10-23T12:00"), "Street sweeping", "Sweeping",
                              None, at("2026-10-23T10:00"), token)
kept = alarms.reschedule_paid(sweep_park["id"], at("2026-10-23T15:00"), at("2026-10-23T10:05"))
assert kept["ok"] is False and kept["alarm_at"].startswith("2026-10-23T12:00")
text = server.evidence_text(paid_park["id"])
assert "THERE ST" in text and "Rules and warnings shown" in text

# E 7th St & Gladys Ave. Census geocoder: 34.038684, -118.243886.
# Posted sweeping areas that contain that point, and the nearest real meter (801 Agatha St, 186 m).
assert parse_days("Monday to Friday") == [0, 1, 2, 3, 4]
assert parse_days("Mon, Tue, Wed, Thu, & Fri") == [0, 1, 2, 3, 4]
gladys_routes = [
    {"Route": "DT 2", "Posted_Time": "1 am - 4 am", "Posted_Day": "Monday to Friday",
     "Day_Short": "Mon, Tue, Wed, Thu, & Fri",
     "Boundaries": "Central Ave to Figueroa St / 5th St to 9th St"},
    {"Route": "Skid Row W", "Posted_Time": "1 am - 4 am", "Posted_Day": "Wednesday",
     "Day_Short": "Wed", "Boundaries": "San Pedro St to Central Av / 3rd St to 7th St"},
    {"Route": "Skid Row F", "Posted_Time": "1 am - 4 am", "Posted_Day": "Friday",
     "Day_Short": "Fri", "Boundaries": "San Pedro St to Central Av / 3rd St to 7th St"},
]
dt2, dt2_warn = server.sweep_from_props(gladys_routes[0])
assert dt2[0].days == [0, 1, 2, 3, 4] and dt2[0].start == 60 and dt2[0].end == 240 and "DT 2" in dt2[0].label
assert "Central Ave" in dt2_warn and dt2[0].skip_holidays and dt2[0].also_sweep_holidays
GLADYS = (34.038684, -118.243886)
AGATHA = (34.03802, -118.245733)

def _box(lat, lng, pad=0.0012):
    ring = [[lng - pad, lat - pad], [lng + pad, lat - pad], [lng + pad, lat + pad],
            [lng - pad, lat + pad], [lng - pad, lat - pad]]
    return {"type": "Polygon", "coordinates": [ring]}

gdb = sqlite3.connect("gladys.db")
gdb.executescript("""CREATE TABLE meters(id,lat,lng,address,rules);
  CREATE TABLE sweep(id,props,geom,minlat,maxlat,minlng,maxlng);
  CREATE TABLE ppd(props,geom,minlat,maxlat,minlng,maxlng);""")
agatha_rules = ingest.meter_rules({"timelimit": "2HR", "raterange": "$1.00 - $2.50", "ratetype": "TOD"})
gdb.execute("INSERT INTO meters VALUES('ED832',?,?,?,?)",
            (AGATHA[0], AGATHA[1], "801 AGATHA ST", json.dumps(agatha_rules)))
geom = _box(*GLADYS)
pts = geom["coordinates"][0]
for i, props in enumerate(gladys_routes):
    gdb.execute("INSERT INTO sweep VALUES(?,?,?,?,?,?,?)",
                (i, json.dumps(props), json.dumps(geom),
                 min(p[1] for p in pts), max(p[1] for p in pts),
                 min(p[0] for p in pts), max(p[0] for p in pts)))
gdb.commit()
gdb.close()
server.DB = "gladys.db"
night = server.assemble(*GLADYS, at("2026-11-16T02:00"))  # Monday, sweeping in effect
assert night["status"] == "no" and night["can_park"] is False and "DT 2" in night["reason"], night
assert night["until"].startswith("2026-11-16T04:00")
assert all(r["kind"] != "limit" for r in night["rules"])
assert any("801 AGATHA ST" in w and "not applied" in w for w in night["warnings"])
assert any("San Pedro" in w for w in night["warnings"]) and any("Figueroa" in w for w in night["warnings"])
assert {g["id"] for g in night["gaps"]} >= {"meter", "tow", "curb"}
assert "sweep" not in {g["id"] for g in night["gaps"]}
day = server.assemble(*GLADYS, at("2026-11-16T10:00"))
assert day["can_park"] is True and day["move_by"].startswith("2026-11-17T01:00"), day
weekend = server.assemble(*GLADYS, at("2026-11-21T02:00"))  # Saturday, DT 2 is weekdays only
assert weekend["can_park"] is True and weekend["move_by"].startswith("2026-11-23T01:00"), weekend
veterans = server.assemble(*GLADYS, at("2026-11-11T02:00"))
assert veterans["can_park"] is True and "Veterans Day" in (veterans.get("holiday_note") or "")
assert veterans["move_by"].startswith("2026-11-12T01:00"), veterans
meter_spot = server.assemble(*AGATHA, at("2026-10-23T14:00"))
assert meter_spot["facts"]["time_limit"].startswith("2 hours") and meter_spot["meter"]["hours_known"] is False
assert "$1.00 - $2.50" in meter_spot["facts"]["meter"] and "changes by time of day" in meter_spot["facts"]["meter"]
assert "Check the sign" in meter_spot["headline"]

# Arrival detection, curb side, sweeping siren, and pay links.
import parkdetect
drive = []
for i, speed in ((0, 9), (8, 8), (16, 7), (24, 0.2), (32, 0), (40, 0)):
    drive.append({"t": i, "lat": 34.04, "lng": -118.24 - i * 0.00001, "speed": speed})
assert parkdetect.should_prompt(drive) is True
assert parkdetect.should_prompt(drive[:3]) is False
stopped = [{"t": i, "lat": 34.04, "lng": -118.24, "speed": 0} for i in (0, 10, 20, 30)]
assert parkdetect.should_prompt(stopped) is False
nospeed = [
    {"t": 14, "lat": 34.0400, "lng": -118.2400, "speed": None},
    {"t": 24, "lat": 34.0405, "lng": -118.2400, "speed": None},
    {"t": 40, "lat": 34.0405, "lng": -118.2400, "speed": None},
    {"t": 52, "lat": 34.04051, "lng": -118.24001, "speed": None},
]
assert parkdetect.should_prompt(nospeed) is True
from rules import address_side, apply_curb_side, sweep_choice_id, sweep_choices, needs_side_pick
assert address_side("801 AGATHA ST") == "odd" and address_side("800 AGATHA ST") == "even"
odd = Rule("no", [0], 60, 240, "odd sweep", topic="sweep", side="odd")
even = Rule("no", [2], 60, 240, "even sweep", topic="sweep", side="even")
kept, note = apply_curb_side([odd, even], "odd")
assert [r.label for r in kept] == ["odd sweep"] and "odd side" in note.lower()
plain, unspecified = apply_curb_side([Rule("no", [0], 60, 240, "area", topic="sweep")], "left")
assert len(plain) == 1 and unspecified == ""
sided, _warn = server.sweep_from_props({"Posted_Time": "1 am - 4 am", "Day_Short": "Wed", "Odd_Even": "odd", "Route": "Skid Row W"})
assert sided[0].side == "" and sided[0].weeks == [1, 3]
sweep_five = alarms.alert_content("5", "E 7TH ST", "Street sweeping (DT 2)", "abc")
assert sweep_five["title"] == "Street sweeping in 5 minutes" and sweep_five["level"] == "loud" and sweep_five["urgent"] is True
meter_five = alarms.alert_content("5", "E 7TH ST", "2-hour meter ends", "abc")
assert meter_five["title"] == "Move your car in 5 minutes" and meter_five["urgent"] is False
sweep_plan = alarms.plan_alerts(at("2026-10-21T08:00"), at("2026-10-20T15:00"), "Street sweeping starts")
assert next(a["level"] for a in sweep_plan if a["kind"] == "5") == "loud"
pay = citylinks.payment_options("ED832", "17126", 34.038684, -118.243886)
assert any(item["url"].startswith("sms:77447&body=17126") for item in pay["links"])
assert any("spothero.com" in item["url"] for item in pay["links"])
assert any("parkmobile.io/search" in item["url"] for item in pay["links"])
assert "merchant account" in pay["integration"]

# Bus-lane cameras, sweeping-ticket check, garage links, and in-car pay.
import buslanes
import tickets
line = ingest.esri_to_geo({"attributes": {"Proj_Name": "5th St"}, "geometry": {"paths": [[[-118.25, 34.05], [-118.24, 34.05]]]}})
assert line["geometry"]["type"] == "LineString" and line["properties"]["Proj_Name"] == "5th St"
poly = ingest.esri_to_geo({"attributes": {}, "geometry": {"rings": [[[0, 0], [1, 0], [1, 1], [0, 0]]]}})
assert poly["geometry"]["type"] == "MultiPolygon"
hit = buslanes.assess(buslanes.FALLBACK[0]["coordinates"][0][1], buslanes.FALLBACK[0]["coordinates"][0][0],
                      buslanes.fallback_lanes(), [], "fallback", "missing")
assert hit["alert"] is True and hit["status"] == "lane" and "approximate" in hit["detail"].lower(), hit
assert "January 2, 2027" in hit["warning"] and "$293" in hit["warning"] and "November 2, 2026" in hit["warning"]
unknown_lane = buslanes.assess(33.70, -118.90, buslanes.fallback_lanes(), [], "fallback", "missing")
assert unknown_lane["status"] == "unknown" and unknown_lane["alert"] is False and "Unknown" in unknown_lane["headline"]
clear_lane = buslanes.assess(33.70, -118.90, [{
    "name": "5th St", "limits": "Central to Hope", "operation": "WB weekdays",
    "geom": {"type": "LineString", "coordinates": [[-118.25, 34.05], [-118.24, 34.05]]},
    "source": buslanes.LANE_SOURCE_NAME, "buffer_m": 40,
}], [], "loaded", "loaded")
assert clear_lane["status"] == "clear" and clear_lane["alert"] is False
stop_hit = buslanes.assess(34.05, -118.25, [], [{
    "name": "7th / Figueroa", "route": "DASH A", "lat": 34.05015, "lng": -118.25, "source": "DASH",
}], "loaded", "loaded")
assert stop_hit["status"] == "stop" and stop_hit["alert"] is True and "DASH A" in stop_hit["warning"]

busdb = sqlite3.connect("bus.db")
busdb.executescript("""
  CREATE TABLE meters(id,lat,lng,address,rules);
  CREATE TABLE sweep(id,props,geom,minlat,maxlat,minlng,maxlng);
  CREATE TABLE ppd(props,geom,minlat,maxlat,minlng,maxlng);
  CREATE TABLE buslanes(id,name,limits,operation,geom,minlat,maxlat,minlng,maxlng,source);
  CREATE TABLE busstops(id,name,route,lat,lng,source);
  CREATE TABLE lots(id,name,address,kind,hours,spaces,hourly,daily,status,lat,lng,source);
  CREATE TABLE coverage(kind,status,source,note);
""")
lane_geom = {"type": "LineString", "coordinates": [[-118.252, 34.050], [-118.248, 34.050]]}
busdb.execute("INSERT INTO meters VALUES('M1',34.05,-118.25,'5TH ST',?)", (json.dumps([{
    "kind": "limit", "days": list(range(7)), "start": 480, "end": 1080, "label": "2-hour meter",
    "limit_min": 120, "source": "t", "confidence": "high", "hours_known": True, "topic": "meter",
    "skip_holidays": True}]),))
sweep_geom = _box(34.05, -118.25)
spts = sweep_geom["coordinates"][0]
busdb.execute("INSERT INTO sweep VALUES(?,?,?,?,?,?,?)", (
    1, json.dumps({"Posted_Time": "10:00 am - 12:00 pm", "Day_Short": "Wed", "Route": "TEST"}),
    json.dumps(sweep_geom), min(p[1] for p in spts), max(p[1] for p in spts),
    min(p[0] for p in spts), max(p[0] for p in spts)))
busdb.execute("INSERT INTO buslanes VALUES(?,?,?,?,?,?,?,?,?,?)", (
    1, "5th St", "Central Av to Hope St", "WB 7:00 AM - 7:00 PM Weekdays", json.dumps(lane_geom),
    34.049, 34.051, -118.253, -118.247, buslanes.LANE_SOURCE_NAME))
busdb.execute("INSERT INTO busstops VALUES(?,?,?,?,?,?)", ("1", "5th / Hill", "DASH D", 34.0502, -118.250, "DASH"))
busdb.execute("INSERT INTO lots VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", (
    "753", "Pershing Square", "532 S Olive St", "Structure", "6 AM-8 PM", "200", "$2 / hour", "$16", "",
    34.0522, -118.250, "LADOT City Owned Parking Lots"))
busdb.execute("INSERT INTO coverage VALUES('bus','loaded',?,?)", (buslanes.LANE_SOURCE_NAME, "test"))
busdb.execute("INSERT INTO coverage VALUES('stops','loaded',?,?)", (buslanes.STOP_SOURCE_NAME, "test"))
busdb.execute("INSERT INTO coverage VALUES('lots','loaded',?,?)", ("LADOT City Owned Parking Lots", "test"))
busdb.commit()
busdb.close()
server.DB = "bus.db"
checked = server.assemble(34.05, -118.25, at("2026-10-23T14:00"))
assert checked["can_park"] is True and checked["answer_word"] != "No", checked
assert checked["bus"]["alert"] is True and checked["bus"]["status"] in ("lane", "both")
assert "January 2, 2027" in checked["bus"]["warning"] and any("Bus lane camera" in w for w in checked["warnings"])
alarms.SESSION_DB = "test-bus-sessions.db"
for name in ("test-bus-sessions.db", "test-bus-sessions.db-wal", "test-bus-sessions.db-shm"):
    if os.path.exists(name): os.remove(name)
parked = server.park(34.05, -118.25, at("2026-10-23T14:00"))
assert parked["bus"]["alert"] is True and "January 2, 2027" in parked["reason"] and parked["reminders"][0]["kind"] == "bus"
assert parked["move_by"].startswith("2026-10-23T16:00"), parked
bus_push = alarms.alert_content("bus", "5TH ST", parked["reason"], parked["id"])
assert bus_push["title"] == "Bus lane camera" and bus_push["urgent"] is True and "January 2, 2027" in bus_push["body"]
away = server.assemble(34.20, -118.50, at("2026-10-23T14:00"))
assert away["bus"]["status"] == "clear" and away["bus"]["alert"] is False

wed = server.ticket_at(34.05, -118.25, at("2026-10-21T10:30"), "ABC123")
assert wed["verdict"] == "no_mismatch_shown", wed
joined = (wed["headline"] + " " + wed["detail"]).lower()
assert "may qualify" not in joined and "contest here" in joined and "eligible" not in joined
tue = server.ticket_at(34.05, -118.25, at("2026-10-20T10:30"))
assert tue["verdict"] == "may_qualify" and "may qualify, contest here" in (tue["headline"] + " " + tue["detail"]).lower()
assert "not a decision" in tue["detail"].lower() and "24-1219" in tue["evidence"]
vet_ticket = server.ticket_at(34.05, -118.25, at("2026-11-11T10:30"))
assert vet_ticket["verdict"] == "may_qualify" and "Veterans Day" in vet_ticket["detail"]
cesar_ticket = tickets.qualify([
    Rule("no", [1], 8*60, 10*60, "Street sweeping", skip_holidays=True, also_sweep_holidays=True, topic="sweep"),
], at("2026-03-31T09:00"), address="TEST ST")
assert cesar_ticket["verdict"] == "may_qualify" and "Cesar Chavez" in cesar_ticket["detail"]
assert "you qualify" not in cesar_ticket["evidence"].lower() and "refund approved" not in cesar_ticket["evidence"].lower()

links = citylinks.reservation_links(34.05, -118.25, at("2026-10-23T14:00"), at("2026-10-23T16:00"), "Pershing Square")
by_name = " ".join(item["url"] + " " + item["note"] for item in links)
assert "spothero.com/search?" in by_name and "34.050000" in by_name and "2026-10-23T14" in by_name
assert "parkwhiz.com/destination/Pershing-Square/" in by_name and "start=2026-10-23T14" in by_name
assert "https://www.paybyphone.com/" in by_name and "API key" in by_name
assert citylinks.quotes_configured() is False
off = citylinks.fetch_quotes(34.05, -118.25, at("2026-10-23T14:00"), at("2026-10-23T16:00"), lambda *a, **k: (_ for _ in ()).throw(AssertionError("quote API called while off")))
assert off["enabled"] is False and off["quotes"] == [] and "off" in off["note"]
os.environ["GARAGE_QUOTE_API_KEY"] = "test-key"
os.environ["GARAGE_QUOTE_API_URL"] = "https://api.parkwhiz.com/v4/quotes/"
seen = {}
class _QuoteResp:
    def __enter__(self): return self
    def __exit__(self, *args): return False
    def read(self):
        return json.dumps([{"location": {"name": "Flower Garage"}, "purchase_options": [{"price": {"USD": "$18"}}]}]).encode()
def _opener(req, timeout=8):
    seen["url"] = req.full_url
    seen["auth"] = req.get_header("Authorization")
    return _QuoteResp()
quoted = citylinks.fetch_quotes(34.05, -118.25, at("2026-10-23T14:00"), at("2026-10-23T16:00"), _opener)
assert quoted["enabled"] is True and quoted["quotes"][0]["name"] == "Flower Garage" and quoted["quotes"][0]["price"] == "$18"
from urllib.parse import unquote
assert "coordinates:34.050000,-118.250000" in unquote(seen["url"]) and seen["auth"] == "Bearer test-key", seen
assert "test-key" not in json.dumps(quoted)
os.environ.pop("GARAGE_QUOTE_API_KEY", None)
os.environ.pop("GARAGE_QUOTE_API_URL", None)
garages = server.garages_nearby(34.05, -118.25, at("2026-10-23T14:00"), at("2026-10-23T16:00"))
assert garages["coverage"] == "loaded" and len(garages["lots"]) == 1 and garages["lots"][0]["kind"] == "Garage"
assert garages["lots"][0]["name"] == "Pershing Square" and "City list price" in garages["lots"][0]["city_price_note"]
assert any("spothero.com/search" in item["url"] for item in garages["lots"][0]["links"])
assert garages["quotes"]["enabled"] is False

alarms.SESSION_DB = "test-carpay.db"
for name in ("test-carpay.db", "test-carpay.db-wal", "test-carpay.db-shm"):
    if os.path.exists(name): os.remove(name)
pay_token = alarms.ensure_device()
code, payload = server.api_carpay({}, "")
assert code == 401, payload
code, payload = server.api_carpay({"token": pay_token, "zone": "1"}, "")
assert code == 400 and "zone" in payload["error"].lower()
code, payload = server.api_carpay({"token": pay_token, "zone": "17-126"}, "")
assert code == 200 and payload["sms"] == "sms:77447&body=17126" and payload["open_url"] == payload["sms"], payload
assert "CarPlay" in payload["carplay"] and "Send" in payload["message"] and "does not charge a card" in payload["message"]
code, payload = server.api_carpay({"token": pay_token}, "")
assert payload["zone"] == "17126"
other_phone = alarms.ensure_device()
code, payload = server.api_carpay({"token": other_phone}, "")
assert payload["zone"] is None and payload["action"] == "parkmobile" and "parkmobile" in payload["open_url"]

real_arcgis = ingest.arcgis_features
ingest.arcgis_features = lambda *args, **kwargs: []
try:
    fb = sqlite3.connect("fallback.db")
    loaded_counts = ingest.load_bus_and_lots(fb)
    fb.commit()
    bus_cov = fb.execute("SELECT status, note FROM coverage WHERE kind='bus'").fetchone()
    stop_cov = fb.execute("SELECT status FROM coverage WHERE kind='stops'").fetchone()
    lot_cov = fb.execute("SELECT status FROM coverage WHERE kind='lots'").fetchone()
    lane_count = fb.execute("SELECT COUNT(*) FROM buslanes").fetchone()[0]
    fb.close()
finally:
    ingest.arcgis_features = real_arcgis
assert loaded_counts == (0, 0, 0)
assert bus_cov[0] == "fallback" and "Approximate" in bus_cov[1]
assert lane_count == len(buslanes.FALLBACK) and stop_cov[0] == "missing" and lot_cov[0] == "missing"

# Red Flag status, posted streets, countdown leads, and the December meter note.
import redflag
clear_html = '<div class="red-flag-block green"><time datetime="2026-12-08T08:41:51Z"></time><strong>RED FLAG PARKING RESTRICTIONS ARE NOT IN EFFECT</strong></div>'
parsed = redflag.parse_lafd_html(clear_html, at("2026-12-08T08:00"))
assert parsed["status"] == "clear" and parsed["source"] == "lafd" and "not in effect" in parsed["summary"].lower()
active_html = "<strong>RED FLAG PARKING RESTRICTIONS ARE IN EFFECT</strong>"
assert redflag.parse_lafd_html(active_html, at("2026-12-08T08:00"))["status"] == "in_effect"
soon_html = "<strong>RED FLAG PARKING RESTRICTIONS WILL BE IN EFFECT AT 8:00 AM</strong>"
soon = redflag.parse_lafd_html(soon_html, at("2026-12-08T06:00"))
assert soon["status"] == "scheduled" and soon["starts_text"] == "8:00 AM" and soon["starts_at"].startswith("2026-12-08T08:00"), soon
assert "not an all-clear" in redflag.parse_lafd_html("<html>no status</html>", at("2026-12-08T08:00"))["summary"].lower()
nws_only = redflag.combine(None, "down", redflag.parse_nws({"features": [{"properties": {
    "event": "Red Flag Warning", "areaDesc": "Los Angeles County", "onset": "2026-12-09T16:00:00+00:00"}}]}), None)
assert nws_only["status"] == "nws" and "not the same" in nws_only["summary"] and "not an all-clear" in nws_only["summary"].lower()
assert redflag.combine(parsed, None, nws_only, None)["status"] == "clear"
both_down = redflag.combine(None, "down", None, "down")
assert both_down["status"] == "unknown" and "not an all-clear" in both_down["summary"].lower()
class _Body:
    def __init__(self, text): self.text = text
    def __enter__(self): return self
    def __exit__(self, *args): return False
    def read(self): return self.text.encode()
def _open(req, timeout=12):
    if "lafd.org" in req.full_url:
        raise OSError("lafd down")
    return _Body(json.dumps({"features": [{"properties": {"event": "Red Flag Warning", "areaDesc": "Los Angeles County", "onset": "2026-12-09T16:00:00+00:00"}}]}))
fetched = redflag.fetch_status(at("2026-12-08T08:00"), _open)
assert fetched["status"] == "nws" and fetched["source"] == "nws"
sent_flags = []
def _send(sub, payload):
    sent_flags.append(payload["body"])
    return True
seen_keys = set()
def _claim(pid, key):
    if (pid, key) in seen_keys:
        return False
    seen_keys.add((pid, key))
    return True
flag_status = {"status": "scheduled", "starts_at": "2026-12-09T08:00:00-08:00", "starts_text": "8:00 AM", "checked": "t", "source": "lafd"}
assert redflag.notify([{"id": "park1", "street": "MULHOLLAND DR", "endpoint": "https://push.example/z", "p256dh": "k", "auth": "a"}],
                      flag_status, _send, _claim) == 1
assert "Red Flag Day starts at 8:00 AM" in sent_flags[0] and "towed" in sent_flags[0]
assert redflag.notify([{"id": "park1", "street": "MULHOLLAND DR", "endpoint": "https://push.example/z", "p256dh": "k", "auth": "a"}],
                      flag_status, _send, _claim) == 0

flag_line = {"type": "LineString", "coordinates": [[-118.401, 34.120], [-118.399, 34.120]]}
fdb = sqlite3.connect("redflag.db")
fdb.executescript("""CREATE TABLE meters(id,lat,lng,address,rules);
  CREATE TABLE sweep(id,props,geom,minlat,maxlat,minlng,maxlng);
  CREATE TABLE redflag(id,street,geom,minlat,maxlat,minlng,maxlng,source);
  CREATE TABLE coverage(kind,status,source,note);""")
fdb.execute("INSERT INTO meters VALUES('F1',34.12,-118.40,'MULHOLLAND DR',?)", (json.dumps([{
    "kind": "limit", "days": list(range(7)), "start": 480, "end": 1080, "label": "2-hour meter",
    "limit_min": 120, "hours_known": True, "topic": "meter", "skip_holidays": True}]),))
fdb.execute("INSERT INTO redflag VALUES(1,'MULHOLLAND DR',?,34.119,34.121,-118.402,-118.398,?)",
            (json.dumps(flag_line), redflag.ZONE_NAME))
fdb.execute("INSERT INTO coverage VALUES('redflag','loaded',?,?)", (redflag.ZONE_NAME, "test"))
fdb.commit()
fdb.close()
server.DB = "redflag.db"
try:
    redflag.set_status_for_tests({"status": "in_effect", "source": "lafd", "source_url": redflag.LAFD_URL,
                                 "checked": "t", "starts_at": None, "starts_text": "", "summary": "in effect"})
    banned = server.assemble(34.12, -118.40, at("2026-12-08T14:00"))
    assert banned["answer_word"] == "No" and banned["can_park"] is False and banned["redflag"]["ban"] is True, banned
    assert "towed" in banned["redflag"]["warning"].lower()
    redflag.set_status_for_tests({"status": "clear", "source": "lafd", "source_url": redflag.LAFD_URL,
                                 "checked": "t", "starts_at": None, "starts_text": "", "summary": "not in effect"})
    posted = server.assemble(34.12, -118.40, at("2026-12-08T14:00"))
    assert posted["can_park"] is True and posted["redflag"]["in_zone"] is True and "not in effect" in posted["redflag"]["warning"].lower()
    redflag.set_status_for_tests({"status": "unknown", "source": "lafd", "source_url": redflag.LAFD_URL,
                                 "checked": "", "starts_at": None, "starts_text": "",
                                 "summary": "Red Flag status could not be checked. This is not an all-clear."})
    unsure = server.assemble(34.12, -118.40, at("2026-12-08T14:00"))
    assert unsure["can_park"] is True and "not an all-clear" in unsure["redflag"]["warning"].lower()
    redflag.set_status_for_tests({"status": "scheduled", "source": "lafd", "source_url": redflag.LAFD_URL,
                                 "checked": "t", "starts_at": at("2026-12-08T15:00").isoformat(), "starts_text": "3:00 PM",
                                 "summary": "starts"})
    coming = server.assemble(34.12, -118.40, at("2026-12-08T14:00"))
    assert coming["can_park"] is True and coming["move_by"].startswith("2026-12-08T15:00"), coming
    assert "3:00 PM" in coming["reason"] and "towed" in coming["reason"]
    off_street = server.assemble(34.20, -118.40, at("2026-12-08T14:00"))
    assert off_street["redflag"]["in_zone"] is False and "redflag" not in {g["id"] for g in off_street["gaps"]}
finally:
    redflag.set_status_for_tests(None)
plain = sqlite3.connect("plain.db")
plain.execute("CREATE TABLE meters(id,lat,lng,address,rules)")
plain.execute("INSERT INTO meters VALUES('P',34.0,-118.2,'PLAIN ST','[]')")
plain.commit()
plain.close()
server.DB = "plain.db"
missing_map = server.assemble(34.0, -118.2, at("2026-12-08T14:00"))
assert any(g["id"] == "redflag" for g in missing_map["gaps"]) and missing_map["redflag"]["in_zone"] is False
assert ingest.express_park_note(34.1016, -118.3387, "HOLLYWOOD BLVD", at("2026-10-23T14:00")) == ""
note = ingest.express_park_note(34.1016, -118.3387, "HOLLYWOOD BLVD", at("2026-12-08T14:00"))
assert "December 1, 2026" in note and "Hollywood" in note and "meter screen" in note
assert ingest.express_park_note(34.20, -118.50, "SOME ST", at("2026-12-08T14:00")) == ""
ics60 = alarms.build_ics("deadline", at("2026-12-08T16:00"), "Move your car", "2-hour meter")
assert "TRIGGER:-PT60M" in ics60 and "TRIGGER:-PT15M" in ics60 and "TRIGGER:-PT5M" in ics60 and "TRIGGER:PT0S" in ics60
saved_keys = {name: os.environ.pop(name, None) for name in ("VAPID_PUBLIC_KEY", "VAPID_PRIVATE_KEY", "VAPID_SUBJECT")}
try:
    missing_keys = alarms.push_missing()
    assert missing_keys == ["VAPID_PUBLIC_KEY", "VAPID_PRIVATE_KEY", "VAPID_SUBJECT"]
finally:
    for name, value in saved_keys.items():
        if value is not None:
            os.environ[name] = value

# Posted sweeping weeks. Odd/Even is the week of the month, and a 5th week is not swept.
from rules import (describe_sweep, next_sweep, week_of_month, weeks_phrase, deadline_label)
assert "Day" not in ingest.POSTED_SWEEP_FIELDS.split(",")
assert "Weeks" in ingest.POSTED_SWEEP_FIELDS and "Odd_Even" in ingest.POSTED_SWEEP_FIELDS
assert week_of_month(date(2026, 12, 11)) == 2 and week_of_month(date(2026, 12, 17)) == 3
assert week_of_month(date(2026, 4, 30)) == 5
assert weeks_phrase([2, 4]) == "2nd & 4th weeks" and weeks_phrase([1, 3]) == "1st & 3rd weeks"
assert weeks_phrase([1, 2, 3, 4, 5]) == "every week" and weeks_phrase(None) == ""
echo_rules = [
    Rule("no", [3], 8*60, 10*60, "Street sweeping", topic="sweep", weeks=[2, 4],
         skip_holidays=True, also_sweep_holidays=True),
    Rule("no", [4], 8*60, 10*60, "Street sweeping", topic="sweep", weeks=[2, 4],
         skip_holidays=True, also_sweep_holidays=True),
]
assert describe_sweep(echo_rules) == "Thu & Fri 8–10 AM, 2nd & 4th weeks"
echo_now = at("2026-12-11T07:00")
echo_ans = answer(echo_rules, echo_now)
assert echo_ans["can_park"] is True and echo_ans["move_by"].startswith("2026-12-11T08:00"), echo_ans
assert next_sweep(echo_rules, echo_now)[0].isoformat().startswith("2026-12-11T08:00")
assert answer(echo_rules, at("2026-12-11T08:30"))["status"] == "no"
assert answer(echo_rules, at("2026-12-17T08:30"))["status"] != "no"  # 3rd week, not even
assert answer(echo_rules, at("2026-04-30T08:30"))["status"] != "no"  # 5th Thursday
jumped = answer(echo_rules, at("2026-04-24T11:00"))
assert jumped["move_by"].startswith("2026-05-08T08:00"), jumped  # next even Friday; May 8 is week 2
assert "May 8" in jumped["move_by_text"] and "8:00 AM" in jumped["move_by_text"]
holiday_skip = move_by(echo_rules, at("2026-12-24T11:00"))
assert holiday_skip["move_by"].startswith("2027-01-08T08:00"), holiday_skip  # Dec 25 is Christmas
glen_rules = [
    Rule("no", [3], 8*60, 10*60, "Street sweeping", topic="sweep", weeks=[1, 3],
         skip_holidays=True, also_sweep_holidays=True),
    Rule("no", [4], 8*60, 10*60, "Street sweeping", topic="sweep", weeks=[1, 3],
         skip_holidays=True, also_sweep_holidays=True),
]
glen_ans = answer(glen_rules, echo_now)
assert glen_ans["move_by"].startswith("2026-12-17T08:00"), glen_ans
assert glen_ans["move_by_text"] == "Thu Dec 17 8:00 AM", glen_ans
assert deadline_label(at("2026-12-16T08:00"), echo_now) == "Wed 8:00 AM"
thu_row, thu_warn = server.sweep_from_props({
    "Route": "5P223 Th", "Posted_Time": "8 am - 10 am", "Day_Short": "Thu",
    "Weeks": "2 & 4", "Weeks_Number": "2nd & 4th", "Odd_Even": "Even",
    "Boundaries": "Altivo Way to Sunset Bl",
})
fri_row, _fri_warn = server.sweep_from_props({
    "Route": "5P223 F", "Posted_Time": "8 am - 10 am", "Day_Short": "Fri",
    "Weeks": "2 & 4", "Odd_Even": "Even",
})
assert thu_row[0].days == [3] and thu_row[0].start == 480 and thu_row[0].end == 600
assert thu_row[0].weeks == [2, 4] and thu_row[0].side == "" and "check the sign" in thu_warn.lower()
assert describe_sweep(thu_row + fri_row) == "Thu & Fri 8–10 AM, 2nd & 4th weeks"
weekly_row, _weekly_warn = server.sweep_from_props({
    "Route": "DT 2", "Posted_Time": "1 am - 4 am", "Weeks": "Weekly", "Odd_Even": "Weekly",
    "Day_Short": "Mon, Tue, Wed, Thu, & Fri",
})
assert weekly_row[0].weeks == [1, 2, 3, 4, 5] and weekly_row[0].days == [0, 1, 2, 3, 4]
first_only, _ = server.sweep_from_props({
    "Posted_Time": "8 am - 10 am", "Day_Short": "Fri", "Weeks": "1", "Odd_Even": "Odd",
})
assert first_only[0].weeks == [1]
on_week = tickets.qualify(echo_rules, at("2026-12-10T09:00"), address="ECHO PARK AVE")
assert on_week["verdict"] == "no_mismatch_shown" and "2nd & 4th weeks" in on_week["schedule"], on_week
off_week = tickets.qualify(echo_rules, at("2026-12-17T09:00"), address="ECHO PARK AVE")
assert off_week["verdict"] == "may_qualify" and "2nd & 4th weeks" in off_week["schedule"]

# Build-time polygons, with the live query switched off.
sweepdb = sqlite3.connect("sweepcard.db")
sweepdb.executescript("""
  CREATE TABLE meters(id,lat,lng,address,rules);
  CREATE TABLE sweep(id,props,geom,minlat,maxlat,minlng,maxlng);
""")
card_geom = _box(34.08, -118.26, 0.01)
card_pts = card_geom["coordinates"][0]
for i, props in enumerate((
        {"Route": "5P223 Th", "Posted_Time": "8 am - 10 am", "Day_Short": "Thu",
         "Weeks": "2 & 4", "Odd_Even": "Even", "Boundaries": "Altivo Way to Sunset Bl"},
        {"Route": "5P223 F", "Posted_Time": "8 am - 10 am", "Day_Short": "Fri",
         "Weeks": "2 & 4", "Odd_Even": "Even", "Boundaries": "Altivo Way to Sunset Bl"})):
    sweepdb.execute("INSERT INTO sweep VALUES(?,?,?,?,?,?,?)", (
        i, json.dumps(props), json.dumps(card_geom),
        min(p[1] for p in card_pts), max(p[1] for p in card_pts),
        min(p[0] for p in card_pts), max(p[0] for p in card_pts)))
sweepdb.commit()
sweepdb.close()
server.DB = "sweepcard.db"
posted = server.assemble(34.08, -118.26, echo_now)
assert posted["sweeping"]["status"] == "found", posted.get("sweeping")
assert posted["sweeping"]["window"] == "Thu & Fri 8–10 AM, 2nd & 4th weeks", posted["sweeping"]
assert posted["sweeping"]["next"] == "Fri Dec 11 8:00 AM", posted["sweeping"]
assert "Posted signs always win" in posted["sweeping"]["note"] and "wrong" in posted["sweeping"]["note"]
assert posted["answer_word"] == "Yes" and posted["move_by"].startswith("2026-12-11T08:00")
kept_side = server.assemble(34.08, -118.26, echo_now, curb_side="odd")
assert kept_side["sweeping"]["window"] == posted["sweeping"]["window"]
assert kept_side["sweeping"]["needs_pick"] is True
assert "tap" in kept_side["sweeping"]["note"].lower()
assert len([c for c in kept_side["sweeping"]["choices"] if c["pickable"]]) == 2
thu_id = next(c["id"] for c in posted["sweeping"]["choices"] if c["days"] == [3])
fri_id = next(c["id"] for c in posted["sweeping"]["choices"] if c["days"] == [4])
thu_only = server.assemble(34.08, -118.26, echo_now, curb_side=thu_id)
assert thu_only["sweeping"]["window"] == "Thu 8–10 AM, 2nd & 4th weeks", thu_only["sweeping"]
assert thu_only["sweeping"]["next"] == "Thu Dec 24 8:00 AM", thu_only["sweeping"]
assert thu_only["move_by"].startswith("2026-12-24T08:00"), thu_only
assert thu_only["sweeping"]["needs_pick"] is False and thu_only["curb_side"] == thu_id
fri_only = server.assemble(34.08, -118.26, echo_now, curb_side=fri_id)
assert fri_only["sweeping"]["window"] == "Fri 8–10 AM, 2nd & 4th weeks", fri_only["sweeping"]
assert fri_only["move_by"].startswith("2026-12-11T08:00"), fri_only
assert needs_side_pick(echo_rules) and sweep_choice_id(echo_rules[0]) == thu_id
assert [c["label"] for c in sweep_choices(echo_rules)] == [
    "Thu 8–10 AM, 2nd & 4th weeks", "Fri 8–10 AM, 2nd & 4th weeks"]
assert [c["label"] for c in sweep_choices(list(reversed(echo_rules)))] == [
    "Thu 8–10 AM, 2nd & 4th weeks", "Fri 8–10 AM, 2nd & 4th weeks"]
picked_rules, picked_note = apply_curb_side(echo_rules, thu_id)
assert [r.days for r in picked_rules] == [[3]] and "Thursday" not in picked_note
assert "Thu 8–10 AM" in picked_note
fallback_rules, fallback_note = apply_curb_side(echo_rules, "")
assert len(fallback_rules) == 2 and "tap" in fallback_note.lower()
bare = server.assemble(34.20, -118.50, echo_now)
assert bare["sweeping"]["status"] == "none", bare.get("sweeping")
assert bare["sweeping"]["detail"] == "No posted sweeping route found here. This street can still be swept."
alarms.SESSION_DB = "test-sweep-park.db"
for name in ("test-sweep-park.db", "test-sweep-park.db-wal", "test-sweep-park.db-shm"):
    if os.path.exists(name): os.remove(name)
sweep_saved = server.park(34.08, -118.26, at("2026-12-10T12:00"))
assert sweep_saved["move_by"].startswith("2026-12-11T08:00"), sweep_saved
sweep_kinds = [item["kind"] for item in sweep_saved["reminders"]]
assert "60" in sweep_kinds and "15" in sweep_kinds and "5" in sweep_kinds, sweep_kinds
assert any(item["kind"] == "5" and item["level"] == "loud" for item in sweep_saved["reminders"])
sweep_ics = alarms.build_ics(sweep_saved["id"], datetime.fromisoformat(sweep_saved["move_by"]),
                             "Move your car", sweep_saved["reason"])
assert "DTSTART:20261211T160000Z" in sweep_ics and "TRIGGER:-PT60M" in sweep_ics
assert "TRIGGER:-PT15M" in sweep_ics and "TRIGGER:-PT5M" in sweep_ics
thu_park = server.park(34.08, -118.26, at("2026-12-10T12:00"), curb_side=thu_id)
assert thu_park["move_by"].startswith("2026-12-24T08:00"), thu_park
assert thu_park["curb_side"] == thu_id
thu_row = server.park_public(alarms.get_park(thu_park["id"]))
assert thu_row["curb_side"] == thu_id and thu_row["move_by"].startswith("2026-12-24T08:00")
thu_ics = alarms.build_ics(thu_park["id"], datetime.fromisoformat(thu_park["move_by"]),
                           "Move your car", thu_park["reason"])
assert "DTSTART:20261224T160000Z" in thu_ics
unsure_park = server.park(34.08, -118.26, at("2026-12-10T12:00"))
assert unsure_park["move_by"].startswith("2026-12-11T08:00"), unsure_park
assert unsure_park["needs_side_pick"] is True
updated = server.update_park_side(unsure_park["id"], thu_id, at("2026-12-10T12:05"))
assert updated["move_by"].startswith("2026-12-24T08:00"), updated
assert updated["curb_side"] == thu_id
reloaded = server.park_public(alarms.get_park(unsure_park["id"]))
assert reloaded["curb_side"] == thu_id and reloaded["move_by"].startswith("2026-12-24T08:00")
back = server.update_park_side(unsure_park["id"], "", at("2026-12-10T12:06"))
assert back["move_by"].startswith("2026-12-11T08:00"), back
assert back["needs_side_pick"] is True
area = Rule("no", [0, 1, 2, 3, 4], 60, 240, "Downtown sweep", topic="sweep", weeks=[1, 2, 3, 4, 5])
mixed, _mixed_note = apply_curb_side([area] + echo_rules, thu_id)
assert any(r.label == "Downtown sweep" for r in mixed)
assert [r.days for r in mixed if r.days == [3]] == [[3]]
assert not any(r.days == [4] for r in mixed)
assert needs_side_pick([area]) is False

# A meter with no sweeping table and no live lookup stays Unknown, and keeps the meter deadline.
meterdb = sqlite3.connect("meteronly.db")
meterdb.execute("CREATE TABLE meters(id,lat,lng,address,rules)")
meterdb.execute("INSERT INTO meters VALUES('1',34.1,-118.3,'METER ST',?)", (json.dumps([{
    "kind": "limit", "days": list(range(7)), "start": 8*60, "end": 18*60, "label": "2-hour meter",
    "limit_min": 120, "hours_known": True, "topic": "meter", "skip_holidays": True}]),))
meterdb.commit()
meterdb.close()
server.DB = "meteronly.db"
missed = server.assemble(34.1, -118.3, at("2026-12-11T09:00"))
assert missed["answer_word"] == "Unknown" and missed["can_park"] is None, missed
assert missed["move_by"].startswith("2026-12-11T11:00"), missed
assert missed["sweeping"]["status"] == "unknown"

# Live query: empty beats the fallback, an error uses the fallback, and a hit is cached for 6 hours.
assert server.SWEEP_TIMEOUT == 4 and server.SWEEP_CACHE_SECONDS == 6 * 60 * 60
original_fetch = server._fetch_live_sweep
os.environ["PARK_LIVE_SWEEP"] = "1"
server.DB = "sweepcard.db"
try:
    server._SWEEP_CACHE.clear()
    server._fetch_live_sweep = lambda lat, lng: []
    no_live = server.assemble(34.08, -118.26, echo_now)
    assert no_live["sweeping"]["status"] == "none" and not any(r.get("topic") == "sweep" for r in no_live["rules"])
    server._SWEEP_CACHE.clear()
    def _down(lat, lng):
        raise TimeoutError("timed out")
    server._fetch_live_sweep = _down
    fell_back = server.assemble(34.08, -118.26, echo_now)
    assert fell_back["sweeping"]["status"] == "found" and "2nd & 4th" in fell_back["sweeping"]["window"], fell_back["sweeping"]
    calls = {"n": 0}
    def _count(lat, lng):
        calls["n"] += 1
        return [{"Route": "7P323 Th", "Posted_Time": "8 am - 10 am", "Day_Short": "Thu",
                 "Weeks": "1 & 3", "Odd_Even": "Odd", "Boundaries": "Glendale Bl"}]
    server._fetch_live_sweep = _count
    server._SWEEP_CACHE.clear()
    live_hit = server.assemble(34.1148, -118.2639, echo_now)
    again = server.assemble(34.1148, -118.2639, echo_now)
    assert calls["n"] == 1, calls
    assert live_hit["sweeping"]["window"] == "Thu 8–10 AM, 1st & 3rd weeks", live_hit["sweeping"]
    assert live_hit["sweeping"]["next"] == "Thu Dec 17 8:00 AM", live_hit["sweeping"]
    assert again["sweeping"]["next"] == live_hit["sweeping"]["next"]
finally:
    server._fetch_live_sweep = original_fetch
    server._SWEEP_CACHE.clear()
    os.environ["PARK_LIVE_SWEEP"] = "0"

import shutil
shutil.rmtree(signread.PHOTO_DIR, ignore_errors=True)
os.remove("test.db")
for name in ("test-sessions.db", "test-sessions.db-wal", "test-sessions.db-shm",
             "test-alerts.db", "test-alerts.db-wal", "test-alerts.db-shm",
             "test-reports.db", "test-reports.db-wal", "test-reports.db-shm", "nearby.db", "gladys.db",
             "bus.db", "test-bus-sessions.db", "test-bus-sessions.db-wal", "test-bus-sessions.db-shm",
             "test-carpay.db", "test-carpay.db-wal", "test-carpay.db-shm", "fallback.db",
             "redflag.db", "plain.db", "sweepcard.db", "meteronly.db",
             "test-sweep-park.db", "test-sweep-park.db-wal", "test-sweep-park.db-shm"):
    if os.path.exists(name): os.remove(name)
print("all tests passed")
