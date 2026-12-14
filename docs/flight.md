# `ko flight` — design (2026-12-10)

`ko flight` answers three questions from [Exa's flight library](https://exa.ai/blog/flights): what is this flight doing, what's on this airport's board, and what flies between two places. OAG (the 2026-11-13 build) is the fallback for the status card only.

## Source: Exa's flight library

Every flight, board and route has one page on exa.ai, rendered from Exa's flight graph by a fixed template, no LLM. ko gets the page through Exa's contents API: $0.001 a page, live changes within a minute, 650 airlines and 4,200 airports. A direct fetch of exa.ai hits a Vercel bot check, so it has to be the API.

| Page | URL (under `https://exa.ai/library/flights/`) | Gives |
|---|---|---|
| Flight | `flight/QF1?date=2026-12-09`, or `?next=true` | Every leg that day: scheduled, estimated and actual local times with the UTC offset, terminal, gate, baggage claim, status, aircraft, codeshares |
| Board | `board/SYD,WSI?direction=departures&date=…&window=420-600` | Time, flight, airline, to/from, terminal/gate, status, codeshares; the first 100 in the window |
| Trip | `trip/SYD-MEL?date=…&stops=0` | Nonstops with the lowest one-way economy fare seen (USD, `~` = older); connections as `## Option N` with layovers |

Measured 2026-12-10:
- `next=true` gives only the leg in progress (QF1 returned just SIN→LHR). `date=` gives every leg, so a card with no date reads `next=true` for the day, then that day's page: two pages.
- A codeshare number (QF8414) returns the operating flight's page (EK414).
- ICAO codes (UAE414) aren't known: `ENTITY_NOT_FOUND`.
- `window` can't pass 1440: `1380-1500` is `ENTITY_NOT_FOUND`, the same tag as a bogus flight, airport or out-of-range date.
- A whole-day board at SYD is 400+ flights, and Exa lists the first 100, the earliest. So the default window is from 30 minutes ago to three hours ahead, at the airport's local time (zone from `airportsdata`).

## Design

- `ko flight EK414 [date]` → `status`; `ko flight SYD [date]` (three letters, several as `SYD,WSI`) → `board`; `ko flight trip SYD MEL [date] [--nonstop]`. `ko flight EK 414` and `ko flight UAE 414` stay flight numbers.
- `board --from 6-9` (also `7` = three hours, `18:30-21`) and `--arrivals`. A window past midnight stops there, with a note naming the next day's command.
- **Not found vs failed:** `ENTITY_NOT_FOUND` is an answer: exit 0, `[]` under `--json`, a stderr note (with the IATA hint for a three-letter carrier). Anything else is a failure. OAG is asked only on a failure, and only when `OAG_FLIGHT_INFO_KEY` is set; the stderr note says so.
- **Parsing:** the status card maps Exa's page into `Flight`, so the card and JSON don't change with the source. Every time must match `Thu, Dec 10, 2026 at 02:04 UTC+4`; a line that doesn't is an `upstream` error naming `ko exa get <url>`, never a guess. Board and trip rows keep Exa's columns, snake_cased, values as written; a header's `(UTC+11)` moves into each value so the key (`departs`) doesn't change with the zone.
- **Plain output:** the status card as before; board and trip print Exa's page as it comes.
- No cache: a page costs $0.001 and live status is the point.

### JSON (`ko flight <code> --json`)

Redone 2026-12-10 around Exa's page (**Breaking** against the OAG-era shape: the top-level `departure`/`arrival` and `updated_at` are gone).

```json
{
  "flight": "QF1", "airline": {"iata": "QF", "name": "Qantas"}, "operated_by": null,
  "date": "2026-12-09", "status": "delayed", "delay_min": 55, "duration_min": 1485,
  "aircraft": "388", "diverted_to": null,
  "legs": [{
    "departure": {"airport": {"iata": "SYD", "name": "Sydney Kingsford Smith International Airport", "city": "Sydney", "tz": "Australia/Sydney"},
                  "terminal": "1", "gate": "24", "scheduled": "2026-12-09T16:30:00+11:00",
                  "estimated": "2026-12-09T17:28:00+11:00", "actual": "2026-12-09T17:28:00+11:00", "delay_min": 58, "baggage": null},
    "arrival": {"airport": {"iata": "SIN", "…": "…"}, "baggage": "18", "…": "…"},
    "status": "landed", "duration_min": 485, "aircraft": "388", "diverted_to": null
  }, {"…": "SIN → LHR"}],
  "codeshares": ["AF 9699", "EK 5003"],
  "source": "exa", "fetched_at": "2026-12-10T03:00:00Z"
}
```

- `legs` is the one place for times, gates and the baggage belt.
- `status` is Exa's, lowercased (`scheduled`, `delayed`, `departed`, `landed`, `cancelled`, `diverted`…): the leg under way or next, `cancelled` if any leg is.
- `delay_min` is the lateness that matters now: the last arrival's, else the first departure's. Each stop has its own.
- `flight` is the number asked; a codeshare names its operating flight in `operated_by`.

`board --json`: `{title, summary, url, total, rows, notes}`. `trip --json`: `{title, summary, url, options: [{title, rows, notes}]}`.

## Fallback: OAG (built 2026-11-13)

`GET https://api.oag.com/flight-instances/?version=v2&CarrierCode=EK&FlightNumber=604&DepartureDateTime=<from>/<to>&CodeType=IATA,ICAO&Content=Status&Limit=10`, header `Subscription-Key`. Free tier: 1,000 calls a month, status included. Codes only, so names come from `airportsdata` and the airline name from OAG Master Data (`OAG_MASTER_DATA_KEY`, optional, cached for good). Responses are cached 5 minutes near today, 6 hours otherwise. Gate times, not runway times; `statusDetails` takes the latest `updatedAt`. Raw responses are fixtures in `tests/fixtures/flight/`.

Not built: AeroDataBox (RapidAPI free tier, ~200 lookups a month) was the planned second source. Exa made it unnecessary.
