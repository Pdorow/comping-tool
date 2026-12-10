"""Local web interface: facts mapping, job steps, and the local-only guards."""
import io
import json
import threading
import urllib.error
import urllib.request

import pytest
import yaml

from comping.web import server as web


def test_facts_round_trip_keeps_unknown_keys():
    existing = {"subject": {"characteristics": {"gla_sf": 1418, "lot_acres": 0.14},
                            "fact_notes": {"year_built": "owner-stated"}},
                "purpose_note": "keep me"}
    facts = {"gla_sf": "1,344", "beds": "2", "baths_full": "2", "bsmt_finished_sf": "600",
             "garage_stalls": "2", "garage_type": "attached", "attachment": "zero_lot_line",
             "year_built": "1996", "interior_seen": True, "target_condition": "C2",
             "mao": {"rehab_usd": "$48,000", "selling_cost_pct": "7"}}
    extra = web.facts_to_extra(facts, existing)
    ch = extra["subject"]["characteristics"]
    assert ch["gla_sf"] == 1344.0 and ch["beds"] == 2 and ch["lot_acres"] == 0.14
    assert ch["attachment"] == "zero_lot_line"
    assert extra["subject"]["fact_notes"] == {"year_built": "owner-stated"}
    assert extra["purpose_note"] == "keep me" and extra["interior_seen"] is True
    assert extra["mao"] == {"rehab_usd": 48000.0, "selling_cost_pct": 0.07}
    assert extra["rehab_scope"]["budget_usd"] == 48000.0
    back = web.extra_to_facts(extra)
    assert back["gla_sf"] == 1344.0 and back["mao"]["selling_cost_pct"] == 7.0
    # a blank field hands the fact back to the records
    cleared = web.facts_to_extra({**facts, "gla_sf": ""}, extra)
    assert "gla_sf" not in cleared["subject"]["characteristics"]


@pytest.mark.parametrize("facts", [{"beds": "two"}, {"gla_sf": "-5"}, {"condition": "C9"},
                                   {"attachment": "castle"}])
def test_bad_facts_are_refused(facts):
    with pytest.raises(web.BadRequest):
        web.facts_to_extra(facts)


class FakeProc:
    def __init__(self, out="", err="", code=0):
        self.stdout, self.stderr, self._code = io.StringIO(out), io.StringIO(err), code

    def wait(self):
        return self._code

    def terminate(self):
        pass


def _app(tmp_path, results):
    calls = []

    def spawn(argv, **kw):
        calls.append(argv)
        return results[len(calls) - 1]
    app = web.App(tmp_path / "deals", tmp_path / "data", cwd=tmp_path, spawn=spawn)
    return app, calls


def _wait(job):
    for _ in range(200):
        if job.state != "running":
            return
        threading.Event().wait(0.02)
    raise AssertionError("job did not finish")


def test_new_house_runs_capture_rebuild_run(tmp_path):
    run_out = json.dumps({"run_id": "abc123", "status": "needs_human",
                          "escalation_reasons": ["R1 too few comps"]})
    app, calls = _app(tmp_path, [FakeProc("searching\n"), FakeProc("assessor ok\n"),
                                 FakeProc(run_out)])
    slug = app.create({"address": "437 Patricia St, Elkhorn, WI", "premise": "arv",
                       "facts": {"target_condition": "C2", "beds": 2}})["slug"]
    assert slug == "437-patricia-st-elkhorn-wi"
    job = app.jobs[slug]
    _wait(job)
    assert job.state == "done" and job.run_id == "abc123"
    assert [c[3:5] for c in calls] == [["capture", "deal"], ["capture", "rebuild"],
                                      ["run", str(tmp_path / "deals" / slug / "deal.json")]]
    assert "--address" in calls[0] and "437 Patricia St, Elkhorn, WI" in calls[0]
    d = tmp_path / "deals" / slug
    assert yaml.safe_load((d / "extra.yaml").read_text())["target_condition"] == "C2"
    assert json.loads((d / "ui.json").read_text())["last_run_id"] == "abc123"
    assert any("needs a person" in ln for ln in job.log)


def test_existing_capture_skips_propstream_and_failure_is_reported(tmp_path):
    app, calls = _app(tmp_path, [FakeProc("rebuild stopped: assessor blocked\n", code=3)])
    d = tmp_path / "deals" / "1-main-st-madison-wi"
    d.mkdir(parents=True)
    (d / "capture.json").write_text("{}")
    (d / "deal.json").write_text(json.dumps({"subject": {"address": "1 Main St, Madison, WI"},
                                             "premise": "as_is"}))
    app.rerun("1-main-st-madison-wi", {"premise": "as_is", "facts": {}})
    job = app.jobs["1-main-st-madison-wi"]
    _wait(job)
    assert len(calls) == 1 and calls[0][3:5] == ["capture", "rebuild"]
    assert job.state == "failed" and "assessor blocked" in job.error


def test_arv_needs_target_condition_and_slugs_are_checked(tmp_path):
    app, _ = _app(tmp_path, [])
    with pytest.raises(web.BadRequest):
        app.create({"address": "9 Oak St, Elkhorn, WI", "premise": "arv", "facts": {}})
    with pytest.raises(web.BadRequest):
        app.create({"address": "nowhere", "premise": "as_is", "facts": {}})
    with pytest.raises(web.BadRequest):
        app.get_deal("../../etc")


def test_server_is_local_only_and_needs_the_token(tmp_path):
    app, _ = _app(tmp_path, [])
    srv = web.make_server(app, 0)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        assert srv.server_address[0] == "127.0.0.1"
        base = f"http://127.0.0.1:{port}"
        assert json.load(urllib.request.urlopen(base + "/api/state"))["deals"] == []
        assert app.token in urllib.request.urlopen(base + "/").read().decode()

        def call(path, headers, data=None):
            req = urllib.request.Request(base + path, data=data, headers=headers)
            try:
                return urllib.request.urlopen(req).status
            except urllib.error.HTTPError as e:
                return e.code
        assert call("/api/state", {"Host": "evil.example"}) == 403      # DNS rebinding
        body = json.dumps({"address": "9 Oak St, Elkhorn, WI", "premise": "as_is"}).encode()
        assert call("/api/deals", {"Content-Type": "application/json"}, body) == 403
        assert call("/api/deals", {"X-Comping-Token": "wrong"}, body) == 403
        assert call("/static/../server.py", {}) == 404
        assert not (tmp_path / "deals").exists()
    finally:
        srv.shutdown()
        srv.server_close()


PAUL_STYLE = {   # the shape of a real extra.yaml: subject-level condition keys, post_rehab copy
    "interior_seen": True,
    "subject": {"characteristics": {"gla_sf": 1344, "beds": 2, "attachment": "zero_lot_line"},
                "fact_notes": {"gla_sf": "owner"},
                "post_rehab": {"gla_sf": 1344, "beds": 2, "attachment": "zero_lot_line"},
                "target_condition": "C2",
                "rehab_scope": {"items": ["remodel"], "budget_usd": None}},
}


def test_form_reads_subject_level_target_condition():
    f = web.extra_to_facts(PAUL_STYLE)
    assert f["target_condition"] == "C2" and f["gla_sf"] == 1344


def test_save_moves_condition_up_and_keeps_post_rehab_in_step():
    f = web.extra_to_facts(PAUL_STYLE)
    f["gla_sf"] = 1400
    out = web.facts_to_extra(f, PAUL_STYLE)
    s = out["subject"]
    assert out["target_condition"] == "C2" and "target_condition" not in s
    assert s["characteristics"]["gla_sf"] == 1400 and s["post_rehab"]["gla_sf"] == 1400
    assert s["post_rehab"]["beds"] == 2 and s["fact_notes"] == {"gla_sf": "owner"}
    assert s["rehab_scope"]["items"] == ["remodel"]
    # a post_rehab value that differs on purpose is left alone
    x = dict(PAUL_STYLE, subject=dict(PAUL_STYLE["subject"], post_rehab={"gla_sf": 1600}))
    assert web.facts_to_extra(f, x)["subject"]["post_rehab"]["gla_sf"] == 1600


# ---------------------------------------------------------------- needs

def test_needs_turn_a_stopped_run_into_questions():
    from comping.web.needs import build_needs
    out = {"status": "needs_human", "escalation_reasons": [
        "subject gate: subject finished basement sf, garage stalls unknown for the as_is "
        "premise (every grid line needs the subject's value)"], "candidates": []}
    needs = build_needs(out, {}, {}, has_capture=True, premise="as_is")
    assert [(n["kind"], n["field"]) for n in needs] == [("fact", "bsmt_finished_sf"),
                                                     ("fact", "garage_stalls")]
    assert build_needs(None, {}, {}, has_capture=False, premise="as_is") == [{"kind": "pull"}]
    assert build_needs(None, {}, {}, has_capture=True, premise="as_is") == [{"kind": "run"}]
    assert build_needs({"status": "complete"}, {}, {}, has_capture=True, premise="arv") == []


def test_needs_ask_for_ratings_and_offer_the_supported_condition():
    from comping.web.needs import build_needs
    cands = [{"comp_id": f"c{i}", "address": f"{i} Oak St, Elkhorn, WI", "status": "rejected",
              "reason": "condition from the assessor prior only: cannot be an ARV comp"}
             for i in range(6)]
    cands.append({"comp_id": "x", "address": "418 E 3rd Ave, Elkhorn, WI", "status": "support_only",
                  "reason": "condition C3 differs from the subject's C2 and there is no "
                            "supported rate for cond:C3->C2"})
    out = {"status": "needs_human", "candidates": cands, "escalation_reasons": [
        "R1 only 0 comp(s) survive screening for the arv premise (need 3 verified closed comps)"]}
    ratings = {"c0": {"rating": {"kind": "owner", "condition": "C3"}},
               "c1": {"guess": "C4", "guess_source": "assessor card"}}
    needs = build_needs(out, {}, ratings, has_capture=True, premise="arv")
    assert needs[0]["kind"] == "lower_target" and needs[0]["to"] == "C3" and needs[0]["from"] == "C2"
    rate = [n for n in needs if n["kind"] == "rate"]
    assert [n["comp_id"] for n in rate] == ["c1", "c2", "c3", "c4"]      # c0 is already the owner's
    assert rate[0]["guess"] == "C4" and rate[0]["address"] == "1 Oak St"
    assert needs[-1]["kind"] == "wider"
    assert needs[-2]["kind"] == "text" and "1 more" in needs[-2]["text"]
    assert not any(n.get("raw") for n in needs)       # the R1 line is covered by the questions


def test_resolve_saves_answers_then_runs_once(tmp_path):
    run_out = json.dumps({"run_id": "r2", "status": "complete", "escalation_reasons": []})
    app, calls = _app(tmp_path, [FakeProc("assessor ok\n"), FakeProc(run_out)])
    d = tmp_path / "deals" / "22-stop-st-elkhorn-wi"
    d.mkdir(parents=True)
    (d / "capture.json").write_text("{}")
    (d / "deal.json").write_text(json.dumps({"subject": {"address": "22 Stop St, Elkhorn, WI"},
                                             "premise": "as_is", "candidates": []}))
    (d / "extra.yaml").write_text(yaml.safe_dump({"subject": {"characteristics": {"beds": 3}},
                                                  "condition": "C4"}))
    with pytest.raises(web.BadRequest):
        app.resolve("22-stop-st-elkhorn-wi", {"facts": {}, "ratings": []})
    with pytest.raises(web.BadRequest):
        app.resolve("22-stop-st-elkhorn-wi", {"ratings": [{"comp_id": "nope", "condition": "C3"}]})
    app.resolve("22-stop-st-elkhorn-wi", {"facts": {"bsmt_finished_sf": "0", "garage_stalls": "2",
                                                    "owner_name": "ignored"}})
    job = app.jobs["22-stop-st-elkhorn-wi"]
    _wait(job)
    assert job.state == "done" and [c[3:5] for c in calls][0] == ["capture", "rebuild"]
    extra = yaml.safe_load((d / "extra.yaml").read_text())
    ch = extra["subject"]["characteristics"]
    assert ch == {"beds": 3, "bsmt_finished_sf": 0.0, "garage_stalls": 2}
    assert extra["condition"] == "C4" and "owner_name" not in extra


def test_after_repair_plan_is_saved_as_the_scope():
    extra = web.facts_to_extra({"target_condition": "C3", "scope_notes": " new kitchen,  two baths "})
    assert extra["rehab_scope"] == {"notes": "new kitchen, two baths"}
    assert web.extra_to_facts(extra)["scope_notes"] == "new kitchen, two baths"
    assert "rehab_scope" not in web.facts_to_extra({"scope_notes": ""}, extra)


def test_rating_questions_put_same_type_and_nearest_sales_first():
    from comping.web.needs import build_needs
    prior = "condition from the assessor prior only (no listing evidence): support only for ARV"
    cand = lambda cid, att, mi, price=300000: {  # noqa: E731
        "comp_id": cid, "address": f"{cid} St, Elkhorn, WI", "distance_mi": mi,
        "closing_date": "2025-06-18", "sale_price": price,
        "characteristics": {"attachment": att}}
    deal = {"subject": {"characteristics": {"attachment": "zero_lot_line"}},
            "candidates": [cand("far-detached", "detached", 0.05), cand("far-twin", "zero_lot_line", 0.4),
                           cand("near-twin", "zero_lot_line", 0.11, 307000)]}
    out = {"status": "needs_human",
           "escalation_reasons": ["R1 only 0 comp(s) survive screening for the arv premise"],
           "candidates": [{"comp_id": c["comp_id"], "address": c["address"], "reason": prior}
                          for c in deal["candidates"]]}
    needs = build_needs(out, deal, {}, has_capture=True, premise="arv")
    assert [n["comp_id"] for n in needs if n["kind"] == "rate"] == ["near-twin", "far-twin",
                                                                   "far-detached"]
    first = next(n for n in needs if n["kind"] == "rate")
    assert first["sale"] == "Twin home, 0.11 mi away, sold Jun 2025 for $307,000"


def test_needs_ask_for_todays_condition_alongside_a_missing_fact():
    from comping.web.needs import build_needs
    out = {"status": "needs_human", "escalation_reasons": [
        "subject gate: subject finished basement sf unknown for the as_is premise "
        "(every grid line needs the subject's value)"], "candidates": []}
    needs = build_needs(out, {"subject": {"condition": None}}, {}, has_capture=True,
                        premise="as_is")
    assert [n["kind"] for n in needs] == ["fact", "condition_now"]
    known = build_needs(out, {"subject": {"condition": "C4"}}, {}, has_capture=True,
                        premise="as_is")
    assert [n["kind"] for n in known] == ["fact"]


def test_condition_asked_even_when_nobody_has_been_inside():
    """866 Steven St: interior_seen false, no condition range; the run still
    stops on today's condition, so ask it with the basement question."""
    from comping.web.needs import build_needs
    out = {"status": "needs_human", "escalation_reasons": [
        "subject gate: subject finished basement sf unknown for the as_is premise"],
        "candidates": []}
    deal = {"interior_seen": False, "subject": {"condition": None}}
    assert [n["kind"] for n in build_needs(out, deal, {}, has_capture=True, premise="as_is")] \
        == ["fact", "condition_now"]


def test_no_usable_comps_is_explained_by_counts():
    """866 Steven St on real data: nothing to answer, so say why the sales failed."""
    from comping.web.needs import build_needs
    gap = "data gap: comp bsmt_finish unknown"
    cands = ([{"comp_id": f"a{i}", "status": "support_only", "reason":
               f"R5 GLA 2128 sf is outside +/-25% of the subject's 1232 sf; {gap}"} for i in range(7)]
             + [{"comp_id": f"b{i}", "status": "support_only", "reason": gap} for i in range(4)]
             + [{"comp_id": "c", "status": "rejected", "reason": "R2 multi-parcel sale"}])
    out = {"status": "needs_human", "candidates": cands, "escalation_reasons": [
        "R1 only 0 comp(s) survive screening for the as_is premise (need 3 verified closed "
        "comps <= 12 months); widen the search or review the support-only list"]}
    needs = build_needs(out, {"subject": {"condition": "C4"}}, {}, has_capture=True,
                        premise="as_is")
    assert len(needs) == 2 and needs[0]["kind"] == "text" and "raw" not in needs[0]
    assert needs[1] == {"kind": "wider"}          # one button: search wider on PropStream
    t = needs[0]["text"]
    assert t.startswith("None of the 12 nearby sales it found could be used as a comp: "
                        "11 have no finished-basement size on record, 7 are too different in size "
                        "and 1 was not a normal market sale.")


def test_lookup_time_expectation_in_plain_words():
    assert web.expect_lookups({"new": 0, "low_s": 5, "high_s": 15}) == "A few seconds, already saved"
    # 866 Steven St against the real cache: 176 new portal lookups, 2 paced pages each
    assert web.expect_lookups({"new": 176, "low_s": 1061, "high_s": 1775}) == \
        "About 18 to 30 minutes for 176 properties not looked up before"
    assert web.expect_lookups({"new": 1, "low_s": 11, "high_s": 25}) == \
        "Under a minute for 1 property not looked up before"


def test_running_step_carries_expectation_and_elapsed(tmp_path):
    gate = threading.Event()

    class Slow(FakeProc):
        def wait(self):
            gate.wait(5)
            return 0
    run_out = json.dumps({"run_id": "r1", "status": "complete"})
    app, calls = _app(tmp_path, [Slow(""), FakeProc(run_out)])
    d = tmp_path / "deals" / "1-main-st-madison-wi"
    d.mkdir(parents=True)
    (d / "capture.json").write_text("{}")
    (d / "deal.json").write_text(json.dumps({"subject": {"address": "1 Main St, Madison, WI"}}))
    app.rerun("1-main-st-madison-wi", {"premise": "as_is", "facts": {}})
    job = app.jobs["1-main-st-madison-wi"]
    for _ in range(100):
        if job.to_dict()["steps"][0].get("expect"):
            break
        threading.Event().wait(0.02)
    st = job.to_dict()["steps"]
    assert st[0]["state"] == "running" and st[0]["expect"] and st[0]["elapsed"] is not None
    assert st[1]["expect"] is None
    gate.set()
    _wait(job)
    st = job.to_dict()["steps"]
    assert st[1]["expect"] == "A few seconds"
    assert [s["state"] for s in st] == ["done", "done", "skipped", "skipped"]


# --- printable comp report ---------------------------------------------------

def _report_inputs():
    comp = {"comp_id": "c01", "address": "101 Test St, Testville, WI", "sale_price": 214800,
            "contract_date": "2026-04-01", "distance_mi": 0.3, "condition": "C3",
            "adjusted": 222067, "net": 7267, "gross_pct": 0.034, "weight": 1.0,
            "weight_reason": None,
            "lines": [{"line": "time", "amount": 2600, "note": "0.61%/mo x 2.00 mo"},
                      {"line": "gla", "amount": 4667, "note": "+50 sf @ 93.3333"}]}
    out = {"run_id": "abcdef123456", "premise": "as_is", "effective_date": "2026-06-01",
           "market_as_is": {"point": 222000, "low": 218961, "high": 226459, "grade": "B",
                            "n_comps": 1, "comps": [comp]},
           "rates_used": [{"line": "gla", "unit": "usd_per_sf", "value": 93.33, "n": 396,
                           "used": True}],
           "candidates": [{"comp_id": "c01", "address": "101 Test St", "status": "used"},
                          {"comp_id": "c13", "address": "113 Test St", "status": "rejected",
                           "reason": "quit claim deed"}]}
    payload = {"slug": "x", "address": "437 Sample St, Testville, WI", "premise": "as_is",
               "facts": {"gla_sf": 1500, "condition": "C3"},
               "subject": {"characteristics": {"gla_sf": 1500, "beds": 3}, "condition": "C3"},
               "run": out, "plain": {"candidates": {"c13": {"text": "A quit claim deed."}}}}
    deal = {"candidates": [{"comp_id": "c01", "seller_name": "Jane Privateowner",
                            "remarks": "Seller: Jane Privateowner, motivated",
                            "characteristics": {"gla_sf": 1450, "beds": 3}}]}
    return payload, deal


def test_report_shows_value_comps_adjustments_and_left_out_sales():
    from comping.web.report import render_report
    page = render_report(*_report_inputs())
    for want in ("437 Sample St", "$222,000", "$219,000", "$226,000", "Good confidence",
                 "101 Test St", "$214,800", "1,450 sq ft", "+$2,600", "+$4,667", "$222,067",
                 "0.61% a month × 2.00 months", "at $93.33", "$93 a sq ft",
                 "113 Test St", "A quit claim deed.",
                 "This is a comp analysis, not an appraisal."):
        assert want in page, want
    assert "Privateowner" not in page and "motivated" not in page     # no owner names, no remarks
    assert page.lower().count("appraisal") == 1
    assert "Year built" not in page                                   # unknown for everyone


def test_report_without_a_value_says_why_and_many_notes_collapse():
    from comping.web.report import _collapse, render_report
    payload, deal = _report_inputs()
    payload["run"] = {"run_id": "r", "premise": "as_is", "escalation_reasons": ["x"],
                      "candidates": []}
    page = render_report(payload, deal)
    assert "No value yet" in page and "Comps and adjustments" not in page
    assert _collapse(["1 A St: same", "2 B St: same", "3 C St: same", "other", "other"]) == [
        "3 sales: same", "other"]


def test_report_route_is_local_only(tmp_path):
    app, _ = _app(tmp_path, [])
    srv = web.make_server(app, 0)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        def call(path, headers):
            req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers=headers)
            try:
                return urllib.request.urlopen(req).status
            except urllib.error.HTTPError as e:
                return e.code
        assert call("/report/no-such-house", {}) == 400
        assert call("/report/no-such-house", {"Host": "evil.example"}) == 403
    finally:
        srv.shutdown()
        srv.server_close()


def test_report_reads_as_a_paper_document():
    """Found on the 437 Patricia St copy: the confidence sentence was missing, the
    provisional flag named nobody and repeated in the notes, and the interface's
    button instructions and 'your' wording were printed."""
    from comping.web.report import for_paper, render_report
    payload, deal = _report_inputs()
    c = payload["run"]["market_as_is"]["comps"][0]
    c["rating_status"] = "listing_text"
    payload["run"]["provisional"] = {"reason": "x"}
    payload["plain"].update({
        "confidence": {"text": "Good because 101 Test St is rated only from its listing. "
                               "Rating 101 Test St yourself would raise it."},
        "notes": [{"text": "Provisional: check the comp conditions before relying on the value."},
                  {"text": "Using your size of 1,344; the public record says 1,418."},
                  {"text": "Your numbers are used for size, rehab scope and year built; the rest "
                           "come from public records."}]})
    page = render_report(payload, deal)
    assert "Confirming the condition of 101 Test St would raise it." in page
    assert "101 Test St was rated from its listing description" in page
    assert "Provisional: check" not in page
    assert "Using the owner&#x27;s size of 1,344" in page
    assert "The owner supplied: size and year built." in page
    assert "your" not in page.lower().replace("yours", "")
    assert for_paper("This house's finished basement is not known. Fill it in under House "
                     "facts.") == "This house's finished basement is not known."
    assert for_paper("401 E Emily Ave has no condition rating. Use Set condition next to it "
                     "below if you know how it looked when sold.") == \
        "401 E Emily Ave has no condition rating."


def test_report_grid_wording_is_plain():
    from comping.web.report import _rate_text, render_report
    payload, deal = _report_inputs()
    c = payload["run"]["market_as_is"]["comps"][0]
    c["contract_date_estimated"] = True
    page = render_report(payload, deal)
    assert "(estimated)" in page and "(est.)" not in page
    assert "3.4% of price" in page and "gross" not in page
    assert "× 2.00 months); Size: +$4,667 (+50 sq ft at $93.33)." in page
    assert _rate_text({"unit": "pct_per_month", "value": 0.0}) == "Flat, no measurable change"
    assert _rate_text({"unit": "pct_per_month", "value": 0.61}) == "0.61% a month"


def test_report_names_condition_steps_in_words_and_escapes_once():
    from comping.web.report import render_report
    payload, deal = _report_inputs()
    c = payload["run"]["market_as_is"]["comps"][0]
    c["lines"].append({"line": "condition", "amount": 21525, "note": "C3 -> C2"})
    page = render_report(payload, deal)
    assert "Updated, move-in ready to fully remodeled" in page
    assert "-&gt;" not in page and "&amp;gt;" not in page and "C3 -> C2" not in page


def test_report_names_built_in_finish_steps_plainly():
    from comping.web.report import render_report
    payload, deal = _report_inputs()
    payload["run"]["rates_used"].append({"line": "cond:C3->C2", "unit": "pct", "value": 7.0,
                                         "source": "default", "is_fallback": True, "used": True})
    page = render_report(payload, deal)
    assert "Finish level, Updated, move-in ready to fully remodeled" in page
    assert "7% of price" in page and "Typical figure, not measured here" in page
    assert "% pct" not in page


def test_report_feature_subtitle_admits_typical_figures():
    from comping.web.report import render_report
    payload, deal = _report_inputs()
    page = render_report(payload, deal)
    assert "own recent sales.<" in page and "typical figures" not in page
    payload["run"]["rates_used"].append({"line": "cond:C3->C2", "unit": "pct", "value": 7.0,
                                         "source": "default", "used": True})
    page = render_report(payload, deal)
    assert "the rest are typical figures" in page


def test_report_basement_line_in_words():
    from comping.web.report import render_report
    payload, deal = _report_inputs()
    c = payload["run"]["market_as_is"]["comps"][0]
    c["lines"].append({"line": "bsmt_finish", "amount": 13074, "note": "+600 finished bsmt sf @ 21.7906"})
    payload["run"]["rates_used"].append({"line": "bsmt_finish", "unit": "usd_per_sf", "value": 21.79,
                                         "source": "default", "used": True})
    page = render_report(payload, deal)
    assert "+600 finished basement sq ft at $21.79" in page and "bsmt" not in page
    assert "Typical figure, not measured here" in page


def test_photo_key_is_saved_privately_and_never_returned(tmp_path, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    app, _ = _app(tmp_path, [])
    assert app.state()["photo_rating"] is False
    with pytest.raises(web.BadRequest):
        app.set_key({"key": "hello"})
    key = "sk-ant-" + "a1B2" * 10
    out = app.set_key({"key": key})
    assert out == {"photo_rating": True} and key not in json.dumps(app.state())
    f = app.data_dir / "photo-rating.key"
    assert f.read_text().strip() == key and (f.stat().st_mode & 0o777) == 0o600
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    app2 = web.App(app.deals_dir, app.data_dir)          # a later launch picks it up
    assert app2.state()["photo_rating"] is True
    monkeypatch.delenv("ANTHROPIC_API_KEY")


def test_evidence_label_replaces_the_letter_grade_everywhere():
    from comping.compute.confidence import summary
    from comping.web.plain import plain_run
    from comping.web.report import render_report
    ev = {"doubt": 7, "label": "Low",
          "points": [[3, "2 comps"], [2, "60% of the weight on comps whose condition is weakly known"],
                     [2, "3 built-in typical figure(s) used instead of local rates"]]}
    sm = summary(ev)
    assert sm["label"] == "Low" and "20% or more" in sm["line"]
    assert sm["why"].startswith("Main doubts: only 2 comps qualified")
    assert "typical figures" in sm["why"]
    assert summary({"doubt": 0, "label": "High", "points": []})["why"] == \
        "Close, recent comps that agree."
    payload, deal = _report_inputs()
    out = payload["run"]
    out["market_as_is"].update(label="Low", evidence=ev)
    out["flags"] = ["confidence Low (7 points of doubt: 2 comps)", "R16 confidence D: no offer"]
    p = plain_run(out)
    assert p["confidence"]["label"] == "Low" and p["confidence"]["text"] == sm["why"]
    assert not any(f["detail"].startswith("confidence Low") for f in p["flags"])
    payload["plain"] = dict(payload["plain"], **p)
    page = render_report(payload, deal)
    assert "Low confidence" in page and "Good confidence" not in page
    assert "20% or more" in page


def test_what_would_move_it_from_one_fact_reruns():
    from comping.compute.position import lean, signals, what_ifs
    comps = [{"comp_id": f"c{i}", "address": f"{100 + i} Test St, X, WI", "adjusted": a,
              "weight": w, "condition": "C4", "rating_status": rs,
              "condition_confidence": cc, "distance_mi": 0.3 * i, "months": 3}
             for i, (a, w, rs, cc) in enumerate([(280000, 0.5, "auto", "photos"),
                                                 (300000, 0.3, "listing_text", "inferred_weak"),
                                                 (340000, 0.2, "auto", "photos")])]
    out = {"premise": "as_is", "run_id": "r1",
           "market_as_is": {"point": 300000, "comps": comps},
           "sanity": [{"name": "estimate", "implied": 270000, "gap_pct": 11.1,
                       "text": "x"}]}
    deal = {"subject": {"condition": "C4", "condition_confidence": "inferred_weak",
                        "characteristics": {}},
            "candidates": [{"comp_id": c["comp_id"]} for c in comps],
            "subject_fact_sources": {"bsmt_finished_sf": "assessor (0); the assessor shows "
                                     "no finished basement, but the MLS total is 900 sq ft over"}}
    sig = signals(out, deal["subject_fact_sources"])
    assert {s["key"] for s in sig} >= {"estimate", "basement_conflict"}
    assert lean(sig)["lean"] is None                       # no signal is voiced (back-test)
    assert lean(sig, ("estimate",))["lean"] == "low"

    seen = []

    def fake_run(d, store, rate=True):
        assert rate is False
        seen.append(d)
        v = 300000
        s = d["subject"]
        v += {"C3": 20000, "C5": -25000}.get(s["condition"], 0)
        v += 15000 if s["characteristics"].get("bsmt_finished_sf") else 0
        ids = {c["comp_id"] for c in d["candidates"]}
        v += -12000 if "c2" not in ids else 0               # without the highest comp
        v += 9000 if "c0" not in ids else 0                 # without the lowest comp
        h = store.get_human_rating("c1")
        if h:
            v += -8000 if h["rating"]["condition_rating"] == "C3" else 6000
        store.save_run({"x": 1})                            # never reaches the store
        return {"premise": "as_is", "market_as_is": {"point": v}}

    class St:
        def get_human_rating(self, cid): return None
        def save_run(self, r): raise AssertionError("wrote to the store")
    w = what_ifs(deal, out, St(), run=fake_run)
    assert w["base"] == 300000
    low = [x["text"] for x in w["lower"]]
    high = [x["text"] for x in w["higher"]]
    assert low[0].startswith("If the house is in need of major work") and "$275k" in low[0]
    assert any(t.startswith("Without 102 Test St, the highest comp") for t in low)
    assert any("101 Test St, whose condition is guessed, was one step better" in t for t in low)
    assert any("really is finished (about 900 sq ft" in t and "$315k" in t for t in high)
    assert [abs(x["delta"]) for x in w["lower"]] == sorted((abs(x["delta"]) for x in w["lower"]),
                                                          reverse=True)
    assert all(x["delta"] < 0 for x in w["lower"]) and all(x["delta"] > 0 for x in w["higher"])
    assert len(w["lower"]) <= 4 and len(w["higher"]) <= 4


def test_report_shows_what_would_move_it():
    from comping.web.report import render_report
    payload, deal = _report_inputs()
    payload["position"] = {"lower": [{"text": "Without 101 Test St, the highest comp: about $210k."}],
                           "higher": []}
    page = render_report(payload, deal)
    assert "What would move it" in page and "What would put it lower" in page
    assert "What would put it higher" not in page and "about $210k" in page
