import datetime
import json

CONTRACT = "contracts/seismic_claim_witness.py"
PATTERN = r".*earthquake\.usgs\.gov.*"


def millis(day, hour=3, minute=0):
    year = int(day[0:4])
    month = int(day[5:7])
    number = int(day[8:10])
    moment = datetime.datetime(year, month, number, hour, minute, tzinfo=datetime.timezone.utc)
    return int(moment.timestamp()) * 1000


def event(
    event_id,
    magnitude,
    day,
    kind="earthquake",
    place="somewhere quiet",
    status="reviewed",
    tsunami=0,
    alert=None,
    hour=3,
):
    return {
        "id": event_id,
        "type": "Feature",
        "properties": {
            "mag": magnitude,
            "time": millis(day, hour),
            "type": kind,
            "place": place,
            "status": status,
            "tsunami": tsunami,
            "alert": alert,
        },
        "geometry": {"type": "Point", "coordinates": [24.0, 38.0, 10.0]},
    }


def catalogue(*events):
    return json.dumps(
        {
            "type": "FeatureCollection",
            "metadata": {"count": len(events), "status": 200},
            "features": list(events),
        }
    )


def install(direct_vm, body, status=200, pattern=PATTERN):
    direct_vm.clear_mocks()
    direct_vm.mock_web(pattern, {"method": "GET", "status": status, "body": body})


def ask(
    direct_vm,
    direct_deploy,
    body,
    lat=38000,
    lon=24000,
    radius=300,
    magnitude=500,
    start="2025-01-01",
    end="2025-12-31",
    claimed=0,
):
    contract = direct_deploy(CONTRACT)
    install(direct_vm, body)
    return contract, contract.record(lat, lon, radius, magnitude, start, end, claimed)


GREECE = catalogue(
    event("us001", 5.2, "2025-02-10", place="10 km S of A"),
    event("us002", 6.1, "2025-05-22", place="66 km SE of B", alert="yellow"),
    event("us003", 5.0, "2025-09-08", place="C"),
    event("us004", 5.5, "2025-03-03", kind="quarry blast"),
    event("us005", None, "2025-04-04"),
    event("us001", 5.2, "2025-02-10", place="10 km S of A"),
)


def test_records_the_whole_claim(direct_vm, direct_deploy):
    contract, record_id = ask(direct_vm, direct_deploy, GREECE)
    assert record_id == "1"
    stored = json.loads(contract.get_record("1"))
    assert stored["record_key"] == "38000|24000|300|500|2025-01-01|2025-12-31|0"

    claim = stored["claim"]
    assert claim["lat_mdeg"] == 38000
    assert claim["lon_mdeg"] == 24000
    assert claim["radius_km"] == 300
    assert claim["min_magnitude_1e2"] == 500
    assert claim["start_day"] == "2025-01-01"
    assert claim["end_day"] == "2025-12-31"
    assert claim["window_days"] == 365
    assert claim["claimed_count"] == 0
    assert claim["counted"] == 3
    assert claim["verdict"] == "UNDERSTATED"
    assert claim["largest_magnitude_1e2"] == 610
    assert claim["largest_place"] == "66 km SE of B"
    assert claim["largest_day"] == "2025-05-22"
    assert claim["first_day"] == "2025-02-10"
    assert claim["last_day"] == "2025-09-08"
    assert claim["reply_events"] == 6
    assert claim["dropped_other_type"] == 1
    assert claim["dropped_missing_magnitude"] == 1
    assert claim["dropped_duplicate"] == 1
    assert claim["dropped_missing_time"] == 0
    assert claim["dropped_below_magnitude"] == 0
    assert claim["dropped_outside_window"] == 0
    assert claim["unreviewed"] == 0
    assert claim["tsunami_flagged"] == 0
    assert claim["highest_alert"] == "yellow"
    assert claim["source"] == "usgs:fdsnws-event:earthquake:300km:mag5.00:2025-01-01:2025-12-31"


def test_a_claim_that_matches_holds(direct_vm, direct_deploy):
    contract, _ = ask(direct_vm, direct_deploy, GREECE, claimed=3)
    claim = json.loads(contract.get_record("1"))["claim"]
    assert claim["counted"] == 3
    assert claim["verdict"] == "HELD"


def test_a_claim_above_the_catalogue_is_overstated(direct_vm, direct_deploy):
    contract, _ = ask(direct_vm, direct_deploy, GREECE, claimed=9)
    claim = json.loads(contract.get_record("1"))["claim"]
    assert claim["verdict"] == "OVERSTATED"


def test_a_claim_of_nothing_is_understated(direct_vm, direct_deploy):
    contract, _ = ask(direct_vm, direct_deploy, GREECE, claimed=0)
    claim = json.loads(contract.get_record("1"))["claim"]
    assert claim["counted"] == 3
    assert claim["verdict"] == "UNDERSTATED"


def test_explosions_are_not_earthquakes(direct_vm, direct_deploy):
    body = catalogue(
        event("nn001", 4.0, "2025-03-01"),
        event("nn002", 3.1, "2025-03-02", kind="mining explosion"),
        event("nn003", 2.9, "2025-03-03", kind="explosion"),
        event("nn004", 2.6, "2025-03-04", kind="quarry blast"),
    )
    contract, _ = ask(direct_vm, direct_deploy, body, magnitude=250, claimed=4)
    claim = json.loads(contract.get_record("1"))["claim"]
    assert claim["reply_events"] == 4
    assert claim["counted"] == 1
    assert claim["dropped_other_type"] == 3
    assert claim["verdict"] == "OVERSTATED"


def test_an_event_without_a_magnitude_is_dropped(direct_vm, direct_deploy):
    body = catalogue(event("a1", None, "2025-03-01"), event("a2", 5.0, "2025-03-02"))
    contract, _ = ask(direct_vm, direct_deploy, body, claimed=1)
    claim = json.loads(contract.get_record("1"))["claim"]
    assert claim["counted"] == 1
    assert claim["dropped_missing_magnitude"] == 1


def test_an_event_without_a_time_is_dropped(direct_vm, direct_deploy):
    broken = event("b1", 5.0, "2025-03-01")
    broken["properties"]["time"] = None
    body = catalogue(broken, event("b2", 5.0, "2025-03-02"))
    contract, _ = ask(direct_vm, direct_deploy, body, claimed=1)
    claim = json.loads(contract.get_record("1"))["claim"]
    assert claim["counted"] == 1
    assert claim["dropped_missing_time"] == 1


def test_an_event_below_the_threshold_is_dropped(direct_vm, direct_deploy):
    body = catalogue(event("c1", 4.9, "2025-03-01"), event("c2", 5.0, "2025-03-02"))
    contract, _ = ask(direct_vm, direct_deploy, body, claimed=1)
    claim = json.loads(contract.get_record("1"))["claim"]
    assert claim["counted"] == 1
    assert claim["dropped_below_magnitude"] == 1


def test_a_repeated_event_counts_once(direct_vm, direct_deploy):
    body = catalogue(
        event("dup", 5.0, "2025-03-01"),
        event("dup", 5.0, "2025-03-01"),
        event("dup", 5.0, "2025-03-01"),
    )
    contract, _ = ask(direct_vm, direct_deploy, body, claimed=1)
    claim = json.loads(contract.get_record("1"))["claim"]
    assert claim["counted"] == 1
    assert claim["dropped_duplicate"] == 2


def test_an_event_outside_the_window_is_dropped(direct_vm, direct_deploy):
    body = catalogue(
        event("w0", 5.0, "2024-12-31", hour=23),
        event("w1", 5.0, "2025-01-01", hour=0),
        event("w2", 5.0, "2025-12-31", hour=23),
        event("w3", 5.0, "2026-01-01", hour=0),
    )
    contract, _ = ask(direct_vm, direct_deploy, body, claimed=2)
    claim = json.loads(contract.get_record("1"))["claim"]
    assert claim["counted"] == 2
    assert claim["dropped_outside_window"] == 2
    assert claim["first_day"] == "2025-01-01"
    assert claim["last_day"] == "2025-12-31"
    assert claim["verdict"] == "HELD"


def test_an_empty_catalogue_is_a_real_answer(direct_vm, direct_deploy):
    contract, _ = ask(direct_vm, direct_deploy, catalogue(), claimed=0)
    claim = json.loads(contract.get_record("1"))["claim"]
    assert claim["reply_events"] == 0
    assert claim["counted"] == 0
    assert claim["verdict"] == "HELD"
    assert claim["largest_magnitude_1e2"] == 0
    assert claim["largest_place"] == ""
    assert claim["largest_day"] == ""
    assert claim["first_day"] == ""
    assert claim["last_day"] == ""
    assert claim["highest_alert"] == ""


def test_an_empty_catalogue_does_not_hold_a_claim_of_events(direct_vm, direct_deploy):
    contract, _ = ask(direct_vm, direct_deploy, catalogue(), claimed=4)
    claim = json.loads(contract.get_record("1"))["claim"]
    assert claim["verdict"] == "OVERSTATED"


def test_the_largest_event_is_the_biggest_one(direct_vm, direct_deploy):
    body = catalogue(
        event("l1", 3.0, "2025-02-01"),
        event("l2", 4.9, "2025-06-01"),
        event("l3", 4.1, "2025-08-01"),
    )
    contract, _ = ask(direct_vm, direct_deploy, body, magnitude=300, claimed=3)
    claim = json.loads(contract.get_record("1"))["claim"]
    assert claim["largest_magnitude_1e2"] == 490
    assert claim["largest_day"] == "2025-06-01"


def test_a_tie_goes_to_the_earlier_event(direct_vm, direct_deploy):
    body = catalogue(
        event("t1", 5.0, "2025-08-01", place="later place"),
        event("t2", 5.0, "2025-02-01", place="earlier place"),
    )
    contract, _ = ask(direct_vm, direct_deploy, body, claimed=2)
    claim = json.loads(contract.get_record("1"))["claim"]
    assert claim["largest_magnitude_1e2"] == 500
    assert claim["largest_day"] == "2025-02-01"
    assert claim["largest_place"] == "earlier place"


def test_the_place_is_cut_to_a_readable_length(direct_vm, direct_deploy):
    long_place = "x" * 200
    body = catalogue(event("p1", 5.0, "2025-05-05", place=long_place))
    contract, _ = ask(direct_vm, direct_deploy, body, claimed=1)
    claim = json.loads(contract.get_record("1"))["claim"]
    assert len(claim["largest_place"]) == 120


def test_the_unreviewed_ones_are_counted_but_kept(direct_vm, direct_deploy):
    body = catalogue(
        event("u1", 5.0, "2025-03-01", status="reviewed"),
        event("u2", 5.0, "2025-03-02", status="automatic"),
        event("u3", 5.0, "2025-03-03", status="automatic"),
    )
    contract, _ = ask(direct_vm, direct_deploy, body, claimed=3)
    claim = json.loads(contract.get_record("1"))["claim"]
    assert claim["counted"] == 3
    assert claim["unreviewed"] == 2
    assert claim["verdict"] == "HELD"


def test_the_tsunami_flag_is_counted(direct_vm, direct_deploy):
    body = catalogue(
        event("s1", 5.0, "2025-03-01", tsunami=1),
        event("s2", 5.0, "2025-03-02", tsunami=0),
        event("s3", 5.0, "2025-03-03", tsunami=1),
    )
    contract, _ = ask(direct_vm, direct_deploy, body, claimed=3)
    claim = json.loads(contract.get_record("1"))["claim"]
    assert claim["tsunami_flagged"] == 2


def test_the_strongest_alert_is_kept(direct_vm, direct_deploy):
    body = catalogue(
        event("g1", 5.0, "2025-03-01", alert="green"),
        event("g2", 5.0, "2025-03-02", alert="orange"),
        event("g3", 5.0, "2025-03-03", alert="yellow"),
    )
    contract, _ = ask(direct_vm, direct_deploy, body, claimed=3)
    claim = json.loads(contract.get_record("1"))["claim"]
    assert claim["highest_alert"] == "orange"


def test_a_dropped_event_does_not_lift_the_alert(direct_vm, direct_deploy):
    body = catalogue(
        event("g1", 5.0, "2025-03-01", alert="green"),
        event("g2", 5.0, "2025-03-02", kind="explosion", alert="red"),
    )
    contract, _ = ask(direct_vm, direct_deploy, body, claimed=1)
    claim = json.loads(contract.get_record("1"))["claim"]
    assert claim["highest_alert"] == "green"
    assert claim["dropped_other_type"] == 1


def test_the_request_uses_decimal_degrees(direct_vm, direct_deploy):
    contract = direct_deploy(CONTRACT)
    install(direct_vm, catalogue(), pattern=r".*latitude=63\.900&longitude=-22\.400.*minmagnitude=4\.50.*")
    contract.record(63900, -22400, 200, 450, "2025-01-01", "2025-12-31", 0)
    claim = json.loads(contract.get_record("1"))["claim"]
    assert claim["lat_mdeg"] == 63900
    assert claim["lon_mdeg"] == -22400


def test_a_reply_that_is_not_json_is_rejected(direct_vm, direct_deploy):
    contract = direct_deploy(CONTRACT)
    install(direct_vm, "<html>busy</html>")
    with direct_vm.expect_revert("not readable json"):
        contract.record(38000, 24000, 300, 500, "2025-01-01", "2025-12-31", 0)


def test_a_reply_that_is_not_an_object_is_rejected(direct_vm, direct_deploy):
    contract = direct_deploy(CONTRACT)
    install(direct_vm, "[]")
    with direct_vm.expect_revert("not an object"):
        contract.record(38000, 24000, 300, 500, "2025-01-01", "2025-12-31", 0)


def test_a_reply_without_a_feature_list_is_rejected(direct_vm, direct_deploy):
    contract = direct_deploy(CONTRACT)
    install(direct_vm, '{"type": "FeatureCollection", "metadata": {"count": 0}}')
    with direct_vm.expect_revert("no feature list"):
        contract.record(38000, 24000, 300, 500, "2025-01-01", "2025-12-31", 0)


def test_a_reply_that_is_too_long_is_rejected(direct_vm, direct_deploy):
    contract = direct_deploy(CONTRACT)
    many = [
        {"id": "m" + str(i), "properties": {"mag": 5.0, "time": millis("2025-03-01"), "type": "earthquake"}}
        for i in range(8001)
    ]
    install(direct_vm, json.dumps({"type": "FeatureCollection", "features": many}))
    with direct_vm.expect_revert("larger than this contract reads"):
        contract.record(38000, 24000, 300, 500, "2025-01-01", "2025-12-31", 0)


def test_an_error_status_is_rejected(direct_vm, direct_deploy):
    contract = direct_deploy(CONTRACT)
    install(direct_vm, "{}", status=503)
    with direct_vm.expect_revert("answered by status"):
        contract.record(38000, 24000, 300, 500, "2025-01-01", "2025-12-31", 0)


def test_the_site_is_bounded(direct_vm, direct_deploy):
    contract = direct_deploy(CONTRACT)
    install(direct_vm, catalogue())
    with direct_vm.expect_revert("lat_mdeg must be"):
        contract.record(90001, 24000, 300, 500, "2025-01-01", "2025-12-31", 0)
    with direct_vm.expect_revert("lon_mdeg must be"):
        contract.record(38000, -180001, 300, 500, "2025-01-01", "2025-12-31", 0)


def test_the_radius_is_bounded(direct_vm, direct_deploy):
    contract = direct_deploy(CONTRACT)
    install(direct_vm, catalogue())
    with direct_vm.expect_revert("radius_km must be"):
        contract.record(38000, 24000, 0, 500, "2025-01-01", "2025-12-31", 0)
    with direct_vm.expect_revert("radius_km must be"):
        contract.record(38000, 24000, 501, 500, "2025-01-01", "2025-12-31", 0)


def test_the_magnitude_is_bounded(direct_vm, direct_deploy):
    contract = direct_deploy(CONTRACT)
    install(direct_vm, catalogue())
    with direct_vm.expect_revert("min_magnitude_1e2 must be"):
        contract.record(38000, 24000, 300, 249, "2025-01-01", "2025-12-31", 0)
    with direct_vm.expect_revert("min_magnitude_1e2 must be"):
        contract.record(38000, 24000, 300, 1000, "2025-01-01", "2025-12-31", 0)


def test_the_window_is_checked(direct_vm, direct_deploy):
    contract = direct_deploy(CONTRACT)
    install(direct_vm, catalogue())
    with direct_vm.expect_revert("start_day must look like"):
        contract.record(38000, 24000, 300, 500, "01/01/2025", "2025-12-31", 0)
    with direct_vm.expect_revert("end_day must look like"):
        contract.record(38000, 24000, 300, 500, "2025-01-01", "2025-02-30", 0)
    with direct_vm.expect_revert("must not be before"):
        contract.record(38000, 24000, 300, 500, "2025-12-31", "2025-01-01", 0)
    with direct_vm.expect_revert("366 days"):
        contract.record(38000, 24000, 300, 500, "2025-01-01", "2026-01-02", 0)


def test_a_366_day_window_is_allowed(direct_vm, direct_deploy):
    contract, _ = ask(
        direct_vm, direct_deploy, catalogue(), start="2024-01-01", end="2024-12-31", claimed=0
    )
    claim = json.loads(contract.get_record("1"))["claim"]
    assert claim["window_days"] == 366
    assert claim["verdict"] == "HELD"


def test_a_leap_day_is_inside_a_leap_window(direct_vm, direct_deploy):
    body = catalogue(event("leap", 5.0, "2024-02-29"))
    contract, _ = ask(
        direct_vm, direct_deploy, body, start="2024-02-01", end="2024-03-01", claimed=1
    )
    claim = json.loads(contract.get_record("1"))["claim"]
    assert claim["counted"] == 1
    assert claim["largest_day"] == "2024-02-29"


def test_the_claimed_count_is_bounded(direct_vm, direct_deploy):
    contract = direct_deploy(CONTRACT)
    install(direct_vm, catalogue())
    with direct_vm.expect_revert("claimed_count is larger"):
        contract.record(38000, 24000, 300, 500, "2025-01-01", "2025-12-31", 8001)


def test_the_same_question_twice_is_rejected(direct_vm, direct_deploy):
    contract, _ = ask(direct_vm, direct_deploy, GREECE)
    with direct_vm.expect_revert("already recorded"):
        contract.record(38000, 24000, 300, 500, "2025-01-01", "2025-12-31", 0)


def test_a_second_claim_on_the_same_window_is_a_second_record(direct_vm, direct_deploy):
    contract, _ = ask(direct_vm, direct_deploy, GREECE)
    contract.record(38000, 24000, 300, 500, "2025-01-01", "2025-12-31", 3)
    first = json.loads(contract.get_record("1"))["claim"]
    second = json.loads(contract.get_record("2"))["claim"]
    assert first["verdict"] == "UNDERSTATED"
    assert second["verdict"] == "HELD"
    assert contract.count() == 2


def test_the_views_report_the_stored_order(direct_vm, direct_deploy):
    contract, _ = ask(direct_vm, direct_deploy, GREECE)
    assert contract.count() == 1
    assert contract.get_key(0) == "38000|24000|300|500|2025-01-01|2025-12-31|0"
    assert contract.get_key(1) == ""
    assert contract.get_key(-1) == ""
    assert contract.get_record("2") == "{}"
    assert contract.get_record("first") == "{}"
