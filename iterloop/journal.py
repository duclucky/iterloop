"""One private journal per operator. No account or browser data."""

from contextlib import closing, contextmanager
import os
from pathlib import Path
import secrets
import sqlite3
from uuid import uuid4

from . import PROTOCOL, board
from .board import encode, parse
from .policy import BASE, BUNDLES, BUYERS, BUYERS_V1, BUYER_ARMS, CAPITAL_TRIALS, CHOICES, EXIT_TRIALS
from .policy import ENTRY, ENTRY_ARMS, FREE_REFUSALS, LIMIT, RISK, TARGET, TRIAL
from .policy import fields, integer, lot_key, recommend, require, reserve, verify


def private_dir(path, *, create=True):
    path = Path(path).expanduser()
    require(path.is_absolute(), "use an absolute private directory")
    path = path.resolve()
    checkout = Path(__file__).resolve().parents[1]
    require(not path.is_relative_to(checkout)
            and not any((p / ".git").exists() for p in (path, *path.parents)),
            "keep private storage outside repositories")
    if create:
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def private_home(*, create=True):
    return private_dir(os.environ.get("ITERLOOP_HOME", Path.home() / ".iterloop"), create=create)


def locations():
    home = private_home()
    shared = private_dir(os.environ.get("ITERLOOP_BOARD", home / "board"))
    require(not home.is_relative_to(shared), "do not share the private journal")
    return home, shared


@contextmanager
def read_journal():
    path = private_home(create=False) / "journal.sqlite"
    require(path.is_file(), "study requires an existing private journal")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        yield db


@contextmanager
def journal(home):
    with closing(sqlite3.connect(home / "journal.sqlite")) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS runs(
            id TEXT PRIMARY KEY, snapshot TEXT, policy TEXT, state TEXT, summary TEXT,
            board_path TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS steps(
            run TEXT, seq INTEGER, token TEXT, day INTEGER, entry TEXT, pending INTEGER,
            PRIMARY KEY(run, seq))""")
        yield db


def active(db):
    return db.execute("SELECT * FROM runs WHERE state='active'").fetchone()


def current(db, *, closing_run=False):
    run = active(db)
    require(run is not None, "no active journal")
    require(parse(run["snapshot"]).get("risk_trial") != BUYERS_V1,
            "buyers-v1 is read-only here; use the original pinned client")
    if not closing_run:
        require(not published(run), "result already published; retry finish with same ledger")
    return run


def published(run):
    return (Path(run["board_path"]) / (run["id"] + ".json")).exists()


def last(db, run):
    return db.execute("SELECT * FROM steps WHERE run=? ORDER BY seq DESC LIMIT 1",
                      (run["id"],)).fetchone()


def unresolved(db, run):
    receipts, gaps, counters = [], [], []
    awaiting = None
    rows = db.execute("SELECT * FROM steps WHERE run=? AND pending=0 ORDER BY seq", (run["id"],))
    for row in rows:
        entry = parse(row["entry"])
        if awaiting is not None:
            if entry.get("counter_step") != awaiting or "attempt" not in entry:
                counters.append(awaiting)
            awaiting = None
        if entry.get("after", {}).get("outcome") in ("improved", "retained"):
            awaiting = row["seq"]
        if "gap" in entry:
            gaps.append({"step": row["seq"], "kind": entry["before"]["kind"], **entry["gap"]})
        elif entry["after"].get("delayed") and "receipt" not in entry:
            receipts.append({"token": row["token"], "step": row["seq"], "day": row["day"]})
    if awaiting is not None:
        counters.append(awaiting)
    return receipts, gaps, counters


def counter_open(entry):
    return (entry.get("after", {}).get("outcome") in ("improved", "retained")
            and all(entry["before"][k] == entry["after"][k] for k in ("stock", "cash")))


def linkable_counter(snapshot, entry):
    return (snapshot.get("schema") == board.SCHEMA and entry.get("attempt") == {"action": "haggle"}
            and counter_open(entry))


def status(db):
    run = active(db)
    if not run:
        latest = db.execute("SELECT id, state FROM runs ORDER BY rowid DESC LIMIT 1").fetchone()
        return {"active": False, "latest": dict(latest) if latest else None}
    step = last(db, run)
    snap = parse(run["snapshot"])
    entry = parse(step["entry"]) if step else None
    if step and step["pending"] and entry["before"]["kind"] in CHOICES:
        # A pending v1 review predates choice codes; retain its original token.
        entry["advice"].setdefault("choice_codes", CHOICES[entry["before"]["kind"]])
    receipts, gaps, counters = unresolved(db, run)
    return {
        "active": True, "run": run["id"], "policy": run["policy"],
        "schema": snap.get("schema", board.LEGACY),
        "protocol": snap.get("protocol"),
        "unresolved_counters": counters,
        "awaiting_receipts": receipts, "unverified_steps": gaps,
        "awaiting_counter": step["token"] if entry and linkable_counter(snap, entry) else None,
        "assignment": snap.get("assignment"),
        "risk_trial": snap.get("risk_trial"),
        "buyer_arm": snap.get("buyer_arm"),
        "entry_arm": snap.get("entry_arm"),
        "retry_finish": published(run),
        "revision": snap["revision"], "steps": step["seq"] if step else 0,
        "last": entry,
        "pending": step["token"] if step and step["pending"] else None,
    }


def start(db, shared, *, risk_trial=False, buyer_trial=False, entry_trial=False):
    require(sum((buyer_trial, risk_trial, entry_trial)) <= 1, "choose just one trial")
    require(not active(db), "run already active; check status")
    snap = board.aggregate(board.read_board(shared), include_diagnostics=False)
    snap["protocol"] = PROTOCOL
    run_id = uuid4().hex
    if entry_trial:
        policy = BASE
        snap.update(risk_trial=ENTRY, entry_arm=secrets.choice(ENTRY_ARMS), assignment=None)
    elif buyer_trial:
        policy = BASE
        snap.update(risk_trial=BUYERS, buyer_arm=secrets.choice(BUYER_ARMS), assignment=None)
    elif risk_trial:
        policy = secrets.choice((BASE, TRIAL))
        snap.update(risk_trial=RISK, assignment=None)
    else:
        policy = board.assign(snap)
        snap["assignment"] = board.assign_experiment(snap, policy)
    db.execute("INSERT INTO runs VALUES(?,?,?,'active',NULL,?)",
               (run_id, encode(snap), policy, str(shared)))
    return {"run": run_id, "policy": policy, "board": snap}


def advise(db, state):
    run = current(db)
    step = last(db, run)
    require(not step or not step["pending"], "pending action; check status, never repeat blindly")
    previous = parse(step["entry"]) if step else {}
    snapshot = parse(run["snapshot"])
    if type(state) is dict and "counter_token" in state:
        state = state.copy()
        token = state.pop("counter_token")
        require(linkable_counter(snapshot, previous) and token == step["token"],
                "expected the immediately preceding marked counter")
        before = previous["before"]
        customer = before.get("customer_type", "unknown")
        require(customer == "unknown" or state.get("customer_type", "unknown") in ("unknown", customer),
                "counter customer category changed")
        require(all(state.get(k) == before[k] for k in ("kind", "day", "cash", "stock", "reference"))
                and state.get("profit") == previous["after"]["profit"]
                and state.get("actions") in (["accept", "pass"], ["pass", "accept"]),
                "counter must match the same offer without another haggle")
        integer(state.get("quote"), 1)
        gain = (before["quote"] - state["quote"]) * (1 if before["kind"] == "buy" else -1)
        improved = previous["after"]["outcome"] == "improved"
        require(gain > 0 if improved else gain == 0, "quote contradicts the counter outcome")
        if snapshot.get("risk_trial") in EXIT_TRIALS and before["kind"] == "sell":
            terms = state.get("exit", {})
            require(type(terms) is dict and all(
                terms.get(k) == before.get("exit", {}).get(k) for k in ("lot_card", "hold_value")
            ), "preserve the same card and holding evidence through a counter")
        return _reserve(db, run, step, state, counter_step=step["seq"])
    require(not linkable_counter(snapshot, previous),
            "link the verified follow-up with counter_token")
    require(not (snapshot.get("risk_trial") == ENTRY and counter_open(previous)
                 and previous["before"]["kind"] == "buy"),
            "unmarked buy counter; stop rather than treat its follow-up as a new offer")
    return _reserve(db, run, step, state)


def lot_purchase(entry):
    before, after = entry["before"], entry.get("after", {})
    return ((before["kind"] == "wholesale" and after.get("choice") in ("lot", "best_two"))
            or (before["kind"] == "lot" and after.get("action") == "accept"))


def available_lot_price(db, run_id, card):
    seq, position = lot_key(card)
    rows = db.execute("SELECT seq, entry FROM steps WHERE run=? AND seq>=? ORDER BY seq",
                      (run_id, seq))
    first = next(rows, None)
    require(first and first["seq"] == seq, "unknown purchase step")
    purchase = parse(first["entry"])
    require(lot_purchase(purchase) and
            position <= purchase["after"]["stock"] - purchase["before"]["stock"],
            "no such card in that purchase")
    for row in rows:
        entry = parse(row["entry"])
        require(entry["before"].get("exit", {}).get("lot_card") != card or
                entry.get("after", {}).get("outcome") != "settled", "card already sold")
    if "lot_prices" in purchase:
        return purchase["lot_prices"][position - 1]


def release_used(db, run_id):
    rows = db.execute("SELECT entry FROM steps WHERE run=? AND pending=0", (run_id,))
    for row in rows:
        entry = parse(row["entry"])
        if lot_purchase(entry) and entry["after"]["cash"] < reserve(entry["before"]["cash"]):
            return True
    return False


def buyer_used(db, run_id):
    # A gap spends the opportunity too, regardless of the marked choice.
    rows = db.execute("SELECT entry FROM steps WHERE run=? AND pending=0", (run_id,))
    return any(parse(row["entry"])["advice"].get("traffic", {}).get("eligible") for row in rows)


def _reserve(db, run, step, state, *, counter_step=None):
    snapshot = parse(run["snapshot"])
    if snapshot.get("schema") != board.SCHEMA and type(state) is dict:
        require(state.get("kind") not in BUNDLES and "customer_type" not in state,
                "finish the earlier journal using its original observation format")
    bulk = type(state) is dict and state.get("kind") in ("lot", "wholesale")
    used = bulk and snapshot.get("risk_trial") in CAPITAL_TRIALS and release_used(db, run["id"])
    staff = type(state) is dict and state.get("kind") == "staff" and snapshot.get("risk_trial") == BUYERS
    advice = recommend(state, run["policy"], snapshot, release_used=used,
                       linked_buy=counter_step is not None and state["kind"] == "buy",
                       buyer_used=staff and buyer_used(db, run["id"]))
    if "lot_card" in state.get("exit", {}):
        price = available_lot_price(db, run["id"], state["exit"]["lot_card"])
        advice["exit_analysis"]["lot_price"] = price
    require(not step or state["day"] >= step["day"], "day moved backwards")
    seq = step["seq"] + 1 if step else 1
    token = uuid4().hex
    entry = {"before": state, "advice": advice}
    if counter_step is not None:
        entry["counter_step"] = counter_step
    db.execute("INSERT INTO steps VALUES(?,?,?,?,?,1)",
               (run["id"], seq, token, state["day"], encode(entry)))
    return {"step": seq, "pending": token, **advice}


def pending_step(db, run, token):
    step = last(db, run)
    require(step and step["pending"] and step["token"] == token, "no matching pending step")
    return step, parse(step["entry"])


def attempt(db, token, intent):
    step, entry = pending_step(db, current(db), token)
    require("attempt" not in entry, "attempt already marked; do not act again, check status")
    state = entry["before"]
    if state["kind"] in CHOICES:
        fields(intent, ("action", "choice"))
        require(intent["action"] == "review" and intent["choice"] in CHOICES[state["kind"]],
                "expected review and a known choice for this event")
        if entry["advice"].get("no_hire"):
            require(intent["choice"] == "decline", "no hires in either entry arm")
        if "traffic" in entry["advice"]:
            require(intent["choice"] in ("decline", entry["advice"]["suggested_choice"]),
                    "only one eligible buyer hire in the hire arm; otherwise decline")
    else:
        fields(intent, ("action",))
        require(intent["action"] in state["actions"], "action not offered")
    entry["attempt"] = intent
    db.execute("UPDATE steps SET entry=? WHERE run=? AND seq=?",
               (encode(entry), step["run"], step["seq"]))
    return {"step": step["seq"], "marked": True}


def free_gap(entry, data):
    before = entry["before"]
    intent = entry.get("attempt", {})
    choice = FREE_REFUSALS.get(before["kind"])
    require(choice is not None and intent == {"action": "review", "choice": choice},
            "only a marked free menu refusal can advance unverified")
    require("feasible" not in before or choice in before["feasible"], "choice was not feasible")
    fields(data, ("new_event", "no_cost", "delivered", "next"))
    require(data["new_event"] is True and data["no_cost"] is True,
            "verify a distinct decision and free terms, not the outcome")
    delivered, state = data["delivered"], data["next"]
    integer(delivered)
    require(type(state) is dict and state.get("kind") not in (before["kind"], "opening", "other"),
            "need a distinct, recognized next event")
    require(state.get("cash") == before["cash"] and state.get("stock") == before["stock"] + delivered,
            "unexplained cash or stock change")
    if delivered:
        integer(state.get("day"), before["day"] + 1, 1260)
    return {"next_day": state.get("day"), "delivered": delivered}


def buyer_gap(snapshot, entry, data):
    fields(data, ("new_event", "unverified_buyer_attempt", "next"))
    require(data["new_event"] is True and data["unverified_buyer_attempt"] is True,
            "verify a distinct decision after one unconfirmed buyer attempt")
    before, advice = entry["before"], entry["advice"]
    require(snapshot.get("risk_trial") == BUYERS and snapshot.get("buyer_arm") == "hire"
            and before["kind"] == "staff" and advice.get("traffic", {}).get("eligible")
            and advice.get("suggested_choice") == "buyers"
            and entry.get("attempt") == {"action": "review", "choice": "buyers"},
            "requires a marked eligible buyer attempt in the buyers-v2 hire arm")
    state = data["next"]
    require(type(state) is dict and state.get("kind") == "sell", "expected a new single-card bid")
    integer(state.get("day"), before["day"] + 1, 1260)
    require(state.get("stock") == before["stock"]
            and state.get("cash") == before["cash"] - before["traffic"]["fee"],
            "cash change or stock does not match the narrow buyer gap")
    return {"next_day": state["day"], "unattributed_cash_change": state["cash"] - before["cash"]}


def advance(db, token, data):
    """Record a coverage gap and reserve the distinct next decision atomically."""
    run = current(db)
    step, entry = pending_step(db, run, token)
    snapshot = parse(run["snapshot"])
    require(snapshot.get("schema") == board.SCHEMA, "advance requires a v4 journal")
    if type(data) is dict and "unverified_buyer_attempt" in data:
        entry["gap"] = buyer_gap(snapshot, entry, data)
    else:
        entry["gap"] = free_gap(entry, data)
    state = data["next"]
    advice = _reserve(db, run, step, state)
    db.execute("UPDATE steps SET entry=?, pending=0 WHERE run=? AND seq=?",
               (encode(entry), step["run"], step["seq"]))
    return {"unverified_step": step["seq"], "eligible_for_policy": False, **advice}


def confirm(db, token, result):
    run = current(db)
    step, entry = pending_step(db, run, token)
    snapshot = parse(run["snapshot"])
    if snapshot.get("risk_trial") in CAPITAL_TRIALS and type(result) is dict and "isolated_worth" in result:
        result = result.copy()
        entry["isolated_worth"] = result.pop("isolated_worth")
    if snapshot.get("risk_trial") in EXIT_TRIALS and type(result) is dict and "lot_prices" in result:
        result = result.copy()
        entry["lot_prices"] = result.pop("lot_prices")
    effect = verify(entry["before"], entry["advice"], result)
    if "attempt" in entry:
        require(all(result[k] == v for k, v in entry["attempt"].items()),
                "result conflicts with marked attempt; stop and reconcile")
    if result.get("delayed"):
        require(snapshot.get("schema") == board.SCHEMA,
                "delayed receipts require a new v4 journal")
    entry.update(after=result, effect=effect)
    if "isolated_worth" in entry:
        require("attempt" in entry and (lot_purchase(entry) or result["outcome"] == "settled"),
                "isolated worth requires a marked, verified trade")
        worth = entry["isolated_worth"]
        fields(worth, ("before", "after"))
        integer(worth["before"], 1)
        integer(worth["after"])
    if "lot_prices" in entry:
        prices = entry["lot_prices"]
        require(lot_purchase(entry) and type(prices) is list and
                len(prices) == result["stock"] - entry["before"]["stock"],
                "expected one displayed Lot price per purchased card")
        for price in prices:
            integer(price)
        require(sum(prices) == -effect["delta_cash"], "Lot prices must reconcile to the debit")
    db.execute("UPDATE steps SET entry=?, pending=0 WHERE run=? AND seq=?",
               (encode(entry), step["run"], step["seq"]))
    if linkable_counter(snapshot, entry):
        return dict(effect, counter_token=token)
    return dict(effect, receipt_token=token) if result.get("delayed") else effect


def receipt(db, token, data):
    run = current(db)
    step = db.execute("SELECT * FROM steps WHERE run=? AND token=? AND pending=0",
                      (run["id"], token)).fetchone()
    require(step is not None, "no confirmed step for this token")
    entry = parse(step["entry"])
    require(entry.get("after", {}).get("delayed") and "receipt" not in entry,
            "step is not awaiting a receipt")
    fields(data, ("day", "net"))
    integer(data["day"], step["day"], 1260)
    integer(data["net"])
    entry["receipt"] = data
    db.execute("UPDATE steps SET entry=? WHERE run=? AND seq=?",
               (encode(entry), step["run"], step["seq"]))
    return {"step": step["seq"], "received": True}


def finish(db, shared, run_id, ledger, *, all_decisions=False):
    run = current(db, closing_run=True)
    require(run["id"] == run_id, "wrong run")
    require(str(shared) == run["board_path"], "restore original board directory before closing")
    step = last(db, run)
    require(step and not step["pending"], "missing or unresolved observations")
    snapshot = parse(run["snapshot"])
    risk_trial = snapshot.get("risk_trial")
    unsold = None
    if risk_trial in EXIT_TRIALS and type(ledger) is dict and "unsold_lot_cards" in ledger:
        ledger = ledger.copy()
        unsold = ledger.pop("unsold_lot_cards")
        require(type(unsold) is list and len(set(map(lot_key, unsold))) == len(unsold),
                "expected distinct itemized unsold cards")
        for card in unsold:
            available_lot_price(db, run_id, card)
    fields(ledger, ("profit", "sold", "held", "other"))
    for value in ledger.values():
        integer(value, -LIMIT)
    total = ledger["sold"] + ledger["held"] + ledger["other"]
    require(abs(total - ledger["profit"]) <= 1, "recheck closing ledger; do not deduct fees twice")
    entries = db.execute("SELECT entry FROM steps WHERE run=? ORDER BY seq", (run_id,))
    # Existing journals must retry publication with the original wire format.
    schema = snapshot.get("schema", board.LEGACY)
    attested = all_decisions and not risk_trial
    if attested and schema == board.SCHEMA and "protocol" in snapshot:
        _, _, counters = unresolved(db, run)
        attested = not counters
    # Neither arm is the standard parent strategy, even with complete observation.
    row = board.summarize(run_id, run["policy"], ledger["profit"],
                          (parse(entry[0]) for entry in entries),
                          attested=attested, schema=schema,
                          parent_policy=risk_trial not in EXIT_TRIALS,
                          assignment=snapshot.get("assignment"))
    # The local transaction may be retried after a crash; publication is immutable.
    board.publish(shared, row)
    if risk_trial in EXIT_TRIALS:
        row = dict(row, closing_ledger=ledger, unsold_lot_cards=unsold)
    db.execute("UPDATE runs SET state='closed', summary=? WHERE id=?",
               (encode(row), run_id))
    return {"run": run_id, "profit": ledger["profit"], "hit": ledger["profit"] >= TARGET,
            "eligible_for_policy": board.evidence(row) == "eligible",
            "evidence": board.evidence(row), "coverage": row.get("coverage"),
            "risk_trial": risk_trial, "contexts": row["contexts"]}


def exclude(db, run_id):
    require(current(db)["id"] == run_id, "wrong run")
    db.execute("UPDATE runs SET state='excluded' WHERE id=?", (run_id,))
    return {"excluded": run_id}
