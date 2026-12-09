import pandas as pd

from logpulse.online.incidents import blamed_service, group, readable


def alerts(rows):
    return pd.DataFrame([{"id": i, "detector": d, "ts": ts, "trace_id": t, "service": s,
                          "observed_template": tpl, "reason": r}
                         for i, (d, ts, t, s, tpl, r) in enumerate(rows, 1)])


def test_blame_downstream_error():
    assert blamed_service("orders", "Payment call timed out after <NUM> ms for order <NUM>") == "payment"
    assert blamed_service("orders", "Calling payment to charge order <NUM> amount <NUM>") == "orders"
    assert blamed_service("gateway", None) == "gateway"
    assert blamed_service("gateway", float("nan")) == "gateway"


def test_single_odd_request_is_only_a_suspect():
    a = alerts([("deeplog_full", 100.0, "t1", "inventory", "Restocked book to <NUM> units", "outside top-p set")])
    (inc,) = group(a, "deeplog_full")
    assert inc["status"] == "suspect" and not inc["confirmed"]


def test_three_requests_within_window_confirm():
    a = alerts([("deeplog_full", 100.0 + k, f"t{k}", "orders", "Calling payment to charge", "outside top-p set")
                for k in range(5)])
    (inc,) = group(a, "deeplog_full")
    assert inc["confirmed"] and inc["confirmed_ts"] == 102.0 and inc["n_traces"] == 5


def test_requests_too_far_apart_do_not_confirm_or_merge():
    a = alerts([("deeplog_full", 100.0 + 40 * k, f"t{k}", "inventory", "Restocked", "outside top-p set")
                for k in range(3)])
    incs = group(a, "deeplog_full")
    assert len(incs) == 3 and not any(i["confirmed"] for i in incs)


def test_never_seen_error_confirms_at_once():
    a = alerts([("deeplog_full", 50.0, "t1", "orders", "Payment service unreachable for order <NUM>: <*>",
                 "unseen error template")])
    (inc,) = group(a, "deeplog_full")
    assert inc["confirmed"] and inc["service"] == "payment"


def test_services_are_separate_incidents():
    rows = [("deeplog_full", 100.0 + k, f"p{k}", "orders", "Payment call timed out", "outside top-p set") for k in range(3)]
    rows += [("deeplog_full", 100.5 + k, f"o{k}", "orders", "Calling payment to charge", "outside top-p set") for k in range(3)]
    incs = group(alerts(rows), "deeplog_full")
    assert sorted(i["service"] for i in incs) == ["orders", "payment"]


def test_baseline_alert_confirms_alone():
    a = alerts([("B1_keyword", 10.0, "-", "orders", "Payment call timed out after 2004 ms", "keyword match")])
    (inc,) = group(a, "B1_keyword")
    assert inc["confirmed"]


def test_readable():
    assert readable("Calling inventory to reserve <NUM> x <*> for order <NUM>") == \
        "Calling inventory to reserve … x … for order …"


def test_verdict_side_effect_during_other_fault():
    import pandas as pd
    from logpulse.online.incidents import _verdict
    gt = pd.DataFrame([{"fault_id": "F2-1", "type": "F2_payment_down", "target_service": "payment",
                        "start_ts": 100.0, "end_ts": 160.0}])
    inc = {"alert_ids": [7], "alert_ts": [135.0], "confirmed_ts": 135.0, "start_ts": 110.0, "last_ts": 135.0}
    v = _verdict(inc, gt, {})
    assert not v["is_fault"] and "side effect" in v["label"] and "F2 on payment" in v["label"]
    v = _verdict({**inc, "confirmed_ts": 400.0}, gt, {})
    assert v["label"] == "no injected fault: false incident"
