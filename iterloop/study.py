"""Local execution measurements. No board writes or policy selection."""

from . import board, journal
from .policy import BASE, EXIT_TRIALS, RISK, RISK_TRIALS, TRIAL, require

SAMPLE = 30
STARTING_CENTS = 300_000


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


def decisions(db, run_id):
    rows = db.execute("SELECT seq, entry FROM steps WHERE run=? ORDER BY seq", (run_id,))
    entries = {row["seq"]: board.parse(row["entry"]) for row in rows}
    for seq, entry in entries.items():
        if "gap" not in entry:
            follow = entries.get(seq + 1, {})
            yield seq, entry, follow if follow.get("counter_step") == seq else None


def exit_record(seq, entry, follow):
    before, after = entry["before"], entry["after"]
    steps = [entry, follow] if follow else [entry]
    final = steps[-1]["after"]
    complete = (final["outcome"] in ("settled", "passed", "walked") and
                all(e.get("attempt") == {"action": e["after"]["action"]} for e in steps))
    sale = complete and final["outcome"] == "settled"
    terms = before.get("exit", {})
    return dict(step=seq, action=after["action"], recommended=entry["advice"]["action"],
                followed=all(e["effect"]["followed"] for e in steps) if complete else None,
                follow_quote=follow["before"]["quote"] if follow else None,
                outcome=final["outcome"] if complete else "incomplete",
                displayed_profit_change=sum(e["effect"]["delta_profit"] for e in steps) if complete else None,
                proceeds=steps[-1]["effect"]["delta_cash"] if sale else None,
                counter_result=after["outcome"] if after["action"] == "haggle" else None,
                quote=before["quote"], reference=before["reference"],
                hold_value=terms.get("hold_value"), lot_card=terms.get("lot_card"),
                lot_price=entry["advice"]["exit_analysis"].get("lot_price"))


def exit_study(runs):
    counters = [item for run in runs for item in run["offers"] if item["action"] == "haggle"]
    complete = [item for item in counters if item["outcome"] != "incomplete"]
    return dict(
        status=("incomplete" if len(complete) < len(counters) else
                "descriptive_only" if complete else "no_complete_counters"),
        counters=len(counters), complete=len(complete),
        displayed_profit_change=sum(item["displayed_profit_change"] for item in complete) if complete else None,
        settlements=sum(item["outcome"] == "settled" for item in complete),
        proceeds=sum(item["proceeds"] or 0 for item in complete) if complete else None,
        runs=runs,
    )


def worth_check(seq, entry):
    worth = entry["isolated_worth"]
    delta = worth["after"] - worth["before"]
    scaled = delta * (STARTING_CENTS + entry["before"]["profit"])
    observed = entry["effect"]["delta_profit"]
    error = abs(scaled - observed * worth["before"])
    return dict(step=seq, kind=entry["before"]["kind"], net_worth_change=delta,
                displayed_profit_change=observed, estimated_change=scaled / worth["before"],
                absolute_error=error / worth["before"], under_one_cent=error < worth["before"])


def capital_record(seq, entry):
    before = entry["before"]
    actual = entry["after"].get("choice", entry["after"]["action"])
    return dict(entry["advice"]["capital"], step=seq, day=before["day"], kind=before["kind"],
                cash_before=before["cash"],
                actual=actual, marked="attempt" in entry, followed=entry["effect"]["followed"],
                cash_after=entry["after"]["cash"], displayed_profit_change=entry["effect"]["delta_profit"])


def evaluate(db, trial=RISK):
    require(trial in RISK_TRIALS, "unknown trial")
    require(not db.execute("SELECT 1 FROM runs WHERE state='active'").fetchone(),
            "inspect the study only between runs")
    arms = {p: dict(counts(), assigned=0, no_offer=0, excluded=0, outside_sample=0)
            for p in (BASE, TRIAL)}
    observed = {"buy": {}, "sell": {}}
    exits = []
    capital = []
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
        if pilot and trial == RISK:
            capital.append(dict(late_offers=[], isolated_trades=[]))
        measure_exits = pilot and trial in EXIT_TRIALS
        if measure_exits:
            summary = board.parse(run["summary"])
            exits.append(dict(offers=[], purchases=[], closing_ledger=summary["closing_ledger"],
                              unsold_lot_cards=summary["unsold_lot_cards"],
                              itemized_closing_value=None, ledger_cost_basis=None))
        for seq, entry, follow in decisions(db, run["id"]):
            before = entry["before"]
            kind = before["kind"]
            after = entry["after"]
            if pilot and trial == RISK:
                if "capital" in entry["advice"]:
                    capital[-1]["late_offers"].append(capital_record(seq, entry))
                if "isolated_worth" in entry:
                    capital[-1]["isolated_trades"].append(worth_check(seq, entry))
            if measure_exits and journal.lot_purchase(entry):
                exits[-1]["purchases"].append(dict(
                    step=seq, quantity=after["stock"] - before["stock"],
                    debit=-entry["effect"]["delta_cash"], lot_prices=entry.get("lot_prices")))
            if measure_exits and kind == "sell" and "counter_step" not in entry:
                exits[-1]["offers"].append(exit_record(seq, entry, follow))
            if not thin_offer(before):
                continue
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
                capital=capital if trial == RISK else None,
                exits=exit_study(exits) if trial in EXIT_TRIALS else None,
                haggle_minus_accept_mean_edge_cents=difference, observed=observed,
                policy_credit=False, warning="Execution proxies only, not final profit or promotion.")
