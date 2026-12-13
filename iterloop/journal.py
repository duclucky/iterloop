"""One private journal per operator. No account or browser data."""

from contextlib import closing, contextmanager
import os
from pathlib import Path
import sqlite3
from uuid import uuid4

from . import board
from .board import encode, parse
from .policy import BUNDLES, CHOICES, LIMIT, TARGET, fields, integer, recommend, require, verify


def private_dir(path):
    path = Path(path).expanduser()
    require(path.is_absolute(), "use an absolute private directory")
    path = path.resolve()
    checkout = Path(__file__).resolve().parents[1]
    require(not path.is_relative_to(checkout)
            and not any((p / ".git").exists() for p in (path, *path.parents)),
            "keep private storage outside repositories")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def locations():
    home = private_dir(os.environ.get("ITERLOOP_HOME", Path.home() / ".iterloop"))
    shared = private_dir(os.environ.get("ITERLOOP_BOARD", home / "board"))
    require(not home.is_relative_to(shared), "do not share the private journal")
    return home, shared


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
    if not closing_run:
        require(not published(run), "result already published; retry finish with same ledger")
    return run


def published(run):
    return (Path(run["board_path"]) / (run["id"] + ".json")).exists()


def last(db, run):
    return db.execute("SELECT * FROM steps WHERE run=? ORDER BY seq DESC LIMIT 1",
                      (run["id"],)).fetchone()


def outstanding(db, run):
    rows = db.execute("SELECT * FROM steps WHERE run=? AND pending=0 ORDER BY seq", (run["id"],))
    for row in rows:
        entry = parse(row["entry"])
        if entry["after"].get("delayed") and "receipt" not in entry:
            yield {"token": row["token"], "step": row["seq"], "day": row["day"]}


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
    return {
        "active": True, "run": run["id"], "policy": run["policy"],
        "schema": snap.get("schema", board.LEGACY),
        "awaiting_receipts": list(outstanding(db, run)),
        "assignment": snap.get("assignment"),
        "retry_finish": published(run),
        "revision": snap["revision"], "steps": step["seq"] if step else 0,
        "last": entry,
        "pending": step["token"] if step and step["pending"] else None,
    }


def start(db, shared):
    require(not active(db), "run already active; check status")
    snap = board.aggregate(board.read_board(shared))
    run_id = uuid4().hex
    policy = board.assign(snap)
    snap["assignment"] = board.assign_experiment(snap, policy)
    db.execute("INSERT INTO runs VALUES(?,?,?,'active',NULL,?)",
               (run_id, encode(snap), policy, str(shared)))
    return {"run": run_id, "policy": policy, "board": snap}


def advise(db, state):
    run = current(db)
    step = last(db, run)
    require(not step or not step["pending"], "pending action; check status, never repeat blindly")
    snapshot = parse(run["snapshot"])
    if snapshot.get("schema") != board.SCHEMA and type(state) is dict:
        require(state.get("kind") not in BUNDLES and "customer_type" not in state,
                "finish the earlier journal using its original observation format")
    advice = recommend(state, run["policy"], snapshot)
    require(not step or state["day"] >= step["day"], "day moved backwards")
    seq = step["seq"] + 1 if step else 1
    token = uuid4().hex
    entry = {"before": state, "advice": advice}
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
    else:
        fields(intent, ("action",))
        require(intent["action"] in state["actions"], "action not offered")
    entry["attempt"] = intent
    db.execute("UPDATE steps SET entry=? WHERE run=? AND seq=?",
               (encode(entry), step["run"], step["seq"]))
    return {"step": step["seq"], "marked": True}


def confirm(db, token, result):
    run = current(db)
    step, entry = pending_step(db, run, token)
    effect = verify(entry["before"], entry["advice"], result)
    if "attempt" in entry:
        require(all(result[k] == v for k, v in entry["attempt"].items()),
                "result conflicts with marked attempt; stop and reconcile")
    if result.get("delayed"):
        require(parse(run["snapshot"]).get("schema") == board.SCHEMA,
                "delayed receipts require a new v4 journal")
    entry.update(after=result, effect=effect)
    db.execute("UPDATE steps SET entry=?, pending=0 WHERE run=? AND seq=?",
               (encode(entry), step["run"], step["seq"]))
    return dict(effect, receipt_token=token) if result.get("delayed") else effect


def receipt(db, token, data):
    run = current(db)
    step = db.execute("SELECT * FROM steps WHERE run=? AND token=? AND pending=0",
                      (run["id"], token)).fetchone()
    require(step is not None, "no confirmed step for this token")
    entry = parse(step["entry"])
    require(entry["after"].get("delayed") and "receipt" not in entry,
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
    fields(ledger, ("profit", "sold", "held", "other"))
    for value in ledger.values():
        integer(value, -LIMIT)
    total = ledger["sold"] + ledger["held"] + ledger["other"]
    require(abs(total - ledger["profit"]) <= 1, "recheck closing ledger; do not deduct fees twice")
    entries = db.execute("SELECT entry FROM steps WHERE run=? ORDER BY seq", (run_id,))
    # Existing journals must retry publication with the original wire format.
    snapshot = parse(run["snapshot"])
    schema = snapshot.get("schema", board.LEGACY)
    row = board.summarize(run_id, run["policy"], ledger["profit"],
                          (parse(entry[0]) for entry in entries),
                          attested=all_decisions, schema=schema, assignment=snapshot.get("assignment"))
    # The local transaction may be retried after a crash; publication is immutable.
    board.publish(shared, row)
    db.execute("UPDATE runs SET state='closed', summary=? WHERE id=?",
               (encode(row), run_id))
    return {"run": run_id, "profit": ledger["profit"], "hit": ledger["profit"] >= TARGET,
            "eligible_for_policy": board.evidence(row) == "eligible",
            "evidence": board.evidence(row), "coverage": row.get("coverage"),
            "contexts": row["contexts"]}


def exclude(db, run_id):
    require(current(db)["id"] == run_id, "wrong run")
    db.execute("UPDATE runs SET state='excluded' WHERE id=?", (run_id,))
    return {"excluded": run_id}
