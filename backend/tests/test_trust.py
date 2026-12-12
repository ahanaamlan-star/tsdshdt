import math, pytest
from tsdshdt.config import TrustCfg
from tsdshdt.trust import TrustEngine, WindowObs, capped_normalised, aggregate, QuarantineManager, sigmoid


def neigh(n=8):
    ds = [f"d{i}" for i in range(n)]
    return ds, {d: [e for e in ds if e != d] for d in ds}


def good(n=5): return WindowObs(n=n, s_sum=n * 1.0, rt_mean=40.0, err_mean=0.0, net_mean=0.97)


def test_scores_bounded_and_weights_sum_to_one():
    c = TrustCfg(); assert abs(sum(c.omega) - 1) < 1e-9 and abs(sum(c.beta) - 1) < 1e-9
    ds, nb = neigh(); te = TrustEngine(c, nb)
    for t in range(1, 30):
        obs = {d: good() for d in ds}
        for d in ds: obs[d].recs = {e: [1.0] for e in nb[d]}
        rec = te.update(t * 5.0, obs)
        for r in rec.values():
            assert 0 <= r.td <= 1 and 0 <= r.tc <= 1 and 0 <= r.teff <= 1 and 0 <= r.decision_score <= 1
            assert r.tid is None or 0 <= r.tid <= 1


def test_missing_peer_recommendations_renormalise_no_divzero():
    ds, nb = neigh(); te = TrustEngine(TrustCfg(), nb)
    rec = te.update(5.0, {d: good() for d in ds})           # nobody sent any recommendation
    r = rec["d0"]
    assert r.tid is None and "INDIRECT_UNAVAILABLE" in r.reasons
    w = TrustCfg().omega; assert abs(r.teff - (w[0] * r.td + w[2] * r.tc) / (w[0] + w[2])) < 1e-9


def test_zero_weight_recommenders_do_not_divide_by_zero():
    assert capped_normalised([0, 0, 0], 0.5) == []
    assert aggregate([0.5], [0.0], "weighted", 0.2) is None


def test_recommender_cap():
    w = capped_normalised([100.0, 1.0, 1.0, 1.0, 1.0], 0.35)
    assert max(w) <= 0.35 + 1e-9 and abs(sum(w) - 1) < 1e-9


def test_cold_start_not_trusted_by_default():
    ds, nb = neigh(); c = TrustCfg(); te = TrustEngine(c, nb)
    r = te.update(5.0, {d: good(1) for d in ds})["d0"]
    assert r.cold_start and "COLD_START" in r.reasons and r.confidence < 1
    assert abs(r.decision_score - (r.confidence * r.teff + (1 - r.confidence) * c.prior)) < 1e-9


def test_no_quarantine_during_cold_start():
    ds, nb = neigh(); c = TrustCfg(); te = TrustEngine(c, nb); qm = QuarantineManager(c)
    bad = WindowObs(n=5, s_sum=0.0, rt_mean=40, err_mean=0, net_mean=0.97)
    qm.evaluate(5.0, te.update(5.0, {**{d: good() for d in ds}, "d0": bad}))
    assert not qm.is_held("d0")      # absence of history is neither trust nor proof of malice


def _run(c, nb, ds, windows, bad_devs, lie, bad_s=0.0):
    te = TrustEngine(c, nb); qm = QuarantineManager(c); last = {}
    for k in range(1, windows + 1):
        obs = {}
        for d in ds:
            o = good(); 
            if d in bad_devs and k > 10: o = WindowObs(n=5, s_sum=5 * bad_s, rt_mean=40, err_mean=0, net_mean=0.97)
            o.recs = {}
            for e in nb[d]:
                if lie and d in bad_devs: o.recs[e] = [1.0 if e in bad_devs else 0.0]       # collusion: praise friends, bad-mouth others
                else: o.recs[e] = [0.0 if e in bad_devs and k > 10 else 1.0]
            obs[d] = o
        rec = te.update(k * 5.0, obs); qm.evaluate(k * 5.0, rec); last = rec
    return te, qm, last


def test_collusion_minority_cannot_lift_attackers_or_sink_honest():
    ds, nb = neigh(10); c = TrustCfg(); bad = {"d0", "d1"}
    te, qm, last = _run(c, nb, ds, 40, bad, lie=True)
    assert all(last[d].teff < c.theta_low for d in bad)           # collusive praise does not rescue them
    assert qm.held == bad                                         # and no honest device is quarantined
    assert min(last[d].decision_score for d in ds if d not in bad) > c.theta_high


def test_badmouthing_minority_does_not_quarantine_honest():
    ds, nb = neigh(10); c = TrustCfg(); liars = {"d0", "d1", "d2"}
    te = TrustEngine(c, nb); qm = QuarantineManager(c)
    for k in range(1, 40):
        obs = {}
        for d in ds:
            o = good(); o.recs = {e: [0.0 if (d in liars and e not in liars) else 1.0] for e in nb[d]}; obs[d] = o
        rec = te.update(k * 5.0, obs); qm.evaluate(k * 5.0, rec)
    assert not (qm.held - liars) and all(rec[d].decision_score > c.theta_low for d in ds if d not in liars)
    assert te.cred["d0"] < te.cred["d5"]        # liars lose recommender credibility


def test_on_off_attacker_trust_oscillates_and_is_documented_weakness():
    ds, nb = neigh(10); c = TrustCfg(); te = TrustEngine(c, nb); seen = []
    for k in range(1, 60):
        on = (k // 4) % 2 == 1                                   # alternating bad/good windows
        obs = {d: good() for d in ds}
        obs["d0"] = WindowObs(n=5, s_sum=0.0 if on else 5.0, rt_mean=40, err_mean=0, net_mean=0.97)
        for d in ds: obs[d].recs = {e: [0.0 if (e == "d0" and on) else 1.0] for e in nb[d]}
        seen.append(te.update(k * 5.0, obs)["d0"].teff)
    assert max(seen[-20:]) - min(seen[-20:]) > 0.05              # oscillates (the engine does not claim to stop on-off attackers)


def test_high_trust_device_compromised_trust_falls():
    ds, nb = neigh(10); c = TrustCfg(); te, qm, last = _run(c, nb, ds, 45, {"d3"}, lie=False)
    assert last["d3"].teff < c.theta_low and "d3" in qm.held


def test_manual_review_release():
    c = TrustCfg(); qm = QuarantineManager(c); qm.held.add("d1"); qm.release("d1", 1.0)
    assert not qm.is_held("d1") and qm.log[-1]["action"] == "MANUAL_RELEASE"


def test_reason_codes_and_evidence_present():
    ds, nb = neigh(); te = TrustEngine(TrustCfg(), nb)
    o = {d: good() for d in ds}; o["d0"] = WindowObs(n=5, s_sum=0.0, rt_mean=40, err_mean=0, net_mean=0.97, reasons={"IMPLAUSIBLE_VALUE"})
    r = te.update(5.0, o)["d0"]
    assert "LOW_DIRECT" in r.reasons or r.td < 0.5
    assert "IMPLAUSIBLE_VALUE" in r.reasons and "n_events" in r.evidence
