# SeismicClaimWitness

A GenLayer Intelligent Contract that checks a seismic statement against the published earthquake catalogue. Site reports, insurance submissions and permit letters contain sentences such as "no earthquake of magnitude 5.0 or above occurred within 300 km of the site in 2025". That sentence is testable. The contract fixes a circle, a window and a claimed number of events, reads the catalogue, and reports how many real earthquakes there were, which was the largest, and where the claim stands.

The interesting part is the filtering, not the counting. The published catalogue carries explosions and quarry blasts alongside earthquakes, and the feed around a mining district is mostly not earthquakes at all. A count taken without the type filter looks perfectly reasonable and answers a different question.

## What it records

A `record` fixes a site, a radius, a minimum magnitude, a date window and a claimed count:

```json
{
  "id": "1",
  "record_key": "39300|-110500|200|250|2025-01-01|2025-12-31|22",
  "claim": {
    "claimed_count": 22,
    "counted": 10,
    "dropped_other_type": 12,
    "highest_alert": "green",
    "largest_magnitude_1e2": 413,
    "largest_day": "2025-09-10",
    "largest_place": "10 km W of Maeser, Utah",
    "first_day": "2025-01-01",
    "last_day": "2025-10-08",
    "reply_events": 22,
    "verdict": "OVERSTATED",
    "window_days": 365,
    "lat_mdeg": 39300,
    "lon_mdeg": -110500,
    "radius_km": 200,
    "min_magnitude_1e2": 250,
    "start_day": "2025-01-01",
    "end_day": "2025-12-31",
    "source": "usgs:fdsnws-event:earthquake:200km:mag2.50:2025-01-01:2025-12-31"
  }
}
```

Coordinates are millidegrees, so 39300 is 39.300 north and -110500 is 110.500 west. Magnitudes are hundredths, so 413 is 4.13 and 250 means "at least 2.50". The reply held 22 entries, 12 of them were mining explosions, and the stored verdict compares the 10 real earthquakes with the claimed 22.

| Method | Question it answers | Outcomes |
| --- | --- | --- |
| `record(lat_mdeg, lon_mdeg, radius_km, min_magnitude_1e2, start_day, end_day, claimed_count)` | How many earthquakes happened, and does the claim match? | `HELD`, `UNDERSTATED` or `OVERSTATED` |
| `get_record(record_id)` | What was stored for this record? | the JSON above, or `{}` |
| `count()` | How many records exist? | a number |
| `get_key(position)` | Which question sits at this position? | a key such as `39300\|-110500\|200\|250\|2025-01-01\|2025-12-31\|22`, or an empty string |

## Why the filter is the whole job

The catalogue is a catalogue of seismic events, not a catalogue of earthquakes. Around a mining district the majority of entries are blasts: a query at magnitude 1.50 over 250 km around Nevada returned 1327 entries in 2025, and 43 of them were explosions or quarry blasts. At the magnitude floor this contract allows the effect is still visible: the Utah window used in the live records returned 22 entries, 12 of them mining explosions, so a claim of 22 events was a claim about 10 earthquakes and 12 industrial shots.

Nothing in the reply announces that difference prominently. Each entry carries a `type` field, and the useful values are `earthquake`, `quarry blast`, `explosion`, `mining explosion`, `ice quake` and a few other industrial categories. The contract keeps `earthquake` and counts the rest in `dropped_other_type`, so a reader can see exactly how much of the reply was set aside.

Two more filters run before anything is counted. An entry without a magnitude cannot be compared with a threshold, and the catalogue does publish events whose magnitude has not been computed yet, so those are dropped and counted separately. An event that repeats is counted once, keyed by its identifier, because a feed that answers a long request in pages can repeat the same event at a page boundary.

The review status is kept rather than filtered. Every entry is either `reviewed` by a human or `automatic` from a detection algorithm, and the contract counts the unreviewed ones in `unreviewed` while still including them. Dropping them would be a defensible design too, but it would silently change the count on days when the automatic picks had not been reviewed yet, and a reader of the record would have no way to tell.

An empty reply is a real answer here, which is the opposite of how a missing-data contract has to behave. A quiet region genuinely has no events in a year, so a reply with no entries stores a count of zero, no largest event, and a verdict against the claim. There is no revert and no "no data" verdict, because for this source an empty list is data.

## Consensus design

There is no language model in this contract. The only non deterministic step is one HTTP fetch, and everything after it is parsing and integer arithmetic.

`record` runs inside `gl.vm.run_nondet`. The leader fetches the catalogue, filters it, walks it and returns a JSON object. The validator fetches the same catalogue itself, repeats the whole computation and accepts only on full equality:

```python
def validator_fn(leaders_res) -> bool:
    if not isinstance(leaders_res, gl.vm.Return):
        return False
    try:
        proposed = json.loads(leaders_res.calldata)
        checked = json.loads(leader_fn())
    except Exception:
        return False
    if not isinstance(proposed, dict):
        return False
    return proposed == checked
```

Every field is inside that comparison: the site, the radius, the magnitude floor, the window, the claimed count, the count of earthquakes, the verdict, the largest magnitude with its day and place, the first and last event days, the strongest alert level, the tsunami flag count, every drop counter and the source string. No field is decided by the leader alone.

Magnitudes arrive as JSON numbers and would become floats, so the document is parsed with `json.loads(body, parse_float=str, parse_int=str)` and every magnitude enters as text. `_magnitude_1e2` splits that text at the decimal point and returns hundredths, rounding half up from a third decimal, so `4.13` becomes 413 and a bare `5` becomes 500 exactly. No float is ever created, which matters because the largest event is chosen by comparing these integers.

Event times arrive as epoch milliseconds. The contract divides by the number of milliseconds in a day and subtracts the constant offset between 1 January 1970 and 1 January 1990, which gives a day number, and it converts that day number to a calendar date with the same integer routine it uses for the window bounds. A window is a closed range of day numbers, so an event at 23:59 on the end day is inside and one at 00:00 the next day is outside. The conversions were checked against Python's own `datetime` on 20,000 random dates and on four millisecond values that sit exactly on day boundaries.

The site is passed to the catalogue in decimal degrees, built from millidegrees by integer division and zero padding, and the magnitude floor is passed as hundredths in the same way. The request therefore carries `latitude=39.300` and `minmagnitude=2.50` without any float arithmetic, and a test pins that formatting so a change to the builder cannot quietly alter the query.

Seventeen paths revert instead of writing: a latitude outside the globe, a longitude outside the globe, a radius outside 1 to 500 km, a magnitude floor outside 2.50 to 9.99, a start day that is not a real date, an end day that is not a real date, a window that runs backwards, a window longer than 366 days, a claimed count above the size this contract counts, a question that is already recorded, a host answering with an error status, a reply that is not readable JSON, a reply that is not an object, a reply without a feature list, a reply larger than 8000 entries, an entry that is not an object, and an entry without properties.

## Live runs on Studionet

Chain `61999`, contract [`0x12F1DD5154fdf46896fC0Ac265d1c926e8354B9C`](https://explorer-studio.genlayer.com/address/0x12F1DD5154fdf46896fC0Ac265d1c926e8354B9C), deployer `0x264465Ee4bCe6E6ba6be6c976dE8CfccA2148B09`. Every call used 0 GEN in execution mode `Normal (Full Consensus)`.

| Step | Transaction | Consensus | Result |
| --- | --- | --- | --- |
| Deploy | [`0x504e33a2...090a226e`](https://explorer-studio.genlayer.com/tx/0x504e33a28c566fffdf860e79421bada1dcc82542888b7ef6f470c5c7090a226e) | Finalized, 4 of 5 agree, none against | contract created |
| `record` Utah, 200 km, magnitude 2.50, claim 22 | [`0x5800b8c4...5f48c43484`](https://explorer-studio.genlayer.com/tx/0x5800b8c4f25a7eee04a496cf459c2ce60ffc678f71d188419f0d6d5f48c43484) | Finalized, 3 of 5 agree, none against | 10 counted, 12 blasts dropped, `OVERSTATED` |
| `record` Greece, 300 km, magnitude 5.00, claim 0 | [`0xd28fff9f...a411fc0635`](https://explorer-studio.genlayer.com/tx/0xd28fff9f0e8b40b6b2cb28c46f6437d160810646738ae8f6e84811a411fc0635) | Finalized, 3 of 5 agree, none against | 16 counted, `UNDERSTATED` |
| `record` Iceland, 200 km, magnitude 4.50, claim 5 | [`0x86b4d210...979fab1783`](https://explorer-studio.genlayer.com/tx/0x86b4d210a681d2b0b3cc9aceb7fed604d3a25aea4114566611f97e979fab1783) | Finalized, 3 of 5 agree, none against | 4 counted, `OVERSTATED` |

The Utah record is the clearest one. The catalogue held 22 entries of at least magnitude 2.50 within 200 km of 39.300 north, 110.500 west in 2025, and 12 of them were mining explosions. The ten earthquakes ran from 1 January to 8 October, the largest was 4.13 on 10 September at 10 km west of Maeser, Utah, and the strongest alert level ever attached to one of them was green. A claim of 22 was therefore overstated by a factor of two, and the record says so with the drop count next to it.

The Greek record is the opposite direction. 300 km around 38.000 north, 24.000 east is the Aegean, and the catalogue held 16 earthquakes of at least magnitude 5.00 in 2025. The largest was 6.20 on 22 May, south east of Emporeio, and the events ran from 21 January to 8 September, reaching a yellow alert. A claim that nothing of that size happened is understated, and the record names the 6.20 that contradicts it.

The Icelandic record covers a small, well instrumented area: 4 earthquakes of at least 4.50 within 200 km of Grindavik in 2025, the largest 5.20 on 1 April, with no alert level attached to any of them. A claim of 5 overstates it by one.

Published place names are stored with their original spelling, including non-ASCII characters such as Emporeio and Grindavik, because the JSON encoding of the record handles them and rewriting them would be a small dishonesty.

One call was sent with the radius value in the magnitude field and was refused before any fetch, with the message `min_magnitude_1e2 must be between 250 and 999`. That transaction is finalized with an execution error and wrote nothing. It is worth recording because it is the guard doing its job rather than a contract failure.

## Deploy and call

1. In [Studio](https://studio.genlayer.com), paste `contracts/seismic_claim_witness.py` and deploy with `Normal (Full Consensus)`.
2. Call `record` with `39300`, `-110500`, `200`, `250`, `2025-01-01`, `2025-12-31` and `22`. It returns `1` after roughly 20 to 60 seconds.
3. Call `record` with `38000`, `24000`, `300`, `500`, `2025-01-01`, `2025-12-31` and `0` to see an understated claim on a busy region.
4. Call `record` with `63900`, `-22400`, `200`, `450`, `2025-01-01`, `2025-12-31` and `5` for a quiet region, then read `get_record("1")`, `count()` or `get_key(0)`.

| Argument | Rule |
| --- | --- |
| `lat_mdeg` | Latitude in millidegrees, from -90000 to 90000. 51500 is 51.500 north |
| `lon_mdeg` | Longitude in millidegrees, from -180000 to 180000. Negative is west |
| `radius_km` | A whole number from 1 to 500. The catalogue does the geodesy |
| `min_magnitude_1e2` | A magnitude floor in hundredths, from 250 to 999. 250 is 2.50 |
| `start_day` | A real date in `YYYY-MM-DD` form between 1990 and 2100, inclusive |
| `end_day` | A real date in `YYYY-MM-DD` form, not before the start and at most 366 days later |
| `claimed_count` | The number of events the source claim asserts. Compared with the count of earthquakes |

The circle, the floor and the window are fixed in the record key, so the same question cannot be answered twice and cannot be quietly re-answered later. A different claim on the same window is a different record, which is deliberate: the point of a witness is to keep both readings, not to overwrite one with the other.

## Tests

```
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
python -m pytest tests/direct -q
```

35 direct mode tests, all passing on the code that is deployed. They cover the full record field by field, the three verdicts, explosions and quarry blasts being dropped, an event with no magnitude, an event with no time, an event below the floor, a repeated event, an event one day outside each end of the window, an empty catalogue as a valid answer with a claim of zero and with a claim of four, the largest event, a tie going to the earlier event, the place being cut at 120 characters, the unreviewed counter, the tsunami flag, the strongest alert being kept, a dropped event not lifting the alert, the decimal degree formatting of the request, four malformed replies, an oversized reply, an error status, all seven argument rules, a 366 day window, a leap day, duplicate rejection, a second claim as a second record, and the three views.

The suite was written before the contract was frozen and then used to attack it. Four deliberate changes were made to the deployed source and each one was caught: removing the earthquake type filter failed six tests, removing the duplicate guard failed five, reversing the tie break failed one, and inverting the tsunami flag failed two. The source was restored and its hash matched the deployed code again.

Direct mode replaces the host with captured bodies. It proves the parsing, the filters, the day arithmetic and the validator rule, not that five validators agree. The live table above is the evidence for the network side.

## What this does not prove

- The contract reads one catalogue. If that publisher served a wrong event list to every validator, the record would preserve the wrong count faithfully. A second catalogue would close that gap and is not implemented.
- The catalogue is not a complete record of what the ground did. It is a merged product of contributing networks, and its completeness varies by region and by magnitude. A quiet count near the magnitude floor says more about the network than about the earth.
- The radius is evaluated by the publisher, not by this contract. The contract sends the circle and trusts the reply to respect it, and only checks the magnitude floor, the window and the event type itself.
- Distance is not stored. A reader can see which event was the largest but not how far it was from the site, because that number would come from the publisher's own geometry.
- Magnitudes are published to two decimals and are model estimates, not measurements. Two agencies can report the same earthquake with different magnitudes, and the contract keeps whichever number the reply carried.
- A magnitude floor of 2.50 is deliberate. Below it the reply grows into thousands of entries and completeness varies so much that counts stop being comparable between regions.
- The window is at most 366 days and the record is written once. There is no recheck method, so a later revision of the catalogue does not move an existing record.
- The alert level is the publisher's impact estimate, not a measurement of damage, and most events carry none.
- The catalogued `type` is the publisher's classification. A shallow industrial event that was never reviewed may be typed as an earthquake, and the contract would count it.
- Host trust rests on TLS. The response is not signed and the contract checks no signature.

More detail, including what the consensus rule cannot catch, is in [docs/CONSENSUS.md](docs/CONSENSUS.md).

## Layout

```
contracts/seismic_claim_witness.py   the contract, one file, only json imported
tests/direct/                        35 direct mode tests
docs/CONSENSUS.md                    consensus rule, threat table, and its limits
requirements-dev.txt                 pinned test toolchain
```

## Data

One endpoint, read from `earthquake.usgs.gov` at `/fdsnws/event/1/query` with `format=geojson`, `latitude`, `longitude`, `maxradiuskm`, `minmagnitude`, `starttime`, `endtime` and `orderby=time-asc`. The reply is a GeoJSON FeatureCollection with a `metadata` block and a `features` array. Each feature carries an `id`, a geometry point and properties including `mag`, `time` in epoch milliseconds, `type`, `status`, `place`, `tsunami`, `alert`, `sig` and network fields.

Reply sizes for the three live windows were 16 KB, 12 KB and 3 KB. The service needs no key, has no documented quota for this endpoint, and answered ten identical requests with the same bytes before the contract was written. Times are UTC, which is what the contract reads: a date window is a range of UTC days.

MIT licensed.
