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
from .policy import fields, integer, require

LEGACY = "ranked-normal-v1"
SCHEMA = "ranked-normal-v2"
EVENTS = KINDS + tuple(REVIEW)
MIN_RUNS = 30
MIN_EXPOSED = 15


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
    if not all(coverage.values()):
        return "partial"
    return "eligible" if row["followed"] else "deviation"


def validate(row):
    require(type(row) is dict and row.get("schema") in (LEGACY, SCHEMA),
            "wrong source or version")
    legacy = row["schema"] == LEGACY
    keys = ("schema", "run", "policy", "profit", "followed", "contexts")
    fields(row, keys if legacy else keys + ("coverage",))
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
        keys = ("seen", "triggers", "improved", "retained", "walked", "delta")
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
        integer(stats["triggers"], 0, stats["seen"] if kind in ("buy", "sell") else 0)
        for name in ("improved", "retained", "walked"):
            integer(stats[name], 0, stats["seen"])
        counters = stats["improved"] + stats["retained"] + stats["walked"]
        require(counters <= stats["seen"], "too many counters")
        if row["followed"]:
            expected = stats["triggers"] if row["policy"] == TRIAL else 0
            require(counters == expected, "inconsistent trial counts")
        integer(stats["delta"], -2 * LIMIT * stats["seen"], 2 * LIMIT * stats["seen"])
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


def summarize(run, policy, profit, entries, *, attested=False, schema=SCHEMA):
    contexts = {}
    followed = True
    coverage = dict(attested=attested, opening=False, early_trades=0, late_trades=0)
    for index, entry in enumerate(entries):
        kind = entry["before"]["kind"]
        day = entry["before"]["day"]
        if index == 0:
            coverage["opening"] = kind == "opening" and day <= 1
        if kind in KINDS:
            coverage["early_trades" if day <= 630 else "late_trades"] += 1
        stats = contexts.setdefault(kind, dict(seen=0, triggers=0, improved=0,
                                               retained=0, walked=0, delta=0))
        stats["seen"] += 1
        if kind in REVIEW and schema == SCHEMA:
            counts = stats.setdefault("choices", {})
            choice = entry["after"]["choice"]
            counts[choice] = counts.get(choice, 0) + 1
        stats["triggers"] += int(entry["advice"]["trigger"])
        stats["delta"] += entry["effect"]["delta_profit"]
        followed &= entry["effect"]["followed"]
        if entry["after"]["action"] == "haggle":
            stats[entry["after"]["outcome"]] += 1
    row = dict(schema=schema, run=run, policy=policy, profit=profit,
               followed=followed, contexts=contexts)
    if schema == SCHEMA:
        row["coverage"] = coverage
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


def evaluate(arms, groups):
    if any(m["runs"] < MIN_RUNS or m["exposed_runs"] < MIN_EXPOSED
           for m in arms.values()):
        return BASE, "collect: insufficient runs or actual exposure"
    a, b = arms[BASE], arms[TRIAL]
    if b["hits"] * a["runs"] < a["hits"] * b["runs"]:
        return BASE, "keep direct: lower target hit rate"
    if b["p10"] < a["p10"] - 10_000 or b["median"] < a["median"] - 5_000:
        return BASE, "keep direct: downside guard"
    if b["p90"] < a["p90"] + 5_000:
        return BASE, "keep direct: insufficient upper-tail gain"
    # Split by random identifier, not score, date, file order or worker.
    for bit in (0, 1):
        left, right = (metrics([r for r in groups[p] if was_exposed(r)
                                and int(r["run"][-1], 16) % 2 == bit])
                       for p in POLICIES)
        if min(left["exposed_runs"], right["exposed_runs"]) < 5:
            return BASE, "collect: insufficient split coverage"
        if right["p90"] <= left["p90"]:
            return BASE, "keep direct: inconsistent upper-tail gain"
    return TRIAL, "prefer counter: passed both splits and risk guards"


def aggregate(rows):
    unique = {}
    for row in rows:
        validate(row)
        previous = unique.setdefault(row["run"], row)
        require(previous == row, "conflicting results for one run")
    ordered = [unique[key] for key in sorted(unique)]
    eligible = [r for r in ordered if evidence(r) == "eligible"]
    groups = {p: [r for r in eligible if r["policy"] == p]
              for p in POLICIES}
    counts = Counter(map(evidence, ordered))
    arms = {p: metrics(group) for p, group in groups.items()}
    champion, reason = evaluate(arms, groups)
    contexts = {k: {} for k in EVENTS}
    for policy, group in groups.items():
        for kind in EVENTS:
            totals = Counter()
            choices = Counter()
            for row in group:
                stats = row["contexts"].get(kind, {}).copy()
                choices.update(stats.pop("choices", {}))
                totals.update(stats)
            if totals:
                contexts[kind][policy] = dict(totals)
                if choices:
                    contexts[kind][policy]["choices"] = dict(choices)
    return {
        "schema": SCHEMA,
        "evidence": {key: counts[key] for key in ("eligible", "partial", "legacy", "deviation")},
        "revision": hashlib.sha256(encode(ordered).encode()).hexdigest()[:16],
        "completed": len(ordered), "deviations": sum(not r["followed"] for r in ordered),
        "target_cents": TARGET, "hits": sum(r["profit"] >= TARGET for r in ordered),
        "champion": champion, "reason": reason, "arms": arms, "by_kind": contexts,
    }


def assign(snapshot):
    champion = snapshot["champion"]
    alternative = TRIAL if champion == BASE else BASE
    odds = 2 if snapshot["reason"].startswith("collect:") else 5
    return alternative if secrets.randbelow(odds) == 0 else champion
