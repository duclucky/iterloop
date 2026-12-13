"""Local execution measurements. No board writes or policy selection."""

from . import board
from .policy import BASE, RISK, RISK_TRIALS, TRIAL, require

SAMPLE = 30


def thin_offer(state):
    if state["kind"] not in ("buy", "sell"):
        return False
    quote, mark = state["quote"], state["reference"]
    buying = state["kind"] == "buy"
    edge = mark - quote if buying else quote - mark
    return (0 < edge * 100 <= mark * 8 and (not buying or quote <= state["cash"])
            and {"accept", "haggle"} <= set(state["actions"]))


def execution(entry, follow):
    """A verified quote improvement alone is not a settlement."""
    before, after = entry["before"], entry["after"]
    side = 1 if before["kind"] == "buy" else -1
    original = side * (before["reference"] - before["quote"])
    if after["outcome"] in ("improved", "retained"):
        if not follow or follow.get("attempt") != {"action": follow["after"]["action"]}:
            return None
        after = follow["after"]
        if after["outcome"] == "passed":
            return 0, 0, 0, 1
    movement = after["stock"] - before["stock"]
    cash = after["cash"] - before["cash"]
    if after["outcome"] == "walked" and not movement and not cash:
        return 0, original, 0, 0
    price = -side * cash
    gain = side * (before["quote"] - price)
    if movement != side or price <= 0 or after["outcome"] != "settled":
        return None
    return original + gain, 0, gain, 0


def counts():
    return dict(scored=0, unscored=0, walks=0, passes_after_counter=0, walked_edge=0, price_gain=0,
                execution_edge=0, displayed_profit_change=0)


def record(stats, entry, follow):
    result = execution(entry, follow)
    if result is None:
        stats["unscored"] += 1
        return
    edge, walked, gain, passed = result
    stats["scored"] += 1
    stats["walks"] += int(walked > 0)
    stats["passes_after_counter"] += passed
    stats["walked_edge"] += walked
    stats["price_gain"] += gain
    stats["execution_edge"] += edge
    stats["displayed_profit_change"] += entry["effect"]["delta_profit"]
    if follow:
        stats["displayed_profit_change"] += follow["effect"]["delta_profit"]


def opportunities(db, run_id):
    rows = db.execute("SELECT seq, entry FROM steps WHERE run=? ORDER BY seq", (run_id,))
    entries = {row["seq"]: board.parse(row["entry"]) for row in rows}
    for seq, entry in entries.items():
        if "gap" not in entry and thin_offer(entry["before"]):
            follow = entries.get(seq + 1, {})
            yield entry, follow if follow.get("counter_step") == seq else None


def evaluate(db, trial=RISK):
    require(trial in RISK_TRIALS, "unknown trial")
    require(not db.execute("SELECT 1 FROM runs WHERE state='active'").fetchone(),
            "inspect the study only between runs")
    arms = {p: dict(counts(), assigned=0, no_offer=0, excluded=0, outside_sample=0)
            for p in (BASE, TRIAL)}
    observed = {"buy": {}, "sell": {}}
    for run in db.execute("SELECT * FROM runs ORDER BY rowid"):
        snap = board.parse(run["snapshot"])
        if snap.get("schema") != board.SCHEMA:
            continue
        pilot = snap.get("risk_trial") == trial
        arm = arms[run["policy"]]
        in_sample = arm["scored"] + arm["unscored"] + arm["excluded"] < SAMPLE
        if pilot:
            arm["assigned"] += 1
            if run["state"] == "excluded":
                arm["excluded" if in_sample else "outside_sample"] += 1
        if run["state"] != "closed":
            continue
        first = True
        for entry, follow in opportunities(db, run["id"]):
            before = entry["before"]
            kind = before["kind"]
            after = entry["after"]
            if pilot and first and kind == "buy":
                first = False
                if in_sample:
                    expected = "accept" if run["policy"] == BASE else "haggle"
                    if after["action"] == expected and entry.get("attempt") == {"action": expected}:
                        record(arm, entry, follow)
                    else:
                        arm["unscored"] += 1
                else:
                    arm["outside_sample"] += 1
            customer = before.get("customer_type", "unknown")
            actions = observed[kind].setdefault(customer, {})
            record(actions.setdefault(after["action"], counts()), entry, follow)
        if pilot and first:
            arm["no_offer"] += 1

    # Freeze the first sample per arm, never replace missing outcomes with later wins.
    difference = None
    if any(a["excluded"] or a["unscored"] for a in arms.values()):
        status = "incomplete"
    elif min(a["scored"] for a in arms.values()) < SAMPLE:
        status = "collect"
    else:
        status = "descriptive_only"
        difference = (arms[TRIAL]["execution_edge"] - arms[BASE]["execution_edge"]) / SAMPLE
    return dict(trial=trial, status=status, sample_per_arm=SAMPLE, arms=arms,
                haggle_minus_accept_mean_edge_cents=difference, observed=observed,
                policy_credit=False, warning="Execution proxies only, not final profit or promotion.")
