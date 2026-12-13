"""Run with python3 -m iterloop. The demo never opens a journal or board."""

import argparse
import json
import os
import sqlite3
import sys

from . import board, journal
from .policy import BASE, TRIAL, recommend, verify


def demo():
    state = {"day": 12, "cash": 80000, "stock": 3, "profit": 0,
             "kind": "buy", "quote": 9500, "reference": 10000,
             "actions": ["accept", "haggle", "pass"]}
    empty = board.aggregate([])
    choice = recommend(state, BASE, empty)
    effect = verify(state, choice, {"cash": 70500, "stock": 4, "profit": 490,
                                    "action": "accept", "outcome": "settled"})
    # Synthetic cohorts exercise the selector only. No publishable run records.
    groups = {
        policy: [{"run": str(i), "profit": profit, "contexts": {"buy": {"triggers": 1}}}
                 for i in range(40)]
        for policy, profit in ((BASE, 15000), (TRIAL, 25000))
    }
    stats = {p: board.metrics(rows) for p, rows in groups.items()}
    winner, reason = board.evaluate(stats, groups)
    return {"source": "synthetic only; no ranked results or disk writes",
            "example": state, "cold_start": choice, "observed": effect,
            "illustrative_arms": stats, "selector": reason,
            "later_action": recommend(state, winner, empty)["action"]}


def parser():
    cli = argparse.ArgumentParser(prog="python3 -m iterloop", description=__doc__)
    commands = cli.add_subparsers(dest="cmd", required=True)
    commands.add_parser("demo", help="isolated example, no persistent state")
    commands.add_parser("board", help="latest private aggregate")
    commands.add_parser("status", help="local run, last step and pending token")
    start = commands.add_parser("start", allow_abbrev=False,
                                help="pin a private snapshot; never starts a game")
    start.add_argument("--authorized-ranked", required=True, action="store_true",
                       help="attest fresh permission and signed-in normal ranked interface")
    commands.add_parser("advise", help="read one visible observation as JSON on stdin")
    confirm = commands.add_parser("confirm", help="read verified post-action JSON on stdin")
    confirm.add_argument("token")
    finish = commands.add_parser("finish", allow_abbrev=False,
                                 help="read a verified closed ledger as JSON on stdin")
    finish.add_argument("run")
    finish.add_argument("--closed-ranked", required=True, action="store_true",
                        help="attest a completed, verified normal ranked result")
    finish.add_argument("--all-decisions", action="store_true",
                        help="attest uninterrupted logging of every decision from opening to close")
    exclude = commands.add_parser("exclude", help="archive an unverifiable run locally")
    exclude.add_argument("run")
    return cli


def execute(args):
    if args.cmd == "demo":
        return demo()
    home, shared = journal.locations()
    if args.cmd == "board":
        return board.aggregate(board.read_board(shared))
    if args.cmd in ("advise", "confirm", "finish"):
        raw = sys.stdin.read(65537)
        if len(raw) > 65536:
            raise ValueError("input too long")
        data = board.parse(raw)
    with journal.journal(home) as db:
        if args.cmd == "status":
            return journal.status(db)
        if args.cmd == "start":
            return journal.start(db, shared)
        if args.cmd == "advise":
            return journal.advise(db, data)
        if args.cmd == "confirm":
            return journal.confirm(db, args.token, data)
        if args.cmd == "finish":
            return journal.finish(db, shared, args.run, data, all_decisions=args.all_decisions)
        if args.cmd == "exclude":
            return journal.exclude(db, args.run)


def main():
    os.umask(0o077)
    args = parser().parse_args()
    try:
        print(json.dumps(execute(args), indent=2, sort_keys=True))
    except (ValueError, OSError, sqlite3.Error, RecursionError) as exc:
        print(f"Stopped: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
