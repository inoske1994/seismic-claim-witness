# { "Depends": "py-genlayer:1jb45aa8ynh2a9c9xn3b7qqh8sm5q93hwfp7jqmwsfhh8jpz09h6" }
"""SeismicClaimWitness: check a seismic statement against the published catalogue.

Site reports, insurance submissions and permit letters contain sentences such as
"no earthquake of magnitude 5.0 or above occurred within 300 km of the site in
2025". That is a testable claim, and the catalogue that can test it is published
and free to read.

This contract fixes a site, a radius, a minimum magnitude, a date window and a
claimed number of events. It reads the published catalogue for that circle and
window, keeps only real earthquakes, deduplicates by event id, converts the
event time into a calendar day with integer arithmetic, and records how many
events the claim missed, the largest one, and when the first and last of them
happened.

The catalogue is not only earthquakes. Explosions and quarry blasts are published
in the same feed, so a count taken without the type filter is not a count of
earthquakes. That filter, and the fact that an empty reply is a real answer
rather than a failure, are the two things this contract is careful about.
"""

from genlayer import *
import json

ENDPOINT = (
    "https://earthquake.usgs.gov/fdsnws/event/1/query?format=geojson"
    "&latitude={lat}&longitude={lon}&maxradiuskm={radius}"
    "&minmagnitude={mag}&starttime={start}&endtime={end}&orderby=time-asc"
)
SOURCE_PREFIX = "usgs:fdsnws-event:earthquake:"
FIRST_DAY_YEAR = 1990
LAST_DAY_YEAR = 2100
MIN_MAGNITUDE_1E2 = 250
MAX_MAGNITUDE_1E2 = 999
MIN_RADIUS_KM = 1
MAX_RADIUS_KM = 500
MAX_SPAN_DAYS = 366
MAX_EVENT_ENTRIES = 8000
MS_PER_DAY = 86400000
DAYS_1970_TO_1990 = 7305


def _is_leap(year: int) -> bool:
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)


def _days_in_months(year: int) -> list:
    months = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    if _is_leap(year):
        months[1] = 29
    return months


def _is_day(value: str) -> bool:
    if len(value) != 10 or value[4] != "-" or value[7] != "-":
        return False
    if not (value[0:4] + value[5:7] + value[8:10]).isdigit():
        return False
    year = int(value[0:4])
    month = int(value[5:7])
    day = int(value[8:10])
    if year < FIRST_DAY_YEAR or year > LAST_DAY_YEAR or month < 1 or month > 12 or day < 1:
        return False
    months = _days_in_months(year)
    return day <= months[month - 1]


def _day_ordinal(value: str) -> int:
    """Days since 1990-01-01."""
    year = int(value[0:4])
    month = int(value[5:7])
    day = int(value[8:10])
    total = day - 1
    months = _days_in_months(year)
    index = 0
    while index < month - 1:
        total = total + months[index]
        index = index + 1
    while year > FIRST_DAY_YEAR:
        total = total + 365
        if _is_leap(year - 1):
            total = total + 1
        year = year - 1
    return total


def _from_ordinal(value: int) -> str:
    year = FIRST_DAY_YEAR
    remaining = value
    while True:
        length = 366 if _is_leap(year) else 365
        if remaining < length:
            break
        remaining = remaining - length
        year = year + 1
    months = _days_in_months(year)
    month = 1
    while remaining >= months[month - 1]:
        remaining = remaining - months[month - 1]
        month = month + 1
    day = remaining + 1
    return str(year) + "-" + ("0" + str(month))[-2:] + "-" + ("0" + str(day))[-2:]


def _day_from_millis(value: int) -> int:
    """Calendar day of an epoch millisecond instant, counted from 1990-01-01."""
    return value // MS_PER_DAY - DAYS_1970_TO_1990


def _degrees(value: int) -> str:
    """Turn millidegrees into the decimal degrees the catalogue expects."""
    sign = ""
    rest = value
    if rest < 0:
        sign = "-"
        rest = -rest
    whole = rest // 1000
    fraction = rest % 1000
    return sign + str(whole) + "." + ("0" + ("0" + str(fraction))[-3:])[-3:]


def _magnitude_text(value: int) -> str:
    """Turn hundredths of a magnitude into the decimal the catalogue expects."""
    whole = value // 100
    fraction = value % 100
    return str(whole) + "." + ("0" + str(fraction))[-2:]


def _alert_rank(value) -> int:
    """Order the published alert levels, so the strongest one can be kept."""
    if not isinstance(value, str):
        return 0
    if value == "red":
        return 4
    if value == "orange":
        return 3
    if value == "yellow":
        return 2
    if value == "green":
        return 1
    return 0


def _magnitude_1e2(value) -> int:
    """Read a published magnitude as hundredths, without ever building a float."""
    if value is None:
        return -1
    if not isinstance(value, str):
        return -1
    text = value.strip()
    if text == "":
        return -1
    sign = 1
    if text[0] == "-":
        sign = -1
        text = text[1:]
    dot = text.find(".")
    if dot < 0:
        whole = text
        fraction = ""
    else:
        whole = text[0:dot]
        fraction = text[dot + 1:]
    if not whole.isdigit():
        return -1
    if fraction != "" and not fraction.isdigit():
        return -1
    if len(fraction) > 3:
        fraction = fraction[0:3]
    while len(fraction) < 3:
        fraction = fraction + "0"
    hundredths = int(whole) * 100 + int(fraction[0:2])
    if int(fraction[2:3]) >= 5:
        hundredths = hundredths + 1
    return sign * hundredths


def _url(lat_mdeg: int, lon_mdeg: int, radius_km: int, min_magnitude_1e2: int, start_day: str, end_day: str) -> str:
    return (
        ENDPOINT.replace("{lat}", _degrees(lat_mdeg))
        .replace("{lon}", _degrees(lon_mdeg))
        .replace("{radius}", str(radius_km))
        .replace("{mag}", _magnitude_text(min_magnitude_1e2))
        .replace("{start}", start_day)
        .replace("{end}", end_day)
    )


def _claim(
    body: str,
    lat_mdeg: int,
    lon_mdeg: int,
    radius_km: int,
    min_magnitude_1e2: int,
    start_day: str,
    end_day: str,
    claimed_count: int,
) -> dict:
    """Read the catalogue and measure the claim against it."""
    try:
        data = json.loads(body, parse_float=str, parse_int=str)
    except Exception:
        raise gl.vm.UserError("the catalogue reply is not readable json")
    if not isinstance(data, dict):
        raise gl.vm.UserError("the catalogue reply is not an object")
    features = data.get("features")
    if not isinstance(features, list):
        raise gl.vm.UserError("the catalogue reply holds no feature list")
    if len(features) > MAX_EVENT_ENTRIES:
        raise gl.vm.UserError("the catalogue reply is larger than this contract reads")

    start_ordinal = _day_ordinal(start_day)
    end_ordinal = _day_ordinal(end_day)

    counted = 0
    unreviewed = 0
    tsunami_flagged = 0
    highest_alert = ""
    highest_alert_rank = 0
    other_type = 0
    missing_magnitude = 0
    missing_time = 0
    duplicates = 0
    below_magnitude = 0
    outside_window = 0
    seen = {}
    largest_magnitude_1e2 = 0
    largest_place = ""
    largest_day = ""
    largest_time = 0
    first_ordinal = -1
    last_ordinal = -1

    for feature in features:
        if not isinstance(feature, dict):
            raise gl.vm.UserError("the catalogue holds an entry that is not an object")
        properties = feature.get("properties")
        if not isinstance(properties, dict):
            raise gl.vm.UserError("the catalogue holds an entry without properties")

        event_id = feature.get("id")
        if isinstance(event_id, str) and event_id != "":
            if event_id in seen:
                duplicates = duplicates + 1
                continue
            seen[event_id] = 1

        if properties.get("type") != "earthquake":
            other_type = other_type + 1
            continue

        magnitude_1e2 = _magnitude_1e2(properties.get("mag"))
        if magnitude_1e2 < 0:
            missing_magnitude = missing_magnitude + 1
            continue
        if magnitude_1e2 < min_magnitude_1e2:
            below_magnitude = below_magnitude + 1
            continue

        time_text = properties.get("time")
        if not isinstance(time_text, str) or not time_text.isdigit():
            missing_time = missing_time + 1
            continue
        millis = int(time_text)
        event_ordinal = _day_from_millis(millis)
        if event_ordinal < start_ordinal or event_ordinal > end_ordinal:
            outside_window = outside_window + 1
            continue

        counted = counted + 1
        if properties.get("status") != "reviewed":
            unreviewed = unreviewed + 1
        tsunami_text = properties.get("tsunami")
        if isinstance(tsunami_text, str) and tsunami_text.isdigit():
            if int(tsunami_text) == 1:
                tsunami_flagged = tsunami_flagged + 1
        alert_text = properties.get("alert")
        if _alert_rank(alert_text) > highest_alert_rank:
            highest_alert_rank = _alert_rank(alert_text)
            highest_alert = alert_text
        if first_ordinal < 0 or event_ordinal < first_ordinal:
            first_ordinal = event_ordinal
        if event_ordinal > last_ordinal:
            last_ordinal = event_ordinal
        if magnitude_1e2 > largest_magnitude_1e2 or (
            magnitude_1e2 == largest_magnitude_1e2 and millis < largest_time
        ):
            largest_magnitude_1e2 = magnitude_1e2
            largest_time = millis
            largest_day = _from_ordinal(event_ordinal)
            place = properties.get("place")
            if isinstance(place, str):
                largest_place = place[0:120]
            else:
                largest_place = ""

    if counted == claimed_count:
        verdict = "HELD"
    elif counted > claimed_count:
        verdict = "UNDERSTATED"
    else:
        verdict = "OVERSTATED"

    return {
        "lat_mdeg": lat_mdeg,
        "lon_mdeg": lon_mdeg,
        "radius_km": radius_km,
        "min_magnitude_1e2": min_magnitude_1e2,
        "start_day": start_day,
        "end_day": end_day,
        "window_days": end_ordinal - start_ordinal + 1,
        "claimed_count": claimed_count,
        "counted": counted,
        "verdict": verdict,
        "largest_magnitude_1e2": largest_magnitude_1e2,
        "largest_place": largest_place,
        "largest_day": largest_day,
        "first_day": "" if first_ordinal < 0 else _from_ordinal(first_ordinal),
        "last_day": "" if last_ordinal < 0 else _from_ordinal(last_ordinal),
        "reply_events": len(features),
        "unreviewed": unreviewed,
        "tsunami_flagged": tsunami_flagged,
        "highest_alert": highest_alert,
        "dropped_other_type": other_type,
        "dropped_missing_magnitude": missing_magnitude,
        "dropped_missing_time": missing_time,
        "dropped_duplicate": duplicates,
        "dropped_below_magnitude": below_magnitude,
        "dropped_outside_window": outside_window,
    }


class SeismicClaimWitness(gl.Contract):
    next_id: u256
    records: TreeMap[str, str]
    order: DynArray[str]

    def __init__(self):
        self.next_id = u256(1)

    @gl.public.write
    def record(
        self,
        lat_mdeg: int,
        lon_mdeg: int,
        radius_km: u32,
        min_magnitude_1e2: u32,
        start_day: str,
        end_day: str,
        claimed_count: u32,
    ) -> str:
        if lat_mdeg < -90000 or lat_mdeg > 90000:
            raise gl.vm.UserError("lat_mdeg must be between -90000 and 90000 millidegrees")
        if lon_mdeg < -180000 or lon_mdeg > 180000:
            raise gl.vm.UserError("lon_mdeg must be between -180000 and 180000 millidegrees")
        radius = int(radius_km)
        if radius < MIN_RADIUS_KM or radius > MAX_RADIUS_KM:
            raise gl.vm.UserError("radius_km must be between 1 and 500")
        wanted_magnitude = int(min_magnitude_1e2)
        if wanted_magnitude < MIN_MAGNITUDE_1E2 or wanted_magnitude > MAX_MAGNITUDE_1E2:
            raise gl.vm.UserError("min_magnitude_1e2 must be between 250 and 999")
        if not _is_day(start_day):
            raise gl.vm.UserError("start_day must look like 2025-01-01")
        if not _is_day(end_day):
            raise gl.vm.UserError("end_day must look like 2025-12-31")
        start_ordinal = _day_ordinal(start_day)
        end_ordinal = _day_ordinal(end_day)
        if end_ordinal < start_ordinal:
            raise gl.vm.UserError("end_day must not be before start_day")
        if end_ordinal - start_ordinal + 1 > MAX_SPAN_DAYS:
            raise gl.vm.UserError("the window must not be longer than 366 days")

        claimed = int(claimed_count)
        if claimed > MAX_EVENT_ENTRIES:
            raise gl.vm.UserError("claimed_count is larger than this contract counts")

        record_key = (
            str(lat_mdeg) + "|" + str(lon_mdeg) + "|" + str(radius) + "|"
            + str(wanted_magnitude) + "|" + start_day + "|" + end_day + "|" + str(claimed)
        )
        if self.records.get(record_key, "") != "":
            raise gl.vm.UserError("this seismic question is already recorded")

        url = _url(lat_mdeg, lon_mdeg, radius, wanted_magnitude, start_day, end_day)
        source = (
            SOURCE_PREFIX + str(radius) + "km:mag"
            + _magnitude_text(wanted_magnitude) + ":" + start_day + ":" + end_day
        )

        def leader_fn() -> str:
            response = gl.nondet.web.get(url)
            if response.status != 200:
                raise gl.vm.UserError("the catalogue answered by status " + str(response.status))
            body = response.body.decode("utf-8", "replace")

            summary = _claim(
                body, lat_mdeg, lon_mdeg, radius, wanted_magnitude, start_day, end_day, claimed
            )
            summary["source"] = source

            return json.dumps(summary, sort_keys=True)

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

        result = json.loads(gl.vm.run_nondet(leader_fn, validator_fn))

        record_id = str(int(self.next_id))
        record = {"id": record_id, "record_key": record_key, "claim": result}
        self.records[record_key] = json.dumps(record, sort_keys=True)
        self.order.append(record_key)
        self.next_id = u256(int(self.next_id) + 1)
        return record_id

    @gl.public.view
    def get_record(self, record_id: str) -> str:
        index = record_id.strip()
        if not index.isdigit():
            return "{}"
        position = int(index) - 1
        if position < 0 or position >= len(self.order):
            return "{}"
        return self.records.get(self.order[position], "{}")

    @gl.public.view
    def count(self) -> u32:
        return len(self.order)

    @gl.public.view
    def get_key(self, position: int) -> str:
        if position < 0 or position >= len(self.order):
            return ""
        return self.order[position]
