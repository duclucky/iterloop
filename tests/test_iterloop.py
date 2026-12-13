"""All fixtures are synthetic; no browser, auth or persistent board required."""

import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import UUID

from iterloop import board, journal
from iterloop.policy import BASE, TRIAL, TARGET, recommend, verify

OFFER = dict(day=35, kind="buy", stock=2, cash=50000, quote=9500,
             reference=10000, profit=-12, actions=["accept", "haggle", "pass"])
BOUGHT = dict(cash=40500, stock=3, profit=487, action="accept", outcome="settled")
CLOSE = dict(profit=TARGET, sold=TARGET + 350, held=-150, other=-200)


def row(i, policy=BASE, profit=0, exposed=True):
    stats = dict(seen=2, triggers=int(exposed), improved=0, walked=0, delta=-5,
                 retained=int(exposed and policy == TRIAL))
    opening = dict(seen=1, triggers=0, improved=0, walked=0, retained=0, delta=0,
                   choices={"start": 1})
    return dict(run=UUID(int=i, version=4).hex, schema=board.SCHEMA, policy=policy,
                coverage=dict(attested=True, opening=True, early_trades=1, late_trades=1),
                profit=profit, followed=True, contexts={"buy": stats, "opening": opening})


def cohort():
    return ([row(i) for i in range(40)]
            + [row(i, TRIAL, 20000) for i in range(40, 80)])


class PolicyTests(unittest.TestCase):
    def action(self, policy=BASE, **kw):
        return recommend({**OFFER, **kw}, policy, board.aggregate([]))["action"]

    def test_only_narrow_positive_executable_edge_triggers(self):
        self.assertEqual(self.action(), "accept")
        self.assertEqual(self.action(TRIAL, quote=9200), "haggle")
        self.assertEqual(self.action(TRIAL, quote=9199), "accept")
        self.assertEqual(self.action(TRIAL, actions=["accept", "pass"]), "accept")
        self.assertEqual(self.action(TRIAL, actions=["pass"]), "pass")
        self.assertEqual(self.action(TRIAL, quote=10000), "pass")
        self.assertEqual(self.action(TRIAL, cash=9499), "pass")

    def test_shop_perspective_and_net_amount(self):
        self.assertEqual(self.action(kind="sell"), "pass")
        self.assertEqual(self.action(kind="sell", quote=10500), "accept")
        self.assertEqual(self.action(TRIAL, kind="sell", quote=10500), "haggle")
        self.assertEqual(self.action(TRIAL, kind="lot", actions=["accept", "pass"]), "accept")
        self.assertEqual(self.action(kind="group", actions=["accept", "pass"]), "pass")
        self.assertEqual(self.action(kind="group", quote=10800, actions=["accept", "pass"]),
                         "accept")

    def test_reject_missing_unknown_extra_or_impossible_inputs(self):
        for changes in ({"cash": True}, {"cash": 0.2}, {"day": 1261}, {"stock": -1},
                        {"kind": "sell", "stock": 0}, {"actions": ["accept"]},
                        {"actions": ["pass", "pass"]}, {"actions": ["pass", "other"]},
                        {"kind": "unknown"}, {"name": "not allowed"}, {"reference": None}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.action(**changes)
        with self.assertRaises(ValueError):
            recommend({}, BASE, board.aggregate([]))

    def test_cash_and_stock_must_reconcile(self):
        choice = recommend(OFFER, BASE, board.aggregate([]))
        for partial in ({"stock": 2}, {"stock": 4}, {"cash": 1}, {"action": "pass"},
                        {"action": "haggle", "outcome": "walked"}):
            with self.assertRaises(ValueError):
                verify(OFFER, choice, {**BOUGHT, **partial})
        self.assertEqual(verify(OFFER, choice, BOUGHT)["delta_profit"], 499)

    def test_manual_event_is_not_a_button(self):
        state = dict(day=150, stock=3, cash=20000, profit=120, kind="auction")
        choice = recommend(state, TRIAL, board.aggregate([]))
        self.assertEqual(choice["action"], "review")
        self.assertFalse(choice["trigger"])
        self.assertIn("hold", choice["choice_codes"])
        result = dict(action="review", outcome="verified", stock=3, cash=20000, profit=120)
        for extra in ({}, {"choice": "small"}, {"choice": "free text"},
                      {"choice": "hold", "note": "text"}):
            with self.assertRaises(ValueError):
                verify(state, choice, {**result, **extra})
        self.assertTrue(verify(state, choice, dict(result, choice="hold"))["followed"])
        with self.assertRaises(ValueError):
            verify(OFFER, recommend(OFFER, BASE, board.aggregate([])), dict(BOUGHT, choice="hold"))


class LearningTests(unittest.TestCase):
    def test_partial_and_legacy_scores_never_enter_policy_or_context(self):
        legacy = row(1, profit=TARGET)
        legacy["schema"] = board.LEGACY
        del legacy["coverage"], legacy["contexts"]["opening"]
        rows = [legacy]
        for i, changes in enumerate((dict(opening=False), dict(attested=False),
                                     dict(early_trades=2, late_trades=0),
                                     dict(early_trades=0, late_trades=2)), 2):
            partial = row(i, TRIAL, TARGET)
            partial["coverage"].update(changes)
            rows.append(partial)
        result = board.aggregate(rows)
        self.assertEqual(result["evidence"], dict(partial=4, legacy=1, eligible=0, deviation=0))
        self.assertEqual(result["hits"], 5)
        self.assertEqual(result["arms"], board.aggregate([])["arms"])
        self.assertEqual(result["by_kind"], board.aggregate([])["by_kind"])

    def test_reject_inconsistent_counts_and_unbounded_labels(self):
        for field, value in (("attested", 1), ("opening", "yes"), ("late_trades", 2)):
            bad = row(1)
            bad["coverage"][field] = value
            with self.assertRaises(ValueError):
                board.aggregate([bad])
        for choices in ({"hold": 1}, {"start": 2}, {"start": True}, {"text": 1}, {}):
            bad = row(2)
            bad["contexts"]["opening"]["choices"] = choices
            with self.assertRaises(ValueError):
                board.aggregate([bad])

    def test_cold_start_and_rare_trigger(self):
        self.assertEqual(board.aggregate([])["champion"], BASE)
        rows = cohort()[:40] + [row(i, TRIAL, TARGET, False) for i in range(40, 80)]
        result = board.aggregate(rows)
        self.assertEqual(result["champion"], BASE)
        self.assertEqual(result["arms"][TRIAL]["exposed_runs"], 0)

    def test_order_independent_idempotent_with_conflict_detection(self):
        rows = cohort()
        self.assertEqual(board.aggregate(rows), board.aggregate(list(reversed(rows)) + rows))
        with self.assertRaises(ValueError):
            board.aggregate(rows + [row(1, profit=1)])

    def test_promotion_and_rollback_after_losses(self):
        rows = cohort()
        result = board.aggregate(rows)
        self.assertEqual(result["champion"], TRIAL)
        self.assertEqual(result["by_kind"]["buy"][TRIAL]["retained"], 40)
        with patch("iterloop.board.secrets.randbelow", return_value=1):
            self.assertEqual(board.assign(result), TRIAL)
        rows.extend(row(i, TRIAL, -20000) for i in range(80, 100))
        self.assertEqual(board.aggregate(rows)["champion"], BASE)

    def test_single_jackpot_and_lopsided_splits_do_not_promote(self):
        for winners in ([40], range(40, 80, 2)):
            rows = cohort()[:40] + [row(i, TRIAL, TARGET if i in winners else 0)
                                    for i in range(40, 80)]
            self.assertEqual(board.aggregate(rows)["champion"], BASE)

    def test_windfalls_without_exposure_cannot_drive_promotion(self):
        rows = cohort()[:40]
        rows += [row(i, TRIAL, -100) for i in range(40, 60)]
        rows += [row(i, TRIAL, 12000, exposed=False) for i in range(60, 80)]
        self.assertEqual(board.aggregate(rows)["champion"], BASE)

    def test_target_hit_rate_and_deviations(self):
        rows = cohort()
        rows[1]["profit"] = TARGET
        rows[2]["followed"] = False
        result = board.aggregate(rows)
        self.assertEqual(result["champion"], BASE)
        self.assertEqual(result["completed"], 80)
        self.assertEqual(result["hits"], 1)
        self.assertEqual(result["arms"][BASE]["runs"], 39)

    def test_no_extra_fields_untrusted_sources_or_invalid_counts(self):
        for changes in ({"schema": "guest"}, {"schema": "simulation"}, {"schema": "hidden"},
                        {"schema": "incomplete"}, {"name": "extra"}, {"run": "../"},
                        {"followed": 1}, {"profit": "123"}, {"contexts": {}}):
            with self.assertRaises(ValueError):
                board.aggregate([{**row(1), **changes}])
        bad = row(3)
        bad["contexts"]["buy"]["improved"] = 10
        with self.assertRaises(ValueError):
            board.aggregate([bad])
        with self.assertRaises(ValueError):
            board.parse('{"profit":0,"profit":100}')


class JournalTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.shared = self.home / "board"
        self.shared.mkdir()

    def cli(self, *args, data=None, fail=False):
        env = dict(os.environ, ITERLOOP_HOME=str(self.home), ITERLOOP_BOARD=str(self.shared))
        proc = subprocess.run([sys.executable, "-B", "-m", "iterloop", *args],
                              input=json.dumps(data), text=True, capture_output=True, env=env)
        if fail:
            self.assertNotEqual(proc.returncode, 0)
            self.assertNotIn("Traceback", proc.stderr)
        else:
            self.assertEqual(proc.returncode, 0, proc.stderr)
            return json.loads(proc.stdout)

    def test_demo_and_missing_attestation_cannot_start_or_write(self):
        self.assertEqual(self.cli("demo")["later_action"], "haggle")
        self.cli("start", fail=True)
        self.cli("finish", "unknown", fail=True)
        self.assertEqual(list(self.home.iterdir()), [self.shared])
        self.assertFalse(list(self.shared.iterdir()))

    def test_persistent_cli_roundtrip_and_recovery(self):
        run = self.cli("start", "--authorized-ranked")["run"]
        self.cli("start", "--authorized-ranked", fail=True)
        state = {**OFFER, "day": 105, "actions": ["accept", "pass"]}
        step = self.cli("advise", data=state)
        self.cli("advise", data=state, fail=True)
        self.cli("finish", run, "--closed-ranked", data=CLOSE, fail=True)
        self.cli("confirm", "stale", data=BOUGHT, fail=True)
        self.cli("confirm", step["pending"], data={**BOUGHT, "cash": 1}, fail=True)
        self.assertEqual(self.cli("status")["pending"], step["pending"])
        self.cli("confirm", step["pending"], data=BOUGHT)
        self.cli("confirm", step["pending"], data=BOUGHT, fail=True)
        self.cli("advise", data={**state, "day": 2}, fail=True)
        self.cli("finish", run, "--closed-ranked", data={**CLOSE, "sold": 0}, fail=True)
        self.assertEqual(self.cli("board")["completed"], 0)
        closed = self.cli("finish", run, "--closed-ranked", "--all-decisions", data=CLOSE)
        self.assertTrue(closed["hit"])
        self.assertFalse(closed["eligible_for_policy"])
        self.assertEqual(closed["evidence"], "partial")
        self.assertEqual(self.cli("board")["evidence"]["partial"], 1)
        self.cli("finish", run, "--closed-ranked", data=CLOSE, fail=True)
        self.assertEqual(self.cli("board")["completed"], 1)
        self.assertFalse(self.cli("status")["active"])
        summary = board.read_board(self.shared)[0]
        for field in ("cash", "stock", "day", "token", "actions", "reference", "quote"):
            self.assertNotIn(field, board.encode(summary))

    def test_full_run_requires_attestation_and_stores_manual_choices(self):
        for attested in (False, True):
            run = self.cli("start", "--authorized-ranked")
            for day, kind, choice in ((1, "opening", "start"), (105, "investor", "decline")):
                state = dict(day=day, kind=kind, cash=50000, stock=2, profit=-12)
                token = self.cli("advise", data=state)["pending"]
                result = dict(action="review", outcome="verified", cash=50000, stock=2, profit=-12)
                self.cli("confirm", token, data=result, fail=True)
                self.cli("confirm", token, data=dict(result, choice=choice))
                self.assertEqual(self.cli("status")["last"]["after"]["choice"], choice)
            for day in (630, 631):
                state = dict(OFFER, day=day, actions=["accept", "pass"])
                token = self.cli("advise", data=state)["pending"]
                self.cli("confirm", token, data=BOUGHT)
            flags = ["--all-decisions"] if attested else []
            result = self.cli("finish", run["run"], "--closed-ranked", *flags, data=CLOSE)
            self.assertEqual(result["eligible_for_policy"], attested)
            self.assertEqual(result["contexts"]["investor"]["choices"], {"decline": 1})
        snapshot = self.cli("board")
        self.assertEqual(snapshot["evidence"]["eligible"], 1)
        self.assertEqual(snapshot["by_kind"]["investor"][run["policy"]]["choices"],
                         {"decline": 1})

    def test_new_agent_sees_updates_but_active_snapshot_is_pinned(self):
        with journal.journal(self.home) as db:
            start = journal.start(db, self.shared)
            board.publish(self.shared, row(1))
            self.assertEqual(journal.advise(db, OFFER)["context"], {})
            self.assertEqual(journal.status(db)["revision"], start["board"]["revision"])
            journal.exclude(db, start["run"])
        other = self.home / "second"
        other.mkdir()
        with journal.journal(other) as db:
            journal.start(db, self.shared)
            self.assertEqual(journal.advise(db, OFFER)["context"][BASE]["seen"], 2)
        self.assertEqual(len(board.read_board(self.shared)), 1)

    def test_in_progress_v1_journal_is_not_reclassified_on_upgrade(self):
        with journal.journal(self.home) as db:
            started = journal.start(db, self.shared)
            snapshot = started["board"]
            del snapshot["schema"], snapshot["evidence"]
            db.execute("UPDATE runs SET snapshot=?", (board.encode(snapshot),))
            before = dict(day=105, kind="auction", cash=50000, stock=2, profit=-12)
            step = journal.advise(db, before)
            entry = journal.status(db)["last"]
            del entry["advice"]["choice_codes"]
            db.execute("UPDATE steps SET entry=?", (board.encode(entry),))
            recovered = journal.status(db)
            self.assertEqual(recovered["pending"], step["pending"])
            self.assertIn("hold", recovered["last"]["advice"]["choice_codes"])
            journal.confirm(db, step["pending"], dict(action="review", outcome="verified",
                            choice="hold", cash=50000, stock=2, profit=-12))
            result = journal.finish(db, self.shared, started["run"], CLOSE, all_decisions=True)
            self.assertEqual(result["evidence"], "legacy")
            self.assertFalse(result["eligible_for_policy"])
        self.assertEqual(board.aggregate(board.read_board(self.shared))["evidence"]["legacy"], 1)

    def test_counter_outcomes_and_deviation(self):
        with journal.journal(self.home) as db, patch("iterloop.board.assign", return_value=TRIAL):
            run = journal.start(db, self.shared)["run"]
            step = journal.advise(db, OFFER)
            self.assertEqual(step["action"], "haggle")
            journal.confirm(db, step["pending"], dict(cash=50000, stock=2, profit=-12,
                                                       action="haggle", outcome="retained"))
            step = journal.advise(db, OFFER)
            journal.confirm(db, step["pending"], BOUGHT)
            result = journal.finish(db, self.shared, run, CLOSE)
            self.assertFalse(result["eligible_for_policy"])
            self.assertEqual(result["contexts"]["buy"]["retained"], 1)

    def test_board_collision_malformed_file_and_retry(self):
        board.publish(self.shared, row(1))
        board.publish(self.shared, row(1))
        with self.assertRaises(ValueError):
            board.publish(self.shared, row(1, profit=500))
        self.assertEqual(board.read_board(self.shared), [row(1)])
        (self.shared / "wrong.json").write_text(board.encode(row(2)))
        with self.assertRaises(ValueError):
            board.read_board(self.shared)

    @unittest.skipUnless(os.name == "posix", "Unix group permissions")
    def test_team_summaries_readable_by_inherited_group_only(self):
        for i, (directory_mode, expected) in enumerate(((0o700, 0o600), (0o2770, 0o640))):
            self.shared.chmod(directory_mode)
            record = row(i)
            board.publish(self.shared, record)
            published = (self.shared / (record["run"] + ".json")).stat()
            self.assertEqual(published.st_mode & 0o777, expected)
            self.assertEqual(published.st_gid, self.shared.stat().st_gid)

    def test_interrupted_finish_cannot_change_board_or_continue(self):
        with journal.journal(self.home) as db:
            run = journal.start(db, self.shared)["run"]
            step = journal.advise(db, {**OFFER, "actions": ["accept", "pass"]})
            journal.confirm(db, step["pending"], BOUGHT)
            with self.assertRaises(ValueError):
                journal.finish(db, self.home, run, CLOSE)
        with self.assertRaises(InterruptedError), journal.journal(self.home) as db:
            journal.finish(db, self.shared, run, CLOSE)
            raise InterruptedError
        with journal.journal(self.home) as db:
            self.assertTrue(journal.status(db)["retry_finish"])
            with self.assertRaises(ValueError):
                journal.advise(db, OFFER)
            with self.assertRaises(ValueError):
                journal.exclude(db, run)
            journal.finish(db, self.shared, run, CLOSE)
        self.assertEqual(len(board.read_board(self.shared)), 1)

    def test_reject_storage_in_checkout(self):
        with self.assertRaises(ValueError):
            journal.private_dir(Path.cwd())


if __name__ == "__main__":
    unittest.main()
