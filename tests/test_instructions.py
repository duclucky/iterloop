"""Check the public operator contract against the offline CLI."""

import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from iterloop import board, journal, policy
from iterloop.__main__ import parser


class ProtocolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(__file__).resolve().parents[1]
        cls.protocol = board.parse((cls.root / "iterloop/agent.json").read_bytes())

    def test_offline_read_from_other_directory_does_not_open_storage(self):
        with TemporaryDirectory() as tmp:
            env = dict(os.environ, PYTHONPATH=str(self.root), ITERLOOP_HOME=tmp,
                       ITERLOOP_BOARD=str(Path(tmp) / "private"))
            data = subprocess.check_output([sys.executable, "-B", "-m", "iterloop", "instructions"],
                                           env=env, cwd=tmp)
            self.assertEqual(json.loads(data), self.protocol)
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_all_states_reachable_and_commands_parse(self):
        workflow = self.protocol["workflow"]
        states = workflow["states"]
        commands = self.protocol["cli"]["commands"]
        cli = parser()
        for name, spec in commands.items():
            args = cli.parse_args(spec["argv"])
            self.assertEqual(args.cmd, "finish" if name == "finish_complete" else name)
            if "stdin" in spec:
                self.assertIn(spec["stdin"], self.protocol["inputs"])
        pending = [workflow["entry"]]
        seen = set()
        while pending:
            name = pending.pop()
            if name in seen:
                continue
            seen.add(name)
            state = states[name]
            if "command" in state:
                self.assertIn(state["command"], commands)
            if state.get("terminal"):
                self.assertEqual(name, "stop")
                continue
            self.assertTrue(state["next"])
            pending.extend(edge["to"] for edge in state["next"])
        self.assertEqual(seen, set(states))
        self.assertEqual(workflow["entry"], "permission")
        self.assertEqual(self.protocol["safety"]["default"], "offline_only")
        self.assertEqual(self.protocol["objective"]["target"], policy.TARGET)
        self.assertEqual(self.protocol["board_schema"], board.SCHEMA)

    def test_protocol_is_pinned_privately_on_new_journals_only(self):
        with TemporaryDirectory() as tmp, journal.journal(Path(tmp)) as db:
            shared = Path(tmp) / "board"
            shared.mkdir()
            run = journal.start(db, shared)
            self.assertEqual(run["board"]["protocol"], self.protocol["protocol"])
            self.assertEqual(journal.status(db)["protocol"], self.protocol["protocol"])
            original = dict(run["board"])
            del original["protocol"]
            db.execute("UPDATE runs SET snapshot=?", (board.encode(original),))
            self.assertIsNone(journal.status(db)["protocol"])
            self.assertNotIn("protocol", board.aggregate([]))

    def test_event_and_trade_vocabulary_matches_policy(self):
        observation = self.protocol["inputs"]["observation"]
        events = observation["event"]["kinds"]
        self.assertEqual({kind: tuple(spec["codes"]) for kind, spec in events.items()},
                         policy.CHOICES)
        self.assertEqual(set(observation["trade"]["kinds"]), set(policy.KINDS))
        self.assertEqual(tuple(observation["trade"]["customer_types"]), policy.CUSTOMERS)

    def test_recovery_has_no_replay_transition(self):
        states = self.protocol["workflow"]["states"]
        paths = {name: [edge["to"] for edge in spec.get("next", [])]
                 for name, spec in states.items()}
        self.assertEqual([k for k in paths if "act" in paths[k]], ["attempt"])
        self.assertEqual({k for k in paths if "attempt" in paths[k]}, {"advise", "advance"})
        self.assertEqual(set(paths["reconcile"]), {"stop", "confirm", "advance", "exclude"})
        self.assertEqual(states["advance"]["command"], "advance")
        self.assertEqual(set(paths["advance"]), {"attempt", "stop"})
        self.assertEqual(paths["exclude"], ["stop"])
        self.assertEqual(states["reconcile"]["command"], "status")
        self.assertEqual(states["attempt"]["command"], "attempt")
        scenario = self.protocol["synthetic_only"]["uncertain_purchase"]
        for path in (scenario["unresolved_path"], scenario["if_later_independently_verified"]["path"],
                     scenario["if_permanently_unverifiable_and_explicitly_abandoned"]):
            for current, following in zip(path, path[1:]):
                self.assertIn(following, paths[current])

    def test_decline_needs_visible_evidence_even_when_totals_match(self):
        case = self.protocol["synthetic_only"]["uncertain_decline"]
        checks = self.protocol["inputs"]["result"]["decline_evidence"]
        self.assertIn("unchanged cash or stock", checks["insufficient"])
        self.assertEqual(case["unresolved_path"][-2:], ["reconcile", "stop"])
        self.assertEqual(case["additional_ui_inputs"], 0)
        with TemporaryDirectory() as tmp, journal.journal(Path(tmp)) as db:
            shared = Path(tmp) / "board"
            shared.mkdir()
            journal.start(db, shared)
            token = journal.advise(db, case["before"])["pending"]
            journal.attempt(db, token, case["intent"])
            with self.assertRaises(ValueError):
                journal.attempt(db, token, case["intent"])
            self.assertEqual(journal.status(db)["pending"], token)
            verified = case["if_later_independently_verified"]
            self.assertEqual(verified["path"], ["status", "reconcile", "confirm"])
            effect = journal.confirm(db, token, verified["result"])
            self.assertEqual(effect["delta_cash"], 0)
            self.assertIsNone(journal.status(db)["pending"])

    def test_examples_round_trip_in_isolated_journal(self):
        examples = self.protocol["synthetic_only"]
        with TemporaryDirectory() as tmp, journal.journal(Path(tmp)) as db:
            shared = Path(tmp) / "board"
            shared.mkdir()
            run = journal.start(db, shared)
            for kind in ("trade", "event", *policy.BUNDLES):
                example = examples[kind]
                step = journal.advise(db, example["before"])
                if kind in policy.BUNDLES:
                    self.assertEqual(step["suggested_choice"], example["after"]["choice"])
                intent = {k: v for k, v in example["after"].items() if k in ("action", "choice")}
                journal.attempt(db, step["pending"], intent)
                result = journal.confirm(db, step["pending"], example["after"])
                if kind == "event":
                    journal.receipt(db, result["receipt_token"], examples["receipt"])
            result = journal.finish(db, shared, run["run"], examples["ledger"])
            self.assertEqual(result["evidence"], "partial")
            self.assertEqual(result["contexts"]["auction"]["net"], examples["receipt"]["net"])
            for kind in policy.BUNDLES:
                self.assertEqual(result["contexts"][kind]["choices"],
                                 {examples[kind]["after"]["choice"]: 1})

    def test_ledger_without_observations_archives_empty_journal(self):
        edges = self.protocol["workflow"]["states"]["observe"]["next"]
        self.assertEqual(edges[0], {"when": "Closing ledger visible and status.steps == 0",
                                    "to": "exclude"})
        with TemporaryDirectory() as tmp, journal.journal(Path(tmp)) as db:
            shared = Path(tmp) / "board"
            shared.mkdir()
            run = journal.start(db, shared)
            self.assertEqual(journal.status(db)["steps"], 0)
            journal.exclude(db, run["run"])
            self.assertFalse(journal.status(db)["active"])
            self.assertEqual(board.read_board(shared), [])
