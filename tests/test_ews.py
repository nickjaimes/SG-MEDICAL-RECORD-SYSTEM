from app.ews import compute, CODE


def panel(rr=16, spo2=98, sbp=120, pulse=75, temp=36.8):
    return {CODE["rr"]: rr, CODE["spo2"]: spo2, CODE["sbp"]: sbp,
            CODE["pulse"]: pulse, CODE["temp"]: temp}


def test_healthy_adult_scores_zero():
    r = compute(panel(), on_oxygen=False, spo2_scale=1)
    assert r.score == 0 and r.band == "low" and r.max_single == 0


def test_medium_band():
    r = compute(panel(rr=22, spo2=93, pulse=105), on_oxygen=False, spo2_scale=1)
    assert r.band == "medium" and 5 <= r.score <= 6


def test_single_parameter_three_is_low_medium():
    r = compute(panel(spo2=90), on_oxygen=False, spo2_scale=1)
    assert r.max_single == 3 and r.band in ("low-medium", "medium", "high")
    assert r.score == 3 and r.band == "low-medium"


def test_scale_2_target_range_scores_zero():
    r = compute(panel(spo2=90), on_oxygen=False, spo2_scale=2)
    assert r.components["spo2"] == 0


def test_supplemental_oxygen_adds_two():
    a = compute(panel(), on_oxygen=False, spo2_scale=1)
    b = compute(panel(), on_oxygen=True,  spo2_scale=1)
    assert b.score - a.score == 2


def test_missing_params_are_flagged():
    r = compute({CODE["rr"]: 16}, on_oxygen=False, spo2_scale=1)
    assert "spo2" in r.missing and "pulse" in r.missing
