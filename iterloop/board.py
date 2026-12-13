"""Aggregate only confirmed ranked summaries, never raw observations."""

from collections import Counter
import hashlib
import json
from math import ceil
import os
from pathlib import Path
import secrets
from statistics import median
from tempfile import NamedTemporaryFile
from uuid import UUID

from .policy import BASE, TRIAL, POLICIES, KINDS, REVIEW, CHOICES, TARGET, LIMIT
from .policy import BUNDLES, CUSTOMERS, EVENT_RULES, event_exposed, fields, integer, require, rule

LEGACY = "ranked-normal-v1"
V2 = "ranked-normal-v2"
V3 = "ranked-normal-v3"
SCHEMA = "ranked-normal-v4"
EVENTS = KINDS + tuple(REVIEW)
MIN_RUNS = 30
MIN_EXPOSED = 15
OUTCOMES = ("improved", "retained", "walked")


def encode(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False)


def parse(raw):
    def unique(pairs):
        data = dict(pairs)
        require(len(data) == len(pairs), "duplicate JSON key")
        return data
    return json.loads(raw, object_pairs_hook=unique)


def evidence(row):
    if row["schema"] == LEGACY:
        return "legacy"
    coverage = row["coverage"]
    auction = row["contexts"].get("auction", {})
    if not all(coverage.values()) or auction.get("delayed") != auction.get("received"):
        return "partial"
    return "eligible" if row["followed"] else "deviation"


def validate_experiment(row):
    trial = row["experiment"]
    if trial is None:
        return
    fields(trial, ("rule", "arm", "exposures", "matches"))
    change = trial["rule"]
    fields(change, ("policy", "kind", "choice"))
    rule(**change)
    require(change["policy"] == row["policy"], "wrong parent policy")
    require(trial["arm"] in ("control", "candidate"), "unknown arm")
    kind = change["kind"]
    stats = row["contexts"].get(kind, {})
    n, matches = trial["exposures"], trial["matches"]
    integer(n, 0, stats.get("seen", 0))
    integer(matches, 0, n)
    if kind in EVENT_RULES:
        chosen = stats.get("choices", {}).get(change["choice"], 0)
        require(matches <= chosen <= stats.get("seen", 0) - n + matches,
                "inconsistent event matches")
    else:
        require(n == stats.get("triggers", 0), "inconsistent trade exposures")
        if row["followed"] and trial["arm"] == "control":
            require(matches == 0, "control changed trade")
    if row["followed"] and trial["arm"] == "candidate":
        require(matches == n, "candidate not followed")


def validate_customers(stats):
    customers = stats["customers"]
    require(type(customers) is dict and customers.keys() <= set(CUSTOMERS),
            "invalid customer category")
    totals = Counter()
    for counts in customers.values():
        fields(counts, OUTCOMES + ("walked_edge",))
        for key in OUTCOMES:
            integer(counts[key], 0, stats[key])
        require(sum(counts[key] for key in OUTCOMES) > 0, "empty negotiation counts")
        integer(counts["walked_edge"], 0, LIMIT * counts["walked"])
        totals.update(counts)
    require(all(totals[k] == stats[k] for k in OUTCOMES), "inconsistent negotiation counts")


def validate(row):
    require(type(row) is dict and row.get("schema") in (LEGACY, V2, V3, SCHEMA),
            "wrong source or version")
    legacy = row["schema"] == LEGACY
    keys = ("schema", "run", "policy", "profit", "followed", "contexts")
    if not legacy:
        keys += ("coverage",)
    if row["schema"] in (V3, SCHEMA):
        keys += ("experiment",)
    fields(row, keys)
    require(type(row["run"]) is str and len(row["run"]) == 32, "invalid run id")
    uid = UUID(hex=row["run"])
    require(uid.version == 4 and uid.hex == row["run"], "expected random run id")
    require(row["policy"] in POLICIES, "invalid policy")
    integer(row["profit"], -LIMIT)
    require(type(row["followed"]) is bool, "invalid adherence flag")
    contexts = row["contexts"]
    require(type(contexts) is dict and contexts and contexts.keys() <= set(EVENTS),
            "invalid context")
    for kind, stats in contexts.items():
        require(kind not in BUNDLES or row["schema"] == SCHEMA, "wrong bundle schema")
        keys = ("seen", "triggers", "improved", "retained", "walked", "delta")
        customers = row["schema"] == SCHEMA and kind in ("buy", "sell")
        if customers:
            keys += ("customers",)
        auction = row["schema"] == SCHEMA and kind == "auction"
        if auction:
            keys += ("delayed", "received", "net")
        manual = not legacy and kind in REVIEW
        fields(stats, keys + ("choices",) if manual else keys)
        integer(stats["seen"], 1, 100_000)
        if manual:
            choices = stats["choices"]
            require(type(choices) is dict and choices.keys() <= set(CHOICES[kind]),
                    "invalid manual choice")
            for count in choices.values():
                integer(count, 1, stats["seen"])
            require(sum(choices.values()) == stats["seen"], "incorrect choice count")
            if auction:
                integer(stats["delayed"], 0, choices.get("auction", 0))
                integer(stats["received"], 0, stats["delayed"])
                integer(stats["net"], 0, stats["received"] * LIMIT)
        integer(stats["triggers"], 0, stats["seen"] if kind in ("buy", "sell") else 0)
        for name in OUTCOMES:
            integer(stats[name], 0, stats["seen"])
        if customers:
            validate_customers(stats)
        counters = stats["improved"] + stats["retained"] + stats["walked"]
        require(counters <= stats["seen"], "too many counters")
        integer(stats["delta"], -2 * LIMIT * stats["seen"], 2 * LIMIT * stats["seen"])
    if row["schema"] in (V3, SCHEMA):
        validate_experiment(row)
    if row["followed"]:
        trial = row.get("experiment")
        for kind, stats in contexts.items():
            counter = row["policy"] == TRIAL
            if trial and trial["arm"] == "candidate" and trial["rule"]["kind"] == kind:
                counter = trial["rule"]["choice"] == "haggle"
            counters = stats["improved"] + stats["retained"] + stats["walked"]
            require(counters == (stats["triggers"] if counter else 0), "inconsistent trial counts")
    if not legacy:
        coverage = row["coverage"]
        fields(coverage, ("attested", "opening", "early_trades", "late_trades"))
        for flag in ("attested", "opening"):
            require(type(coverage[flag]) is bool, "invalid coverage flag")
        require(not coverage["opening"] or "opening" in contexts, "missing opening")
        for n in ("early_trades", "late_trades"):
            integer(coverage[n])
        trades = sum(stats["seen"] for k, stats in contexts.items() if k in KINDS)
        require(coverage["early_trades"] + coverage["late_trades"] == trades,
                "trade counts do not match coverage")


def summarize(run, policy, profit, entries, *, attested=False, schema=SCHEMA, assignment=None,
              parent_policy=True):
    contexts = {}
    followed = parent_policy
    trial = dict(assignment, exposures=0, matches=0) if assignment else None
    coverage = dict(attested=attested, opening=False, early_trades=0, late_trades=0)
    for index, entry in enumerate(entries):
        if "gap" in entry:
            coverage["attested"] = False
            continue
        kind = entry["before"]["kind"]
        day = entry["before"]["day"]
        if index == 0:
            coverage["opening"] = kind == "opening" and day <= 1
        if kind in KINDS:
            coverage["early_trades" if day <= 630 else "late_trades"] += 1
        stats = contexts.setdefault(kind, dict(seen=0, triggers=0, improved=0,
                                               retained=0, walked=0, delta=0))
        stats["seen"] += 1
        if kind in ("buy", "sell") and schema == SCHEMA:
            customers = stats.setdefault("customers", {})
            if entry["after"]["action"] == "haggle":
                label = entry["before"].get("customer_type", "unknown")
                counts = customers.setdefault(label, dict(improved=0, retained=0, walked=0,
                                                          walked_edge=0))
                outcome = entry["after"]["outcome"]
                counts[outcome] += 1
                if outcome == "walked" and entry["advice"]["trigger"]:
                    counts["walked_edge"] += entry["advice"]["edge_cents"]
        if kind in REVIEW and schema != LEGACY:
            counts = stats.setdefault("choices", {})
            choice = entry["after"]["choice"]
            counts[choice] = counts.get(choice, 0) + 1
            if kind == "auction" and schema == SCHEMA:
                stats["delayed"] = stats.get("delayed", 0) + int(entry["after"].get("delayed", False))
                stats["received"] = stats.get("received", 0) + int("receipt" in entry)
                stats["net"] = stats.get("net", 0) + entry.get("receipt", {}).get("net", 0)
        stats["triggers"] += int(entry["advice"]["trigger"])
        if trial and kind == trial["rule"]["kind"]:
            target = trial["rule"]["choice"]
            if kind in REVIEW:
                exposed = event_exposed(entry["before"], target)
            else:
                exposed = entry["advice"]["trigger"]
            if exposed:
                trial["exposures"] += 1
                actual = entry["after"].get("choice", entry["after"]["action"])
                trial["matches"] += int(actual == target)
        stats["delta"] += entry["effect"]["delta_profit"]
        followed &= entry["effect"]["followed"]
        if entry["after"]["action"] == "haggle":
            stats[entry["after"]["outcome"]] += 1
    row = dict(schema=schema, run=run, policy=policy, profit=profit,
               followed=followed, contexts=contexts)
    if schema != LEGACY:
        row["coverage"] = coverage
    if schema in (V3, SCHEMA):
        row["experiment"] = trial
    validate(row)
    return row


def read_board(folder):
    rows = []
    for path in sorted(folder.glob("*.json")):
        require(not path.is_symlink() and path.is_file() and path.stat().st_size <= 16384,
                "unexpected board file")
        row = parse(path.read_bytes())
        validate(row)
        require(path.stem == row["run"], "filename does not match run id")
        rows.append(row)
    return rows


def publish(folder, row):
    """Create once, atomically. A crash after linking can be retried safely."""
    validate(row)
    dest = folder / (row["run"] + ".json")
    with NamedTemporaryFile(dir=folder, delete=False) as tmp:
        path = Path(tmp.name)
        try:
            tmp.write(encode(row).encode())
            tmp.flush()
            directory = folder.stat()
            # Only an explicit, private setgid team directory opts into group reads.
            if os.name == "posix" and directory.st_mode & 0o2077 == 0o2070:
                require(os.fstat(tmp.fileno()).st_gid == directory.st_gid,
                        "board did not inherit the team group")
                os.fchmod(tmp.fileno(), 0o640)
            os.fsync(tmp.fileno())
            tmp.close()
            try:
                os.link(path, dest)
            except FileExistsError:
                require(not dest.is_symlink() and dest.read_bytes() == path.read_bytes(),
                        "conflicting run; do not overwrite")
        finally:
            path.unlink(missing_ok=True)


def was_exposed(row):
    if row.get("experiment"):
        return row["experiment"]["exposures"] > 0
    return any(s["triggers"] for s in row["contexts"].values())


def metrics(rows):
    scores = sorted(row["profit"] for row in rows)
    n = len(scores)
    exposed = sum(map(was_exposed, rows))
    return {
        "runs": n, "exposed_runs": exposed,
        "hits": sum(p >= TARGET for p in scores),
        "p10": scores[ceil(n / 10) - 1] if n else None,
        "median": median(scores) if n else None,
        "p90": scores[ceil(n * 9 / 10) - 1] if n else None,
    }


def risk_guard(a, b):
    if b["hits"] * a["runs"] < a["hits"] * b["runs"]:
        return "keep: lower target hit rate"
    if b["p10"] < a["p10"] - 10_000 or b["median"] < a["median"] - 5_000:
        return "keep: downside guard"
    if b["p90"] < a["p90"] + 5_000:
        return "keep: insufficient upper-tail gain"


def evaluate(arms, groups, pair=POLICIES):
    incumbent, candidate = pair
    if any(m["runs"] < MIN_RUNS or m["exposed_runs"] < MIN_EXPOSED
           for m in arms.values()):
        return incumbent, "collect: insufficient runs or actual exposure"
    risk = risk_guard(arms[incumbent], arms[candidate])
    # Parent policies retain exploration; rejecting an experiment ends sampling.
    if risk and pair == POLICIES:
        return incumbent, risk
    # Split by random identifier, not score, date, file order or worker.
    gains = []
    for bit in (0, 1):
        left, right = (metrics([r for r in groups[p] if was_exposed(r)
                                and int(r["run"][-1], 16) % 2 == bit])
                       for p in pair)
        if min(left["exposed_runs"], right["exposed_runs"]) < 5:
            return incumbent, "collect: insufficient split coverage"
        if incumbent == "control":
            different = sum(r["experiment"]["matches"] < r["experiment"]["exposures"]
                            for r in groups[incumbent] if int(r["run"][-1], 16) % 2 == bit)
            if different < 5:
                return incumbent, "collect: control rarely chose differently"
        gains.append(right["p90"] - left["p90"])
    if risk:
        return incumbent, risk
    if min(gains) <= 0:
        return incumbent, "keep: inconsistent upper-tail gain"
    return candidate, "prefer: passed both splits and risk guards"


def propose(groups):
    """One vote per unassigned run. Associations nominate, never promote."""
    for policy, rows in groups.items():
        for kind, codes in EVENT_RULES.items():
            observations = []
            for row in rows:
                choices = row["contexts"].get(kind, {}).get("choices", {})
                if len(choices) == 1:
                    observations.append((next(iter(choices)), row["profit"]))
            for code in codes:
                same = [p for c, p in observations if c == code]
                other = [p for c, p in observations if c != code]
                if min(len(same), len(other)) >= 5 and median(same) >= median(other) + 5000:
                    yield rule(policy, kind, code), same, other

    # Isolate runs where negotiation was possible on just one side of the shop.
    sides = ("buy", "sell")
    samples = {k: {p: [] for p in POLICIES} for k in sides}
    for policy, rows in groups.items():
        for row in rows:
            active = [k for k in sides if row["contexts"].get(k, {}).get("triggers")]
            if len(active) == 1:
                samples[active[0]][policy].append(row["profit"])
    for kind, opposite in (sides, sides[::-1]):
        for parent, alternative in (POLICIES, POLICIES[::-1]):
            same, other = samples[kind][alternative], samples[kind][parent]
            reverse = samples[opposite]
            if (min(len(same), len(other), len(reverse[parent]), len(reverse[alternative])) >= 5
                    and median(same) >= median(other) + 5000
                    and median(reverse[parent]) > median(reverse[alternative])):
                yield rule(parent, kind, "haggle" if parent == BASE else "accept"), same, other


def discover(groups, experiments):
    results = []
    for change, same, other in propose(groups):
        pair = ("control", "candidate")
        samples = {arm: [r for r in experiments if r["experiment"]["rule"] == change
                         and r["experiment"]["arm"] == arm] for arm in pair}
        arms = {arm: metrics(rows) for arm, rows in samples.items()}
        winner, reason = evaluate(arms, samples, pair)
        status = "collect" if reason.startswith("collect:") else (
            "promoted" if winner == "candidate" else "rejected")
        results.append(dict(rule=change, status=status, reason=reason, arms=arms,
                            seed=dict(support=len(same), comparison=len(other),
                                      median_gap=median(same) - median(other))))
    return results


def assign_experiment(snapshot, policy):
    rules = [r for r in snapshot["candidates"] if r["rule"]["policy"] == policy]
    if not rules or secrets.randbelow(5) == 0:
        return None  # Preserve a clean stream for discovery and bargaining comparisons.
    preferred = [r for r in rules if r["status"] == "promoted"]
    pending = [r for r in rules if r["status"] == "collect"]
    if preferred and (not pending or secrets.randbelow(5) != 0):
        change = secrets.choice(preferred)
        odds = 5
    elif pending:
        change = secrets.choice(pending)
        odds = 2
    else:
        return None
    return dict(rule=change["rule"], arm="candidate" if secrets.randbelow(odds) else "control")


def context_totals(rows, kind):
    totals = Counter()
    choices = Counter()
    customers = {}
    for row in rows:
        stats = row["contexts"].get(kind, {}).copy()
        choices.update(stats.pop("choices", {}))
        for label, outcomes in stats.pop("customers", {}).items():
            customers.setdefault(label, Counter()).update(outcomes)
        totals.update(stats)
    result = dict(totals)
    if choices:
        result["choices"] = dict(choices)
    if customers:
        result["customers"] = {label: dict(counts) for label, counts in customers.items()}
    return result


def partial_diagnostics(rows):
    partial = [r for r in rows if r["schema"] == SCHEMA and evidence(r) == "partial"]
    observed = {}
    for kind in EVENTS:
        stats = context_totals(partial, kind)
        if stats:
            del stats["triggers"]
            observed[kind] = stats
    return {"partial_runs": len(partial), "verified_steps": sum(s["seen"] for s in observed.values()),
            "by_kind": observed}


def aggregate(rows, *, include_diagnostics=True):
    unique = {}
    for row in rows:
        validate(row)
        previous = unique.setdefault(row["run"], row)
        require(previous == row, "conflicting results for one run")
    ordered = [unique[key] for key in sorted(unique)]
    eligible = [r for r in ordered if evidence(r) == "eligible"]
    experiments = [r for r in eligible if r.get("experiment")]
    groups = {p: [r for r in eligible if r["policy"] == p and not r.get("experiment")]
              for p in POLICIES}
    counts = Counter(map(evidence, ordered))
    arms = {p: metrics(group) for p, group in groups.items()}
    champion, reason = evaluate(arms, groups)
    contexts = {k: {} for k in EVENTS}
    for policy, group in groups.items():
        for kind in EVENTS:
            totals = context_totals(group, kind)
            if totals:
                contexts[kind][policy] = totals
    result = {
        "schema": SCHEMA,
        "candidates": discover(groups, experiments),
        "experiment_runs": len(experiments),
        "evidence": {key: counts[key] for key in ("eligible", "partial", "legacy", "deviation")},
        "revision": hashlib.sha256(encode(ordered).encode()).hexdigest()[:16],
        "completed": len(ordered), "deviations": sum(not r["followed"] for r in ordered),
        "target_cents": TARGET, "hits": sum(r["profit"] >= TARGET for r in ordered),
        "champion": champion, "reason": reason, "arms": arms, "by_kind": contexts,
    }
    if include_diagnostics:
        result["diagnostics"] = partial_diagnostics(ordered)
    return result


def assign(snapshot):
    champion = snapshot["champion"]
    alternative = TRIAL if champion == BASE else BASE
    odds = 2 if snapshot["reason"].startswith("collect:") else 5
    return alternative if secrets.randbelow(odds) == 0 else champion
