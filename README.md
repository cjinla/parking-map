# Can I park here? (Los Angeles)

A phone web app for one question at the curb: **can I park here right now, and when do I have to move?**

Keith uses an iPhone only. The app is a Safari page that can be added to the home screen. The API stays on Render (`la-parking`, https://la-parking-yvn1.onrender.com). `render.yaml` is unchanged as a host: same service, same build (`pip install` then `python ingest.py`), same start (`python server.py`).

```bash
python ingest.py      # download city data into parking.db (needs internet)
python server.py      # http://localhost:8080
python test_backend.py
```

Python 3.9+. Runtime packages are `tzdata` and `pywebpush` (Web Push). City data is loaded with the standard library.

## On an iPhone

1. Open **Safari** (not Chrome) to https://la-parking-yvn1.onrender.com. The first open can take about a minute while the free Render instance wakes up.
2. Tap **Check this spot** and allow location. Or type an address.
3. Read the big answer: **Yes**, **No**, **Permit**, or **Unknown**. Under it: move-by time, time limit, meter price if the city published one, and a day-by-day timeline (today and the next three days).
4. Tap **Scan sign** to photograph one or more stacked signs, or open **What does the sign say?** and type it. Confirm the reading, then tap **Use this sign**. Posted signs override the city data, and a disagreement is called out. The photo is saved with the parking session.
5. Tap **I parked here**.
6. Tap **Add to Calendar** and add the event. It carries four alarms: 60 minutes before, 15 minutes before, 5 minutes before, and at the deadline. This is the alarm that still rings if notifications are off or the server is asleep. The parked screen also shows a large countdown. A website cannot put a widget on the lock screen.
7. For lock-screen alerts from the app itself (iOS 16.4 or newer):
   - Tap the **Share** button, then **Add to Home Screen**.
   - Open **Park LA** from the home screen icon (alerts do not work in a normal Safari tab).
   - Tap **Allow iPhone alerts**, then Allow.
8. The beep and vibration work only while the app is on screen. A locked phone needs the calendar alarm or the notification. iPhones do not vibrate from a web page.

To turn alerts on for a deploy, set the three environment variables below and redeploy. Until those are set, the app says so and the calendar alarm still works.

## Auto-park when the car disconnects

A web app cannot see Bluetooth or CarPlay. Keith’s car uses Bluetooth and sometimes CarPlay, so both disconnects should start the timer. Build **one** shortcut named Park LA, then add **two** automations that run it: CarPlay disconnects, and the car’s Bluetooth device disconnects. Each one gets Current Location and calls `POST /api/autopark`. The server saves the spot, schedules the 60-minute, 15-minute, 5-minute, and deadline alerts, and answers with a confirmation: `Parked at 5301 HOLLYWOOD BLVD, move by Mon 6:10 PM`. If this phone has allowed notifications, that same line is pushed immediately.

If both automations fire within 3 minutes, the second call keeps the first parking session and does not add another set of alarms, even when the two GPS readings disagree. A departure after that window gets its own timer.

The token is created on the phone (Set up auto-park) and stored in `sessions.db` on the server. It is not in the source code. Treat it like a password for this phone. After a Render restart the phone can send the same token again and the server will remember it.

Apple creates an iCloud Shortcut link only from the phone (Shortcuts → Share → Copy iCloud Link). These steps are the recipe.

1. In the parking app, tap **Set up auto-park**. Leave that screen open. It shows the token and the address to call.
2. Open the **Shortcuts** app. Tap the **Shortcuts** tab (the one that is not Automation).
3. Tap **+**. Tap the name at the top and name it **Park LA**.
4. Add **Get Current Location**.
5. Add **Get Contents of URL**.
   - URL: paste the address from the app (`https://la-parking-yvn1.onrender.com/api/autopark` on the live site).
   - Method: **POST**.
   - Header: `Content-Type` = `application/json`.
   - Request Body: **JSON**, with three fields:
     - `token` (Text): paste the token from the app.
     - `lat` (Number): tap the value and choose **Latitude** from Get Current Location.
     - `lng` (Number): tap the value and choose **Longitude**.
6. Add **Get Dictionary from Input** (Contents of URL).
7. Add **Get Dictionary Value**. Key: `message`.
8. Add **Show Notification**. Title: Parked. Body: the Dictionary Value. Tap **Done**.
9. Tap the **Automation** tab, then **+**, then **Create Personal Automation**.
10. Tap **CarPlay**, then **Disconnects**. Turn off **Ask Before Running**. If the choice says **Run Immediately**, pick that.
11. Tap **Next**. Add **Run Shortcut** and choose **Park LA**. Tap **Done**.
12. Tap **+** again, then **Create Personal Automation**. Tap **Bluetooth**, tap **Choose**, pick the car (the name that shows while the phone is in the car), and choose **Is Disconnected**.
13. Turn off **Ask Before Running** when that switch is offered. Tap **Next**. Add **Run Shortcut** and choose **Park LA**. Tap **Done**.

A token can also be sent as `Authorization: Bearer <token>` instead of the JSON field.

Backup: the shortcut can **Open URL** `https://la-parking-yvn1.onrender.com/autopark`. That page uses the token saved on this phone and the GPS. It needs the screen on. The POST works with the phone locked.

CarPlay “Disconnects” can run with the phone locked. Apple sometimes still asks you to confirm the Bluetooth automation. If Ask Before Running cannot be turned off, tap the Shortcuts banner once when you park and the timer starts. The other automation still covers that trip.

The free Render service sleeps. The Shortcut wakes it. The first call after a long idle can take about a minute, and Shortcuts may report a timeout; run it once more.

## Scan a sign

On the spot screen, **Scan sign** opens the iPhone camera (`<input type="file" accept="image/*" capture="environment">`). Take one photo of the stack, or add another, then tap **Read sign**.

The server sends the image to OpenAI’s vision chat API (model `gpt-4o-mini` unless you change it) and asks only for the printed words. A local parser turns that text into time limits, days and hours, no-parking / tow-away, street sweeping, permit-only hours, meter hours and price, holiday wording, and arrows. You see those rules in plain language and can edit them before they are saved. Where the sign and the city feed disagree, the sign wins and the screen says so.

Environment variables, set in the Render dashboard, never committed:

- `SIGN_VISION_API_KEY` — OpenAI API key. If this is unset, the photo is still saved and the app asks you to type the sign.
- `SIGN_VISION_MODEL` — optional, default `gpt-4o-mini`.
- `SIGN_VISION_URL` — optional, default `https://api.openai.com/v1/chat/completions`, for a compatible endpoint.

`render.yaml` lists `SIGN_VISION_API_KEY` with `sync: false`.

## Pay, nearby spots, and the walk back

On a parked session, **Pay / extend** lists LADOT’s payment page, ParkMobile’s Los Angeles page, and — once you type the zone from the meter sticker — a text to **77447**. The city meter feed has a space id, not that zone number. After you pay, set **Paid until** with the wheels and the alarms move to that time. If street sweeping or a tow-away window is sooner, the earlier deadline stays.

**Find a legal spot nearby** lists curb segments within about 350 m that the city data says are legal right now, nearest first, with how long you can stay. A simple map of dots sits above the list. **Walk there** and the parked screen’s **Directions** open Apple Maps walking directions to the pin saved with the session.

## Reports, tickets, permits, holidays

**Report this block** can flag temporary no-parking (filming or construction, 8 hours unless you set another length up to 48), a broken meter (two weeks), or an enforcement or tow truck (2 hours). Another phone can tap **Still true** once. A phone can file 5 reports an hour. An unexpired temporary no-parking report within 40 m makes the spot **No**. The other two kinds are shown and do not change the legal answer.

**Ticket or tow** links to LADOT’s citation payment page, the PayTix portal, the contest / initial-review contact page, and the booted-and-towed page. **Export evidence** downloads the session’s place, times, rules that were shown, and the names of sign photos saved with it.

**My permit districts** saves the preferential district on your permit (for example PPD 118). A matching district is not applied to you. **City holidays** lists the year: meters off, or sweeping only.

## Arrival, curb side, and paying

**Watch for when I park** uses location while this page is open. If speed falls from driving to stopped, or the phone barely moves after it was moving, the page asks “Did you just park here?”. Confirming runs the same curb check as the button. iPhone Safari often leaves speed blank, so the page also looks at how far the point moved. Motion sensors need a tap and do not run in the background. A website cannot see CarPlay or Bluetooth, and it cannot keep watching after you lock the phone. The Shortcut in **Set up auto-park** is still the way to save the spot with the phone locked.

Street sweeping sends a louder push 5 minutes before the sweeper, and a siren while the page is open. Pushes repeat until you tap **I moved it**, for the minutes set in Alert times. With the page open, the beep can continue for up to 2 hours.

**Which sweeping sign is on your curb?** appears when this pin sits in two or more one-day posted schedules. Tap the schedule printed on your sign. The move-by countdown, warnings, and Add to Calendar then use only that curb’s window. Until you pick, every candidate schedule still counts as no parking. The city feed does not name the curb, and iPhone GPS is not tight enough to prove which side the car is on.

**This block** lists the meter spaces on the same block face. The parked screen has hour and minute wheels, like adding time on a meter. **Pay / extend** is the large button on the parked screen. Type the zone from the meter sticker once. The button saves it and opens a text to **77447** with that zone filled in, plus ParkMobile. The hour and minute wheels still move the alarm when you have added time. This app does not charge a card.

**Garages nearby** lists city-owned lots and garages from LADOT’s public lot list, nearest first, with the hours and the price printed in that list. That city price is not a reservation price. Each row opens SpotHero and ParkWhiz for that garage and the time you pick, so the price you would pay is on their site. PayByPhone has no public map link that takes a pin and a time without an API key, so that button opens PayByPhone for you to search. Nothing is scraped and no card is charged. A live quote inside this app stays off unless `GARAGE_QUOTE_API_KEY` and `GARAGE_QUOTE_API_URL` are both set on the server.

## Pay or extend from the car

CarPlay cannot show this website, and a website cannot take the parking payment on the car’s screen. Siri can run a shortcut while the phone is on CarPlay. The shortcut does not pay by itself when CarPlay disconnects. Use it when you want to pay or add time.

Build a second shortcut named Pay meter. It uses the same token as auto-park. In the app, tap **Set up pay shortcut** for the address. The steps:

1. Park once in the app, type the zone, and tap **Pay / extend**. That stores the zone for this phone.
2. In Shortcuts, tap **+** and name it **Pay meter**.
3. Add **Get Contents of URL**. URL: the pay address from the app (`https://la-parking-yvn1.onrender.com/api/carpay` on the live site). Method: **POST**. Header: `Content-Type` = `application/json`.
4. Request Body: **JSON**. `token` (Text): paste the token. Add `zone` only if you always park in one zone.
5. Add **Get Dictionary from Input**, then **Get Dictionary Value** for key `open_url`.
6. Add **Open URLs** with that value. A saved zone opens Messages, already addressed to 77447 with the zone in the body. No zone opens ParkMobile.
7. Add **Get Dictionary Value** for key `message`, then **Show Notification**.
8. Add the shortcut to Siri with the phrase **Pay the meter**.

iOS usually still asks you to tap Send. That tap is on the phone. The Park LA page does not appear on the CarPlay display. Do not attach this shortcut to the CarPlay-disconnect automation. That automation is only for starting the parking timer.

## Bus lane cameras

LADOT’s ABLE program puts cameras on DASH buses. They record cars stopped in a bus lane or a bus stop. Warning notices by mail started November 2, 2026. Citations are **$293** and start **January 2, 2027**. The program page is [ABLE](https://www.ladottransit.com/news/able-automated-bus-lane-enforcement/).

When the curb check is on a mapped bus-priority lane (about 40 m) or next to a mapped DASH stop (about 30 m), the answer screen shows a red **Bus lane camera** warning. The yes / no answer does not change, because a peak-hour lane is not a ban all day and the GPS can be a few meters off. Read the red paint and the sign. If you tap **I parked here**, the same warning is stored with the session, the “Parked at …” line includes it, and a **Bus lane camera** alert is sent with the other parked alerts.

If the city bus-lane layer did not load, the app uses a short list of named corridors (Alvarado, Grand, Olive, 5th, 6th, Figueroa, Aliso, Sepulveda) and says the line is approximate. Anywhere that list does not cover is **Unknown**, not a clearance. A loaded map with nothing nearby says no mapped lane or DASH stop was found. That is still not a promise: a Metro stop or a sign can ban the curb.

## Red Flag Day

On a posted hillside street, a red and white Red Flag sign means no parking when the Los Angeles Fire Department declares a Red Flag Day. Cars there are ticketed and towed. The street list is [NavigateLA Red Flag Restricted Areas](https://maps.lacity.org/arcgis/rest/services/Mapping/NavigateLA/MapServer/119): the posted streets, not one dot for each sign. LAFD says more than 1,700 signs stand on those streets.

The status is read from [lafd.org/redflag](https://lafd.org/redflag). If that page cannot be read, the app asks the National Weather Service for a Red Flag Warning in Los Angeles County. A weather warning is not the same as an LAFD parking ban, and the screen says so. If neither source can be read, the screen says the status could not be checked. That is not an all-clear.

When your pin is on one of those streets:

- If LAFD says restrictions are in effect, the answer is **No**.
- If LAFD has posted a start time, the move-by time moves up to that clock time, and the alert says “Red Flag Day starts at … Move your car off this street or it could get towed.”
- If restrictions are not in effect, you still see that this street is posted.
- While you are parked on that street, the server checks again about every 10 minutes and sends a push when a Red Flag Day is declared or about to start. The free server has to be awake to send it. Opening the app checks again.

## Street sweeping

The source is StreetsLA’s [Posted Street Sweeping Routes](https://services1.arcgis.com/PTh9WC0Sf2WS7AAq/arcgis/rest/services/Posted_Street_Sweeping_Routes_Update/FeatureServer/0) (no key). `ingest.py` asks for the fields that layer has now: `Route`, `Posted_Time`, `Boundaries`, `Posted_Day`, `Day_Short`, `Day_Number`, `Weeks`, `Weeks_Number`, `Odd_Even`, and `Route_Type`. The old `Day` field is gone. Requesting it makes the query fail, and the build then loads no routes. With the current fields the build loads about 871 posted routes.

`Odd_Even` is the week of the month, not the side of the street. Odd is the 1st and 3rd weeks. Even is the 2nd and 4th. The `Weeks` field is more specific when it is present (`1 & 3`, `2 & 4`, a single week, or `Weekly`). Los Angeles does not sweep a 5th week on the odd/even routes. A route marked Weekly, such as the downtown 1–4 AM areas, still runs every week. The live StreetsLA layer was checked again for this change: it still has no curb-side, compass, or odd/even address field, and a pin typically falls inside two one-day route polygons that cover the same neighborhood.

Each spot check also queries that layer for the pin, with a 4 second timeout. A successful answer, including “no route here,” is cached for 6 hours. If the live query fails, the app uses the routes saved at build time. If both are missing, the answer is **Unknown**, never Yes. On a meter the move-by time from the meter stays, and the big word is still Unknown. Set `PARK_LIVE_SWEEP=0` to skip the live query, which is what `python test_backend.py` does.

A street with no posted route says **No posted sweeping route found here**, and that the street can still be swept. The city polygons do not say which curb gets Thursday and which gets Friday. When two one-day schedules cover the pin, the card asks you to tap the schedule on your curb. Until you pick, every candidate day is no parking. A downtown Monday–Friday window stays in force after a pick, because that route is not a one-day curb schedule. Posted signs always win, and the data can be wrong.

The card shows the window, for example **Thu & Fri 8–10 AM, 2nd & 4th weeks**, and the next sweep, for example **Fri Dec 11 8:00 AM**. The move-by search looks 40 days ahead, so a sweep in a later week still caps the time. When that deadline is a week or more away, the move-by line includes the date, such as **Thu Dec 17 8:00 AM**. That same time is the “I parked here” countdown, the calendar event, and the 60, 15, and 5 minute web push reminders. The ticket checker names the weeks in the schedule it compares to the citation.

## Street-sweeping ticket refunds

LADOT has said it is auditing street-sweeping citations and will reimburse paid citations it decides were issued in error. The City Council asked for that review in [council file 24-1219-S1](https://lms.lacity.gov/files/24-1219-S1). **Ticket or tow** explains this and links to LADOT’s contest page, the citation payment page, and the council file.

**Check if my ticket may qualify** asks for the date and time on the ticket, and the place (the spot you just checked, your location, or an address). It compares that moment to the sweeping schedule and the holiday rules already in the app. When the schedule does not cover that time, or sweeping is off for a holiday, the screen says **may qualify, contest here**. When the schedule shows sweeping then, it says so and still points you at the contest page. It never says the ticket will be refunded. **Export this check** downloads the place, time, schedule, and those links.

## What the check returns

`GET /check?lat=&lng=` or `POST /check` with a sign. `POST /park` saves the spot and schedules reminders.

The answer includes: can you park right now, until when, the time limit, whether there is a meter and the price if known, and allowed vs blocked spans. The move-by time is the earliest of the time limit, a meter deadline, street sweeping, and a tow-away window.

`No` means do not park (or move now if you already did). `Permit` means the district requires a permit unless you tap **I have the permit**. `Unknown` means this curb is not in the city files, or street sweeping could not be checked. A failed sweeping lookup is never shown as Yes. On a meter, that Unknown answer still keeps the meter’s move-by time.

## Data sources

Wired to live city files (refreshed when Render builds, via `ingest.py`):

| Source | What it actually contains | How the app uses it |
| --- | --- | --- |
| [LADOT Metered Parking Inventory & Policies](https://data.lacity.org/Transportation/LADOT-Metered-Parking-Inventory-Policies/s49e-q6j2) | Space id, block face, rate type (`FLAT`, `TOD`, `JUMP`), rate range, time limit, coordinates | Nearest meter within 40 m (75 m for a typed address) is the curb segment. Price and time limit are shown. |
| [Posted street sweeping routes](https://services1.arcgis.com/PTh9WC0Sf2WS7AAq/arcgis/rest/services/Posted_Street_Sweeping_Routes_Update/FeatureServer/0) | Area polygons with route, posted day, posted time, boundaries, and weeks. `Weeks` is `1 & 3`, `2 & 4`, `1`, or `Weekly`. `Odd_Even` is the same idea: Odd is the 1st and 3rd weeks, Even is the 2nd and 4th. It is not a curb side. The live layer has no street-side, cardinal-direction, or odd/even address-range field, and the polygons cover a neighborhood, not one curb. About 871 posted routes. | Each check queries this layer (4 second timeout, 6 hour cache). The copy loaded by `ingest.py` is the fallback. When two one-day schedules overlap, the driver taps the curb sign and only that window is used. Until then, every candidate day is no-parking. A 5th week is not swept unless the route says Weekly. |
| [Posted Street Sweeping Routes](https://data.lacity.org/Transportation/Posted-Street-Sweeping-Routes/krk7-ayq2) | Route id, day (encoded on the route number), start, end, text boundaries. No GPS lines. | Hours are attached only when a polygon has a route id and no posted time of its own. |
| [BSS ADAPT major-street sweeping areas](https://services1.arcgis.com/PTh9WC0Sf2WS7AAq/arcgis/rest/services/ADAPT_AMRoutes/FeatureServer) | Polygons and a day field. Usually no hours. | Loaded with the build. If a point is inside one of these and no posted time was found, the app names the days and does not invent a clock time. |
| [LADOT preferential parking districts](https://data.lacity.org/dataset/LADOT_PPD/s3st-6nwi) | District polygon and name. No hours. | A warning, not a ban. Many districts still allow a short stay without a permit. |
| [LADOT holiday exemptions](https://ladotparking.org/parking-meters/parking-restrictions-holiday-parking/) | Which holidays suspend which rules. | See below. |
| [NavigateLA Bus Priority Lanes (Existing)](https://maps.lacity.org/arcgis/rest/services/Mapping/NavigateLA/MapServer/158) | Centerlines of installed bus-priority lanes, with limits and the hours the city printed (`WB 7:00 AM - 7:00 PM Weekdays`, `At All Times`, and so on). | A warning within about 40 m. Not a yes/no. If this layer does not download, a short labeled list of those corridors is used and everywhere else is Unknown. |
| [Downtown DASH stops](https://maps.lacity.org/lahub/rest/services/LADOT/MapServer/13) and [Community DASH stops](https://maps.lacity.org/arcgis/rest/services/Mapping/NavigateLA/MapServer/164) | Stop name, route, and a point. | A warning within about 30 m. ABLE’s first cameras ride DASH buses. Other agencies’ stops are not in these two layers. |
| [LADOT City Owned Parking Lots](https://maps.lacity.org/lahub/rest/services/LADOT/MapServer/2) | Lot name, address, surface lot or structure, hours, spaces, and the city’s listed hourly and daily price. | **Garages nearby**. The listed price is the city’s list, not a SpotHero or ParkWhiz quote. |
| [NavigateLA Red Flag Restricted Areas](https://maps.lacity.org/arcgis/rest/services/Mapping/NavigateLA/MapServer/119) | Posted Red Flag streets as lines, with the street name. LAFD counts more than 1,700 signs on these streets. | A warning within about 40 m. A ban only when [LAFD](https://lafd.org/redflag) says restrictions are in effect. |
| [LA Express Park, December 1, 2026 rates](https://www.laexpresspark.org/new-rates-in-dtla-hollywood-and-westwood-2-2-3/) | Average demand-price changes, not a price for one space. Downtown about 24 to 30 cents an hour higher, Hollywood about 21 to 33 cents, Westwood about 12 to 24 cents. Venice’s winter average is about 4 to 11 cents lower. | A note in those neighborhoods from December 1, 2026. The number in the answer is still the LADOT inventory price. The meter screen is the exact price. |

Meter prices are downloaded from that inventory every time Render builds the app. On December 8, 2026 a Hollywood Boulevard row in the inventory still listed `$1.50`. LA Express Park’s December 1 demand prices are an average on top of that list, so the app names the average change and still tells you to read the meter.

Meter rows do **not** include operating hours. The feed’s own description mentions hours, but the published columns are space, block, meter type, rate type, rate range, time limit, and coordinates. When hours are missing, the app says so and still offers a cautious “if the meter is running, the time limit ends at …” deadline. It does not pretend every meter runs 8 AM to 8 PM.

Sweeping areas cover a neighborhood, not one curb. Until the driver taps a side, every overlapping one-day schedule counts as no parking. After the tap, only that curb’s window caps the countdown.

E 7th St & Gladys Ave (Census match 34.038684, -118.243886, ZIP 90021) is inside three posted areas: DT 2, Monday–Friday 1:00–4:00 AM, Central Ave to Figueroa St / 5th St to 9th St; and Skid Row on Wednesday and Friday, same 1:00–4:00 AM, San Pedro St to Central Ave / 3rd St to 7th St. The nearest meter in the inventory is about 186 m away at 801 Agatha St (2-hour limit, $1.00–$2.50, rate changes by time of day). That limit is not applied at the intersection. No open dataset has a tow-away segment or a red-curb segment for this corner.

If the bus-lane download fails, the fallback corridors are Alvarado St (Temple to 7th), Sepulveda Bl (Weddington to Rayen), Grand Av, Olive St, Aliso St, 5th St, 6th St, and Figueroa St (23rd to Wilshire), using the hours published on that NavigateLA layer and a straight line between the limits. The screen says the line is approximate.

Garage quotes from a partner API are optional and off. Set both of these in the Render dashboard if you have a key. Leave them empty and the app only opens the reservation sites.

- `GARAGE_QUOTE_API_KEY`
- `GARAGE_QUOTE_API_URL` — for ParkWhiz quotes, `https://api.parkwhiz.com/v4/quotes/`. Any other URL is called with `lat`, `lng`, `start`, and `end`, and `Authorization: Bearer`. The key is not written into the page.

`render.yaml` lists both with `sync: false`. The build and start commands are unchanged.

### Holidays

From LADOT’s holiday page, meters, time limits, and no-parking / no-stopping rules that name days and hours are treated as not enforced on:

New Year’s Day, Martin Luther King Jr. Day, Presidents Day, Memorial Day, Juneteenth, Independence Day, Labor Day, Columbus Day (the second Monday in October), Veterans Day, Thanksgiving, and Christmas.

If the holiday is a Saturday, Friday is also an observed holiday. If it is a Sunday, Monday is also observed. Both the calendar day and the observed day are off.

Street sweeping is also off on **Cesar Chavez Day** (March 31, with the same weekend observation) and the **day after Thanksgiving**. Meters and time limits are still counted on those two days. LADOT’s page lists Cesar Chavez with the other holidays, and other write-ups say only sweeping stops. Skipping a real meter limit would cause a ticket, so the app keeps the limit and says why.

Red curbs and “no parking anytime” are never suspended. A sign that says **Holidays Enforced** can be entered in the sign form; those rules stay on.

After a holiday, check the spot again. A time limit can start the next morning, and the app does not carry yesterday’s free parking into today’s meter.

## Still not in the open data

These are placeholders. The screen says they are missing and the sign form is how you fill them in:

- **Meter hours.** Not in the inventory feed.
- **Tow-away and rush-hour zones.** No public curb geometry with hours was found. The LADOT “Regulatory Signs” layer is speed limits and turn signs, not parking plates. Do not assume a citywide 7–9 AM tow zone.
- **Red curbs / painted no-parking.** The layer named “LADOT Red Curb” on the city map server is a painting-program status map (years completed), not curb segments. If the curb is red, do not park.
- **Which side of the street, from the city map.** Posted routes name the days and the weeks, not which curb is swept on which day. The app asks the driver to tap the schedule on the sign.
- **“Holidays Enforced”** and the exact permit hours. Those are on the sign.
- **Real-time meter occupancy.** Not used. This app answers the rule, not whether the space is empty.
- **Every bus stop in the county.** The warning uses DASH stops plus the city’s bus-priority lanes. A Metro stop that is not a DASH stop can still be illegal to block. The screen says so when the map does not show one.
- **A reservation price inside this app.** SpotHero, ParkWhiz, and PayByPhone show that price. PayByPhone’s search needs their app or an API key. This app does not scrape them and does not charge a card.
- **Paying from the CarPlay screen.** Not possible for a website. The Pay meter shortcut is Siri plus a prefilled text, and iOS can still ask you to tap Send.

## Alarms

Reminders default to 60 minutes before, 15 minutes before, 5 minutes before, and an urgent alert at the deadline. The parked screen shows a large live countdown and the clock time to move. A website cannot add a real iPhone lock-screen widget, so Add to Calendar is the alarm that still rings if notifications are off. The calendar file has an alarm for each of those lead times and one at the deadline. **Alert times** on the phone changes those lead times. The deadline push uses Web Push urgency `high`, `requireInteraction` where the browser supports it (iOS ignores that flag), a distinct “Move your car now” title, and a new notification tag so the phone sounds again. While the page is open, that alert plays a louder beep and a long vibration. iOS does not let a website choose the lock-screen sound.

If you do not tap **I moved it** or **Snooze**, the urgent alert repeats every 3 minutes until 15 minutes after the deadline. Ending the session deletes every alert that has not been sent.

Street sweeping and tow-away or rush-hour deadlines also get an alert at 8 PM the night before, and a 7 AM alert when the restriction starts before 10 AM.

- **In the open app:** a countdown, a beep, and vibration where the phone allows it (iPhone Safari does not vibrate).
- **Web Push:** service worker `sw.js`, manifest, and a scheduler thread inside `server.py`. Works for a home-screen app on iOS 16.4+. The server sends the push; the phone must already have allowed notifications.
- **Calendar:** `GET /park/<id>.ics` with three `VALARM`s. This does not depend on the server staying awake.

Render’s free web service sleeps after a period with no traffic, and its disk is ephemeral. A push is sent only while the process is running, and parked sessions are lost on restart. The phone keeps the countdown in local storage and will save the spot again if the server forgot it. **Add to Calendar is the dependable alarm.**

### VAPID keys (do not commit them)

```bash
python vapid_keys.py
```

Put the three lines in the Render service environment:

- `VAPID_PUBLIC_KEY`
- `VAPID_PRIVATE_KEY` (one line, with `\n` between the PEM lines)
- `VAPID_SUBJECT` — a real `mailto:` address. Apple requires one.

`render.yaml` declares the names with `sync: false`, so a blueprint sync does not overwrite dashboard values. Redeploy after saving them. `GET /push/public-key` returns `configured: false` until the public and private keys are set, and `missing` lists every name that is still empty. Apple also requires `VAPID_SUBJECT`. If that line is empty, the app says so even when the two keys are set. Until those are in the Render dashboard, Add to Calendar is the alarm that still rings.

## Rules the evaluator already covers

Weekdays are Monday = 0. A rule with `start > end` runs past midnight. `no` beats `permit` beats `limit` when they overlap. A time limit stops when its own hours end, and the next deadline can be sweeping or a tow window. Sweeping rules can name weeks of the month, and the move-by search looks 40 days ahead. Tests in `test_backend.py` cover those cases plus sweeping weekdays and weeks of the month, a 5th week that is not swept, a side pick that drops the other curb’s day, a parked session that keeps that side after reload, holiday observation (including a Saturday holiday’s Friday), Cesar Chavez, the day after Thanksgiving, a red curb that stays in force on July 4, sign entry, the 60 / 15 / 5 / 0 reminders, a bus-lane warning that does not flip the answer to No, an Unknown bus lane when the map is missing, a sweeping ticket that may qualify on a holiday, the wrong week, or outside the posted hours, a ticket the schedule does not contradict, garage reservation links, the 77447 pay shortcut, a Red Flag ban only when LAFD says it is in effect, an unknown Red Flag status that is not treated as all clear, and the December 2026 meter-rate note. Offline tests set `PARK_LIVE_SWEEP=0`.

Posted signs always override this app. Data may be out of date.
