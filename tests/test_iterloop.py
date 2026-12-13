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
from iterloop.policy import BASE, TRIAL, TARGET, CHOICES, FREE_REFUSALS, recommend, verify

OFFER = dict(day=35, kind="buy", stock=2, cash=50000, quote=9500,
             reference=10000, profit=-12, actions=["accept", "haggle", "pass"])
BOUGHT = dict(cash=40500, stock=3, profit=487, action="accept", outcome="settled")
CLOSE = dict(profit=TARGET, sold=TARGET + 350, held=-150, other=-200)


def row(i, policy=BASE, profit=0, exposed=True):
    stats = dict(seen=2, triggers=int(exposed), improved=0, walked=0, delta=-5,
                 retained=int(exposed and policy == TRIAL))
    opening = dict(seen=1, triggers=0, improved=0, walked=0, retained=0, delta=0,
                   choices={"start": 1})
    return dict(run=UUID(int=i, version=4).hex, schema=board.V2, policy=policy,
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

    def test_bundle_menus_compare_totals_and_verify_actual_quantity(self):
        for kind, codes, change in (("wholesale", ["lot", "best_two", "decline"], 1),
                                    ("full_set", ["all", "half", "keep"], -1)):
            first, second, skip = codes
            offers = {first: dict(quantity=7, quote=30000, reference=30000 + change * 500),
                      second: dict(quantity=2 if change == 1 else 3, quote=16000,
                                   reference=16000 + change * 1000)}
            state = dict(day=10, stock=8, cash=40000, kind=kind, profit=0, feasible=codes)
            snap = board.aggregate([])
            self.assertNotIn("suggested_choice", recommend(state, BASE, snap))
            state["offers"] = offers
            advice = recommend(state, BASE, snap)
            self.assertEqual(advice["suggested_choice"], second)
            result = dict(action="review", outcome="verified", choice=second, profit=0,
                          cash=40000 - change * 16000, stock=8 + change * offers[second]["quantity"])
            self.assertTrue(verify(state, advice, result)["followed"])
            with self.assertRaises(ValueError):
                verify(state, advice, dict(result, stock=8))
            with self.assertRaises(ValueError):
                verify(state, advice, dict(result, cash=40000))
            self.assertFalse(verify(state, advice, dict(result, choice=skip, stock=8, cash=40000))["followed"])
            offers[first]["reference"] = 30000 + change * 1000
            self.assertNotIn("suggested_choice", recommend(state, BASE, snap))
            offers[first]["reference"] = 30000
            offers[second]["reference"] = 16000
            self.assertEqual(recommend(state, BASE, snap)["suggested_choice"], skip)
            del offers[first]
            with self.assertRaises(ValueError):
                recommend(state, BASE, snap)

    def test_set_menu_matches_ordinary_offers_for_each_enabled_option(self):
        state = dict(day=30, cash=500, stock=10, profit=0, kind="full_set")
        snap = board.aggregate([])
        refs = [200, 500, 300, 500]
        for codes, menu, expected in (
            (["all", "keep"], dict(all_quote=1501), "all"),
            (["half", "keep"], dict(half_quote=501, dearest=1), "half"),
            (["all", "half", "keep"], dict(all_quote=1502, half_quote=1303, dearest=3), "half"),
            (["all", "half", "keep"], dict(all_quote=1502, half_quote=1302, dearest=3), None),
            (["all", "half", "keep"], dict(all_quote=1499, half_quote=1300, dearest=3), "keep"),
        ):
            before = dict(state, feasible=codes, set_menu=dict(menu, references=refs))
            advice = recommend(before, BASE, snap)
            self.assertEqual(advice.get("suggested_choice"), expected)
            offers = advice.pop("set_offers")
            self.assertEqual(advice, recommend(dict(state, feasible=codes, offers=offers), BASE, snap))
        self.assertEqual(refs, [200, 500, 300, 500])

    def test_set_menu_rejects_incomplete_or_ambiguous_capture(self):
        state = dict(day=30, cash=500, stock=3, profit=0, kind="full_set", feasible=["all", "half", "keep"])
        menu = dict(references=[200, 500, 300], all_quote=1080, half_quote=515, dearest=1)
        snap = board.aggregate([])
        self.assertNotIn("suggested_choice", recommend(state, BASE, snap))
        for bad in (None, {}, dict(menu, references=[]), dict(menu, references=[200, False, 300]),
                    dict(menu, references=[1, 2, 3, 4]), dict(menu, references=[10, 0]),
                    dict(menu, dearest=True), dict(menu, dearest=0), dict(menu, dearest=4),
                    dict(menu, all_quote=0), dict(menu, half_quote=5.5), dict(menu, keep=0),
                    *({k: v for k, v in menu.items() if k != key} for key in menu)):
            with self.assertRaises(ValueError):
                recommend(dict(state, set_menu=bad), BASE, snap)
        for change in (dict(offers={}), dict(kind="wholesale", feasible=["decline"]),
                       dict(feasible=["all", "half"]), dict(feasible=["all", "keep"])):
            with self.assertRaises(ValueError):
                recommend(dict(state, set_menu=menu, **change), BASE, snap)

    def test_bundle_with_only_no_trade_feasible(self):
        for kind, skip in (("wholesale", "decline"), ("full_set", "keep")):
            state = dict(day=30, cash=0, stock=0, profit=0, kind=kind, feasible=[skip], offers={})
            advice = recommend(state, BASE, board.aggregate([]))
            self.assertEqual(advice["suggested_choice"], skip)
            result = dict(action="review", choice=skip, outcome="verified", cash=0, stock=0, profit=0)
            self.assertTrue(verify(state, advice, result)["followed"])
            with self.assertRaises(ValueError):
                recommend(dict(state, feasible=[advice["choice_codes"][0]]), BASE, board.aggregate([]))

    def test_unaffordable_and_inconsistent_bundles(self):
        state = dict(day=1, cash=500, profit=0, stock=1, kind="wholesale",
                     feasible=["best_two", "decline"],
                     offers={"best_two": dict(quantity=2, quote=600, reference=700)})
        self.assertEqual(recommend(state, BASE, board.aggregate([]))["suggested_choice"], "decline")
        for offer in (dict(quantity=1), dict(quote=True), dict(reference=0), dict(reference=1),
                      dict(name="unexpected")):
            bad = dict(state, offers={"best_two": {**state["offers"]["best_two"], **offer}})
            with self.assertRaises(ValueError):
                recommend(bad, BASE, board.aggregate([]))
        with self.assertRaises(ValueError):
            recommend(dict(state, kind="full_set", feasible=["half", "keep"],
                           offers={"half": state["offers"]["best_two"]}), BASE, board.aggregate([]))

    def test_subset_reference_must_reconcile_before_comparing_prices(self):
        for kind, codes in (("wholesale", ["lot", "best_two", "decline"]),
                            ("full_set", ["all", "half", "keep"])):
            state = dict(day=1, stock=6, cash=5000, profit=0, kind=kind, feasible=codes)
            for count, reference in ((1, 900), (2, 999), (2, 1001), (3, 1000), (4, 1001)):
                offers = {codes[0]: dict(quantity=count, quote=900, reference=reference),
                          codes[1]: dict(quantity=2, quote=850, reference=1000)}
                with self.subTest(kind=kind, count=count, reference=reference), self.assertRaises(ValueError):
                    recommend(dict(state, offers=offers), BASE, board.aggregate([]))
            for count, reference in ((2, 1000), (4, 1002)):
                offers[codes[0]] = dict(quantity=count, quote=900, reference=reference)
                recommend(dict(state, offers=offers), BASE, board.aggregate([]))

    def test_categories_never_change_bargaining_defaults(self):
        for customer in ("student", "collector", "old_collector", "dealer", "unknown"):
            self.assertEqual(self.action(BASE, customer_type=customer), "accept")
            self.assertEqual(self.action(TRIAL, customer_type=customer), "haggle")
        for label in ("free text", "investor", 2, False, []):
            with self.assertRaises(ValueError):
                self.action(customer_type=label)
        with self.assertRaises(ValueError):
            self.action(kind="lot", customer_type="collector", actions=["accept", "pass"])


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
        self.assertEqual(result["diagnostics"], dict(partial_runs=0, verified_steps=0, by_kind={}))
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

    def test_sparse_split_does_not_override_failed_hit_rate_guard(self):
        rows = cohort()
        rows[0]["profit"] = TARGET
        for r in rows[40::2]:
            r["contexts"]["buy"].update(triggers=0, retained=0)
        snapshot = board.aggregate(rows)
        with patch("iterloop.board.secrets.randbelow", return_value=1) as draw:
            self.assertEqual(board.assign(snapshot), BASE)
            draw.assert_called_once_with(5)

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


EVENT = dict(day=100, kind="auction", cash=50000, stock=2, profit=0,
             feasible=["auction", "hold"])
HELD = dict(action="review", choice="hold", outcome="verified", cash=50000, stock=2, profit=0)
RULE = dict(policy=BASE, kind="auction", choice="hold")


def event_row(i, choice, profit, arm=None, exposed=True):
    record = row(i, profit=profit)
    record["contexts"]["auction"] = dict(record["contexts"]["opening"], choices={choice: 1})
    if arm:
        record.update(schema=board.V3,
                      experiment=dict(rule=RULE.copy(), arm=arm, exposures=int(exposed),
                                      matches=int(exposed and choice == "hold")))
    return record


def seed():
    return [event_row(i, "hold" if i < 5 else "auction", 5000 if i < 5 else 0)
            for i in range(10)]


def prospective():
    return ([event_row(i, "auction", 0, "control") for i in range(10, 50)]
            + [event_row(i, "hold", 10000, "candidate") for i in range(50, 90)])


class DiscoveryTests(unittest.TestCase):
    def test_diagnostics_do_not_seed_or_validate_a_rule(self):
        rows = seed() + prospective()
        for record in rows:
            record.update(schema=board.SCHEMA, experiment=record.get("experiment"))
            record["coverage"]["attested"] = False
            record["contexts"]["buy"]["customers"] = {}
            record["contexts"]["auction"].update(delayed=0, received=0, net=0)
        result = board.aggregate(rows + rows)
        diagnosis = result["diagnostics"]
        self.assertEqual(diagnosis["partial_runs"], 90)
        self.assertEqual(diagnosis["verified_steps"], 360)
        self.assertEqual(diagnosis["by_kind"]["auction"]["choices"], {"auction": 45, "hold": 45})
        self.assertNotIn("triggers", diagnosis["by_kind"]["buy"])
        for eligible in ([], seed()):
            expected = board.aggregate(eligible)
            actual = board.aggregate(eligible + rows[len(eligible):])
            for key in ("arms", "by_kind", "candidates", "experiment_runs", "champion", "reason"):
                self.assertEqual(actual[key], expected[key])

    def test_seed_is_association_not_a_trial_and_counts_once_per_run(self):
        rows = seed()
        candidate, = board.aggregate(rows)["candidates"]
        self.assertEqual(candidate["rule"], RULE)
        self.assertEqual(candidate["status"], "collect")
        self.assertEqual(candidate["arms"]["candidate"]["runs"], 0)
        self.assertEqual(board.aggregate(rows + rows[::-1]), board.aggregate(rows))
        for invalid in ("partial", "deviation", "mixed", "jackpot", "different_parent"):
            rows = seed()
            if invalid == "partial":
                rows[0]["coverage"]["attested"] = False
            elif invalid == "deviation":
                rows[0]["followed"] = False
            elif invalid == "mixed":
                rows[0]["contexts"]["auction"].update(seen=101, choices={"hold": 100, "auction": 1})
            elif invalid == "jackpot":
                for r in rows:
                    r["profit"] = 0
                rows[0]["profit"] = TARGET
            else:
                rows[0]["policy"] = TRIAL
                rows[0]["contexts"]["buy"]["retained"] = 1
            self.assertEqual(board.aggregate(rows)["candidates"], [], invalid)

    def test_trial_isolation_promotion_and_rollback(self):
        rows = seed() + prospective()
        snap = board.aggregate(rows)
        self.assertEqual(snap, board.aggregate(rows[::-1]))
        self.assertEqual(snap["experiment_runs"], 80)
        self.assertEqual(snap["arms"], board.aggregate(seed())["arms"])
        self.assertEqual(snap["by_kind"], board.aggregate(seed())["by_kind"])
        self.assertEqual(snap["candidates"][0]["status"], "promoted")
        self.assertFalse(board.aggregate(prospective())["candidates"])
        rows.extend(event_row(i, "hold", -30000, "candidate") for i in range(90, 110))
        failed = board.aggregate(rows)
        self.assertEqual(failed["candidates"][0]["status"], "rejected")
        self.assertIsNone(board.assign_experiment(failed, BASE))

    def test_promotion_requires_exposure_contrast_and_both_splits(self):
        for cause in ("rare", "same", "partial", "deviation", "jackpot", "one_split", "target"):
            rows = seed() + prospective()
            if cause == "same":
                rows[10:50] = [event_row(i, "hold", 0, "control") for i in range(10, 50)]
            elif cause == "target":
                rows[10]["profit"] = TARGET
            for i in range(50, 90):
                if cause == "rare" and i >= 60:
                    rows[i]["experiment"].update(exposures=0, matches=0)
                elif cause == "partial":
                    rows[i]["coverage"]["attested"] = False
                elif cause == "deviation":
                    rows[i]["followed"] = False
                elif cause == "jackpot":
                    rows[i]["profit"] = TARGET if i == 50 else 0
                elif cause == "one_split" and i % 2:
                    rows[i]["profit"] = 0
            self.assertNotEqual(board.aggregate(rows)["candidates"][0]["status"], "promoted", cause)

    def test_trial_rejection_waits_for_both_splits_even_with_no_gain(self):
        rows = seed() + prospective()
        for i in range(50, 90):
            rows[i]["profit"] = 0
            if i % 2:
                rows[i]["experiment"].update(exposures=0, matches=0)
        snapshot = board.aggregate(rows)
        self.assertEqual(snapshot["candidates"][0]["status"], "collect")
        with patch("iterloop.board.secrets.randbelow", return_value=1):
            self.assertEqual(board.assign_experiment(snapshot, BASE), dict(rule=RULE, arm="candidate"))
        rows.extend(event_row(i, "hold", 0, "candidate") for i in range(91, 101, 2))
        self.assertEqual(board.aggregate(rows)["candidates"][0]["status"], "rejected")

    def test_trial_schema_rejects_unknown_or_inconsistent_data(self):
        for changes in (dict(rule=dict(RULE, kind="opening", choice="start")),
                        dict(rule=dict(RULE, kind="other", choice="option_1")),
                        dict(rule=dict(RULE, policy=TRIAL)), dict(rule=dict(RULE, choice="text")),
                        dict(rule=dict(RULE, kind="buy", choice="accept")),
                        dict(rule=dict(RULE, extra=True)), dict(arm="text"), dict(exposures=True),
                        dict(exposures=2), dict(matches=0), dict(matches=2), dict(extra=False)):
            record = event_row(1, "hold", 0, "candidate")
            record["experiment"].update(changes)
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                board.validate(record)
        record = event_row(1, "auction", 0, "candidate")
        with self.assertRaises(ValueError):
            board.validate(record)

    def test_feasible_alternatives_and_adherence(self):
        snap = dict(board.aggregate([]), assignment=dict(rule=RULE, arm="candidate"))
        for feasible in ([], ["hold", "hold"], ["text"], "hold"):
            with self.assertRaises(ValueError):
                recommend(dict(EVENT, feasible=feasible), BASE, snap)
        for feasible in (["hold"], ["auction"]):
            state = dict(EVENT, feasible=feasible)
            choice = recommend(state, BASE, snap)
            self.assertNotIn("suggested_choice", choice)
            self.assertIn("hold", choice["choice_codes"])
            self.assertEqual(verify(state, choice, HELD)["followed"], feasible == ["hold"])
        plain = EVENT.copy()
        del plain["feasible"]
        self.assertNotIn("suggested_choice", recommend(plain, BASE, snap))
        advice = recommend(EVENT, BASE, snap)
        self.assertEqual(advice["suggested_choice"], "hold")
        self.assertFalse(verify(EVENT, advice, dict(HELD, choice="auction"))["followed"])
        snap["assignment"]["arm"] = "control"
        self.assertNotIn("suggested_choice", recommend(EVENT, BASE, snap))

    def test_side_specific_negotiation_preserves_trade_guards(self):
        history = []
        for side in ("buy", "sell"):
            for policy in (BASE, TRIAL):
                for _ in range(5):
                    gain = (policy == TRIAL) == (side == "buy")
                    record = row(len(history), policy, 9000 if gain else 0)
                    record["contexts"][side] = record["contexts"].pop("buy")
                    history.append(record)
        snap = board.aggregate(history)
        buy, sell = [c["rule"] for c in snap["candidates"]]
        self.assertEqual(buy, dict(policy=BASE, kind="buy", choice="haggle"))
        self.assertEqual(sell, dict(policy=TRIAL, kind="sell", choice="accept"))
        for change in (buy, sell):
            parent = change["policy"]
            snap["assignment"] = dict(rule=change, arm="candidate")
            self.assertEqual(recommend(OFFER, parent, snap)["action"], "haggle")
            self.assertEqual(recommend(dict(OFFER, quote=10500, kind="sell"), parent, snap)["action"],
                             "accept")
            self.assertEqual(recommend(dict(OFFER, cash=1), parent, snap)["action"], "pass")
            self.assertEqual(recommend(dict(OFFER, quote=8000), parent, snap)["action"], "accept")
            self.assertEqual(recommend(dict(OFFER, actions=["accept", "pass"]), parent, snap)["action"],
                             "accept")
            decision = recommend(OFFER, parent, snap)
            result = dict(BOUGHT, action="haggle", outcome="improved", cash=OFFER["cash"],
                          stock=OFFER["stock"])
            entry = dict(before=OFFER, advice=decision, after=result, effect=verify(OFFER, decision, result))
            summary = board.summarize(row(0)["run"], parent, 0, [entry], assignment=snap["assignment"])
            self.assertEqual(summary["experiment"]["exposures"], int(change == buy))
            self.assertEqual(summary["experiment"]["matches"], int(change == buy))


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

    def test_set_menu_preserves_both_button_prices_and_reconciles_exactly(self):
        case = self.cli("instructions")["synthetic_only"]["set_menu"]
        run = self.cli("start", "--authorized-ranked", "--risk-trial")
        self.assertEqual(run["board"]["risk_trial"], "reserve-v4")
        before = case["before"]
        self.cli("advise", data=dict(before, set_menu=dict(before["set_menu"], dearest=None)), fail=True)
        self.assertIsNone(self.cli("status")["pending"])
        step = self.cli("advise", data=before)
        self.assertEqual(step["suggested_choice"], "all")
        self.assertEqual(step["set_offers"], {
            "all": dict(quote=10800, reference=10000, quantity=5),
            "half": dict(quote=7003, reference=6800, quantity=2)})
        token = step["pending"]
        self.cli("attempt", token, data=case["intent"])
        self.cli("confirm", token, data=dict(case["after"], stock=0), fail=True)
        self.assertEqual(self.cli("confirm", token, data=case["after"]), case["effect"])
        self.cli("finish", run["run"], "--closed-ranked", data=CLOSE)

        self.cli("start", "--authorized-ranked")
        token = self.cli("advise", data=before)["pending"]
        self.cli("attempt", token, data=dict(case["intent"], choice="half"))
        result = dict(case["after"], choice="half", cash=16003, stock=7, profit=-22)
        self.cli("confirm", token, data=dict(result, cash=16004), fail=True)
        self.assertEqual(self.cli("status")["pending"], token)
        self.assertEqual(self.cli("confirm", token, data=result),
                         dict(delta_cash=7003, delta_profit=128, followed=False))

    def test_entry_trial_protocol_and_cli(self):
        protocol = self.cli("instructions")
        trial = protocol["entry_trial"]
        example = protocol["synthetic_only"]["entry_trial"]
        for flag in ("--risk-trial", "--buyer-trial"):
            self.cli(*trial["start"], flag, fail=True)
        run = self.cli(*trial["start"])
        arm = run["board"]["entry_arm"]
        self.assertIn(arm, trial["arms"])
        self.assertEqual(run["policy"], BASE)
        self.assertIsNone(run["board"]["assignment"])
        self.assertEqual(self.cli("status")["entry_arm"], arm)
        self.cli(*trial["evaluation"]["command"], fail=True)
        step = self.cli("advise", data=example["before"])
        self.assertTrue(step["entry_eligible"])
        self.assertEqual(step["action"], example[arm]["action"])
        self.cli("attempt", step["pending"], data=dict(action=step["action"]))
        result = self.cli("confirm", step["pending"], data=example[arm])
        if arm == "counter":
            follow = dict(example["follow"], counter_token=result["counter_token"])
            step = self.cli("advise", data=follow)
            self.cli("attempt", step["pending"], data=dict(action=step["action"]))
            self.cli("confirm", step["pending"], data=example["settlement"])
        self.cli("finish", run["run"], "--closed-ranked", data=CLOSE)
        study = self.cli(*trial["evaluation"]["command"])
        self.assertEqual(study["trial"], trial["id"])
        self.assertEqual(study["arms"][arm]["conversions"], int(arm == "counter"))

    def test_buyer_trial_cli_pins_assignment_and_studies_only_this_cohort(self):
        protocol = self.cli("instructions")
        trial = protocol["buyer_trial"]
        example = protocol["synthetic_only"]["buyer_trial"]
        self.cli(*trial["start"], "--risk-trial", fail=True)
        self.cli("start", "--buyer-trial", fail=True)
        run = self.cli(*trial["start"])
        arm = run["board"]["buyer_arm"]
        self.assertIn(arm, trial["arms"])
        self.assertIsNone(run["board"]["assignment"])
        self.assertEqual(run["policy"], BASE)
        self.assertEqual(self.cli("status")["risk_trial"], trial["id"])
        self.cli(*trial["start"], fail=True)
        self.cli(*trial["evaluation"]["command"], fail=True)
        step = self.cli("advise", data=example["before"])
        self.assertEqual(self.cli("status")["buyer_arm"], arm)
        self.assertEqual(step["suggested_choice"], example[arm]["intent"]["choice"])
        self.cli("attempt", step["pending"], data=example[arm]["intent"])
        self.cli("confirm", step["pending"], data=example[arm]["result"])
        closed = self.cli("finish", run["run"], "--closed-ranked", data=CLOSE)
        self.assertFalse(closed["eligible_for_policy"])
        result = self.cli(*trial["evaluation"]["command"])
        self.assertEqual(result["arms"][arm]["assigned"], 1)
        self.assertEqual(result["trial"], trial["id"])
        self.assertEqual(self.cli("study")["arms"][BASE]["assigned"], 0)

    def test_demo_and_missing_attestation_cannot_start_or_write(self):
        demo = self.cli("demo")
        self.assertEqual(demo["later_action"], "haggle")
        self.assertEqual(demo["discovery"]["candidate_advice"]["suggested_choice"], "hold")
        self.cli("start", fail=True)
        self.cli("finish", "unknown", fail=True)
        self.assertEqual(list(self.home.iterdir()), [self.shared])
        self.assertFalse(list(self.shared.iterdir()))

    def test_assignment_pinned_across_restart_and_board_changes(self):
        for record in seed():
            board.publish(self.shared, record)
        with journal.journal(self.home) as db, patch("iterloop.board.secrets.randbelow", return_value=1):
            run = journal.start(db, self.shared)
            assignment = dict(rule=RULE, arm="candidate")
            self.assertEqual(run["board"]["assignment"], assignment)
        for i in range(20, 30):
            board.publish(self.shared, event_row(i, "auction", TARGET))
        self.assertNotEqual(self.cli("board")["candidates"][0]["rule"], RULE)
        token = self.cli("advise", data=EVENT)["pending"]
        self.assertEqual(self.cli("status")["last"]["advice"]["suggested_choice"], "hold")
        self.cli("confirm", token, data=HELD)
        self.cli("finish", run["run"], "--closed-ranked", data=CLOSE)
        record = next(r for r in board.read_board(self.shared) if r["run"] == run["run"])
        self.assertEqual(record["experiment"], dict(assignment, exposures=1, matches=1))
        self.assertEqual(self.cli("board")["experiment_runs"], 0)

    def test_old_v2_journal_keeps_wire_format(self):
        with journal.journal(self.home) as db:
            run = journal.start(db, self.shared)
            snap = dict(run["board"], schema=board.V2)
            del snap["assignment"], snap["candidates"], snap["experiment_runs"]
            db.execute("UPDATE runs SET snapshot=?", (board.encode(snap),))
            step = journal.advise(db, EVENT)
            journal.confirm(db, step["pending"], HELD)
            journal.finish(db, self.shared, run["run"], CLOSE)
        record, = board.read_board(self.shared)
        self.assertEqual(record["schema"], board.V2)
        self.assertNotIn("experiment", record)

    def test_unlisted_event_choice_can_close_as_deviation(self):
        with journal.journal(self.home) as db:
            run = journal.start(db, self.shared)
            for state, result in (
                (dict(day=1, kind="opening", cash=50000, stock=2, profit=0), dict(HELD, choice="start")),
                (dict(EVENT, feasible=["auction"]), HELD),
                (dict(OFFER, day=630, actions=["accept", "pass"]), BOUGHT),
                (dict(OFFER, day=631, actions=["accept", "pass"]), BOUGHT),
            ):
                step = journal.advise(db, state)
                journal.confirm(db, step["pending"], result)
            closed = journal.finish(db, self.shared, run["run"], CLOSE, all_decisions=True)
            self.assertEqual(closed["evidence"], "deviation")
            self.assertEqual(closed["contexts"]["auction"]["choices"], {"hold": 1})

    def test_unchanged_purchase_stays_pending_until_explicit_local_exclusion(self):
        case = self.cli("instructions")["synthetic_only"]["uncertain_purchase"]
        run = self.cli("start", "--authorized-ranked")["run"]
        token = self.cli("advise", data=case["before"])["pending"]
        self.cli("attempt", "stale", data=case["intent"], fail=True)
        for bad in (dict(action="haggle"), dict(action="accept", note="ignored"), {}):
            self.cli("attempt", token, data=bad, fail=True)
        self.assertEqual(self.cli("attempt", token, data=case["intent"]), dict(step=1, marked=True))
        self.cli("attempt", token, data=case["intent"], fail=True)
        self.cli("attempt", token, data=dict(action="pass"), fail=True)
        self.cli("advise", data=case["before"], fail=True)
        visible = case["visible_after_one_input"]
        unchanged = {key: visible[key] for key in ("cash", "stock", "profit")}
        for action, outcome in (("accept", "settled"), ("pass", "passed")):
            self.cli("confirm", token, data=dict(unchanged, action=action, outcome=outcome), fail=True)
        self.cli("finish", run, "--closed-ranked", data=CLOSE, fail=True)
        self.cli("exclude", "wrong", fail=True)
        status = self.cli("status")
        self.assertEqual(status["pending"], token)
        self.assertEqual(status["last"]["attempt"], case["intent"])
        self.assertNotIn("after", status["last"])
        self.cli("exclude", run)
        self.assertEqual(self.cli("status")["latest"], dict(id=run, state="excluded"))
        self.cli("confirm", token, data=case["if_later_independently_verified"]["result"], fail=True)
        self.assertEqual(board.read_board(self.shared), [])

    def test_matched_later_evidence_confirms_original_step_once(self):
        case = self.cli("instructions")["synthetic_only"]["uncertain_purchase"]
        run = self.cli("start", "--authorized-ranked")["run"]
        token = self.cli("advise", data=case["before"])["pending"]
        self.cli("attempt", token, data=case["intent"])
        result = case["if_later_independently_verified"]["result"]
        self.assertEqual(self.cli("status")["pending"], token)
        self.cli("confirm", token, data=result)
        self.cli("confirm", token, data=result, fail=True)
        self.cli("attempt", token, data=case["intent"], fail=True)
        self.cli("finish", run, "--closed-ranked", data=CLOSE)
        record, = board.read_board(self.shared)
        self.assertEqual(record["contexts"]["buy"]["seen"], 1)
        self.assertNotIn("attempt", board.encode(record))
        self.assertNotIn(token, board.encode(record))

    def test_event_intent_matches_bounded_choice_and_allows_policy_deviation(self):
        with journal.journal(self.home) as db:
            journal.start(db, self.shared)
            token = journal.advise(db, EVENT)["pending"]
            for bad in (dict(action="review"), dict(action="review", choice="invalid"),
                        dict(action="accept", choice="auction")):
                with self.assertRaises(ValueError):
                    journal.attempt(db, token, bad)
            journal.attempt(db, token, dict(action="review", choice="hold"))
            with self.assertRaises(ValueError):
                journal.confirm(db, token, dict(HELD, choice="auction"))
            journal.confirm(db, token, HELD)
            step = journal.advise(db, dict(OFFER, day=200, actions=["accept", "pass"]))
            journal.attempt(db, step["pending"], dict(action="pass"))
            effect = journal.confirm(db, step["pending"], dict(action="pass", outcome="passed",
                                                               cash=50000, stock=2, profit=-12))
            self.assertFalse(effect["followed"])

    def test_advance_returns_fresh_advice_and_retires_only_old_token(self):
        protocol = self.cli("instructions")
        case = protocol["synthetic_only"]["advanced_free_event"]
        self.assertEqual(protocol["inputs"]["advance"]["allowed_marked_choices"], FREE_REFUSALS)
        self.cli("start", "--authorized-ranked")
        token = self.cli("advise", data=case["before"])["pending"]
        self.cli("attempt", token, data=case["intent"])
        self.cli("advance", "stale", data=case["advance"], fail=True)
        result = self.cli("advance", token, data=case["advance"])
        self.assertNotEqual(result["pending"], token)
        self.assertEqual(result["unverified_step"], 1)
        self.assertEqual(result["step"], 2)
        self.cli("advance", token, data=case["advance"], fail=True)
        self.cli("confirm", token, data=HELD, fail=True)
        self.cli("receipt", token, data=dict(day=54, net=100), fail=True)
        self.cli("advise", data=case["advance"]["next"], fail=True)
        status = self.cli("status")
        self.assertEqual(status["pending"], result["pending"])
        self.assertEqual(status["last"]["before"], case["advance"]["next"])
        self.assertNotIn("attempt", status["last"])
        self.assertEqual(status["unverified_steps"],
                         [dict(step=1, kind="auction", next_day=51, delivered=3)])
        self.cli("attempt", result["pending"], data=dict(action="review", choice="decline"))

    def test_decline_only_wholesale_to_new_offer_keeps_only_confirmed_steps(self):
        case = self.cli("instructions")["synthetic_only"]["advanced_wholesale_decline"]
        run = self.cli("start", "--authorized-ranked")
        advice = self.cli("advise", data=case["before"])
        self.assertEqual(advice["suggested_choice"], "decline")
        token = advice["pending"]
        self.cli("attempt", token, data=case["intent"])
        for change in (dict(next=case["before"]), dict(new_event=False), dict(no_cost=False)):
            self.cli("advance", token, data={**case["advance"], **change}, fail=True)
        self.assertEqual(self.cli("status")["pending"], token)
        next_step = self.cli("advance", token, data=case["advance"])
        self.assertNotEqual(next_step["pending"], token)
        self.assertEqual(next_step["action"], "accept")
        self.cli("attempt", next_step["pending"], data={"action": "accept"})
        self.cli("confirm", next_step["pending"], data=dict(BOUGHT, stock=5, cash=6100, profit=350))
        self.assertEqual(self.cli("board")["diagnostics"]["verified_steps"], 0)
        closed = self.cli("finish", run["run"], "--closed-ranked", data=CLOSE)
        self.assertFalse(closed["eligible_for_policy"])
        diagnosis = self.cli("board")["diagnostics"]
        self.assertEqual(diagnosis["verified_steps"], 1)
        self.assertEqual(set(diagnosis["by_kind"]), {"buy"})
        self.assertEqual(diagnosis["by_kind"]["buy"]["delta"], 225)
        fresh = self.cli("start", "--authorized-ranked")
        self.assertNotIn("diagnostics", fresh["board"])
        self.assertEqual(self.cli("advise", data=case["advance"]["next"])["context"], {})

    def test_only_exact_free_menu_refusals_can_advance(self):
        allowed = dict(wholesale="decline", full_set="keep", auction="hold", tip="pass",
                       investor="decline", staff="decline", booth="decline", loan="decline",
                       authentication="pass")
        self.assertEqual(allowed, FREE_REFUSALS)
        data = dict(new_event=True, no_cost=True, delivered=0, next=dict(OFFER, day=101))
        with journal.journal(self.home) as db:
            for kind, refusal in allowed.items():
                for choice in CHOICES[kind]:
                    with self.subTest(kind=kind, choice=choice):
                        run = journal.start(db, self.shared)
                        state = dict(EVENT, kind=kind, feasible=list(CHOICES[kind]))
                        token = journal.advise(db, state)["pending"]
                        journal.attempt(db, token, dict(action="review", choice=choice))
                        if choice == refusal:
                            self.assertFalse(journal.advance(db, token, data)["eligible_for_policy"])
                        else:
                            with self.assertRaises(ValueError):
                                journal.advance(db, token, data)
                            self.assertEqual(journal.status(db)["pending"], token)
                        journal.exclude(db, run["run"])
        self.assertEqual(self.cli("board")["diagnostics"]["verified_steps"], 0)

    def test_unverified_steps_never_count_towards_trial_or_choice_evidence(self):
        assignment = dict(rule=RULE, arm="candidate")
        with journal.journal(self.home) as db, patch("iterloop.board.assign", return_value=BASE), \
                patch("iterloop.board.assign_experiment", return_value=assignment):
            run = journal.start(db, self.shared)
            opening = dict(day=1, kind="opening", cash=50000, stock=2, profit=0)
            token = journal.advise(db, opening)["pending"]
            journal.confirm(db, token, dict(HELD, choice="start"))
            token = journal.advise(db, dict(OFFER, actions=["accept", "pass"]))["pending"]
            journal.confirm(db, token, BOUGHT)
            fair = dict(EVENT, kind="booth", feasible=["large", "decline"], cash=40500, stock=3)
            token = journal.advise(db, fair)["pending"]
            journal.attempt(db, token, dict(action="review", choice="decline"))
            auction = dict(EVENT, cash=40500, stock=3)
            first = journal.advance(db, token, dict(new_event=True, no_cost=True, delivered=0, next=auction))
            self.assertEqual(first["suggested_choice"], "hold")
            journal.attempt(db, first["pending"], dict(action="review", choice="hold"))
            trade = dict(OFFER, day=780, cash=40500, stock=6, actions=["accept", "pass"])
            second = journal.advance(db, first["pending"],
                                     dict(new_event=True, no_cost=True, delivered=3, next=trade))
            self.assertEqual(second["policy"], BASE)
            self.assertFalse(second["eligible_for_policy"])
            self.assertEqual(second["step"], 5)
            journal.confirm(db, second["pending"], dict(BOUGHT, stock=7, cash=31000))
        with journal.journal(self.home) as db:
            status = journal.status(db)
            self.assertEqual(status["revision"], run["board"]["revision"])
            self.assertEqual(status["assignment"], assignment)
            self.assertEqual([gap["step"] for gap in status["unverified_steps"]], [3, 4])
            self.assertFalse(status["awaiting_receipts"])
            self.assertIsNone(status["pending"])
            closed = journal.finish(db, self.shared, run["run"], CLOSE, all_decisions=True)
        self.assertEqual(closed["evidence"], "partial")
        self.assertEqual(closed["coverage"], dict(attested=False, opening=True, early_trades=1,
                                                 late_trades=1))
        self.assertEqual(set(closed["contexts"]), {"opening", "buy"})
        record, = board.read_board(self.shared)
        self.assertEqual(record["experiment"], dict(assignment, exposures=0, matches=0))
        self.assertNotIn("delivered", board.encode(record))
        snapshot = board.aggregate([record])
        self.assertEqual(snapshot["experiment_runs"], 0)
        self.assertEqual(snapshot["evidence"]["eligible"], 0)
        self.assertEqual(snapshot["by_kind"]["buy"], {})
        self.assertEqual(snapshot["diagnostics"]["verified_steps"], 3)
        self.assertEqual(set(snapshot["diagnostics"]["by_kind"]), {"opening", "buy"})

    def test_advance_rejects_unexplained_changes_without_consuming_token(self):
        with journal.journal(self.home) as db:
            journal.start(db, self.shared)
            token = journal.advise(db, EVENT)["pending"]
            trade = dict(OFFER, day=110)
            data = dict(new_event=True, no_cost=True, delivered=0, next=trade)
            with self.assertRaises(ValueError):
                journal.advance(db, token, data)
            journal.attempt(db, token, dict(action="review", choice="hold"))
            for bad in (dict(new_event=False), dict(no_cost=1), dict(delivered=True),
                        dict(delivered=-1), dict(next=EVENT), dict(next=dict(EVENT, day=111)),
                        dict(next=dict(trade, cash=50001)), dict(next=dict(trade, day=99)),
                        dict(next=dict(trade, stock=1)), dict(next=dict(trade, stock=4)),
                        dict(next=dict(trade, stock=4), delivered=1),
                        dict(next=dict(trade, stock=4, day=100), delivered=2),
                        dict(next=dict(trade, quote=0)), dict(next=dict(trade, kind="opening")),
                        dict(next=dict(trade, kind="other")), dict(note="unbounded")):
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    journal.advance(db, token, {**data, **bad})
            self.assertEqual(journal.status(db)["pending"], token)
            self.assertEqual(journal.status(db)["unverified_steps"], [])
            journal.confirm(db, token, HELD)

    def test_trade_and_paid_choices_cannot_bypass_pending(self):
        for state, intent in (
            (OFFER, dict(action="pass")),
            (EVENT, dict(action="review", choice="auction")),
            (dict(EVENT, kind="booth", feasible=["small"]), dict(action="review", choice="small")),
            (dict(EVENT, feasible=["auction"]), dict(action="review", choice="hold")),
            (dict(EVENT, kind="delivery", feasible=["decline"]), dict(action="review", choice="decline")),
        ):
            with self.subTest(intent=intent), journal.journal(self.home) as db:
                run = journal.start(db, self.shared)
                token = journal.advise(db, state)["pending"]
                journal.attempt(db, token, intent)
                with self.assertRaises(ValueError):
                    journal.advance(db, token, dict(new_event=True, no_cost=True, delivered=0,
                                                    next=dict(OFFER, day=101, kind="sell")))
                self.assertEqual(journal.status(db)["pending"], token)
                journal.exclude(db, run["run"])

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

    def test_standard_counter_requires_unchanged_balances_before_linking(self):
        with journal.journal(self.home) as db:
            journal.start(db, self.shared)
            for kind in ("buy", "sell"):
                for outcome in ("improved", "retained", "walked"):
                    token = journal.advise(db, dict(OFFER, kind=kind))["pending"]
                    journal.attempt(db, token, dict(action="haggle"))
                    result = dict(action="haggle", outcome=outcome, cash=50000, stock=2, profit=0)
                    for changes in (dict(cash=49999), dict(stock=3), dict(cash=40500, stock=3)):
                        with self.assertRaises(ValueError):
                            journal.confirm(db, token, dict(result, **changes))
                        self.assertEqual(journal.status(db)["pending"], token)
                    journal.confirm(db, token, dict(result, outcome="walked"))
                    self.assertEqual(journal.status(db)["unresolved_counters"], [])

    def test_only_complete_marked_counter_chains_get_policy_credit(self):
        with patch("iterloop.board.assign", return_value=TRIAL):
            for case in ("unmarked", "missing", "unmarked_follow", "complete"):
                with self.subTest(case=case), journal.journal(self.home) as db:
                    run = journal.start(db, self.shared)
                    opening = dict(day=1, kind="opening", stock=2, cash=50000, profit=0)
                    start = journal.advise(db, opening)["pending"]
                    journal.attempt(db, start, dict(action="review", choice="start"))
                    journal.confirm(db, start, dict(HELD, choice="start"))
                    early = journal.advise(db, dict(OFFER, day=10, profit=0, actions=["pass"]))
                    journal.attempt(db, early["pending"], dict(action="pass"))
                    journal.confirm(db, early["pending"], dict(action="pass", outcome="passed",
                                                               stock=2, cash=50000, profit=0))
                    token = journal.advise(db, dict(OFFER, day=700, profit=0))["pending"]
                    if case != "unmarked":
                        journal.attempt(db, token, dict(action="haggle"))
                    journal.confirm(db, token, dict(action="haggle", outcome="retained",
                                                    stock=2, cash=50000, profit=0))
                with journal.journal(self.home) as db:
                    status = journal.status(db)
                    self.assertEqual(status["unresolved_counters"], [3])
                    follow = dict(OFFER, day=700, profit=0, actions=["accept", "pass"])
                    if case != "unmarked":
                        self.assertEqual(status["awaiting_counter"], token)
                        with self.assertRaises(ValueError):
                            journal.advise(db, follow)
                        follow["counter_token"] = token
                    if case in ("unmarked_follow", "complete"):
                        pending = journal.advise(db, follow)["pending"]
                        if case == "complete":
                            journal.attempt(db, pending, dict(action="accept"))
                        journal.confirm(db, pending, BOUGHT)
                    if case == "unmarked":
                        pending = journal.advise(db, dict(OFFER, day=710, actions=["pass"]))["pending"]
                        journal.attempt(db, pending, dict(action="pass"))
                        journal.confirm(db, pending, dict(action="pass", outcome="passed",
                                                          stock=2, cash=50000, profit=0))
                    self.assertEqual(journal.status(db)["unresolved_counters"],
                                     [] if case == "complete" else [3])
                    closed = journal.finish(db, self.shared, run["run"], CLOSE, all_decisions=True)
                    self.assertEqual(closed["coverage"]["attested"], case == "complete")
                    self.assertEqual(closed["eligible_for_policy"], case == "complete")
        snapshot = board.aggregate(board.read_board(self.shared))
        self.assertEqual(snapshot["evidence"]["eligible"], 1)
        self.assertEqual(snapshot["evidence"]["partial"], 3)

    def test_outcomes_grouped_by_side_category_and_policy(self):
        with journal.journal(self.home) as db, patch("iterloop.board.assign", return_value=TRIAL):
            start = journal.start(db, self.shared)
            step = journal.advise(db, dict(day=1, kind="opening", cash=50000, stock=2, profit=0))
            journal.confirm(db, step["pending"], dict(HELD, choice="start"))
            for state, outcome in ((dict(OFFER, customer_type="dealer"), "retained"),
                                   (OFFER, "improved"),
                                   (dict(OFFER, kind="sell", customer_type="dealer",
                                         quote=10500, day=700), "walked")):
                step = journal.advise(db, state)
                journal.attempt(db, step["pending"], dict(action="haggle"))
                journal.confirm(db, step["pending"], dict(action="haggle", outcome=outcome,
                                                           cash=50000, stock=2, profit=0))
                if outcome != "walked":
                    price = state["quote"] - int(outcome == "improved")
                    linked = dict(state, actions=["accept", "pass"], quote=price,
                                  counter_token=step["pending"], profit=0)
                    pending = journal.advise(db, linked)["pending"]
                    journal.attempt(db, pending, dict(action="accept"))
                    journal.confirm(db, pending, dict(BOUGHT, cash=50000 - price))
            journal.finish(db, self.shared, start["run"], CLOSE, all_decisions=True)
        rows = board.read_board(self.shared)
        snap = board.aggregate(rows)
        buy = snap["by_kind"]["buy"][TRIAL]["customers"]
        self.assertEqual(buy["dealer"]["retained"], 1)
        self.assertEqual(buy["unknown"]["improved"], 1)
        advice = recommend(state, BASE, snap)
        self.assertEqual(advice["action"], "accept")
        self.assertEqual(advice["negotiations"][TRIAL],
                         dict(improved=0, retained=0, walked=1, walked_edge=500))
        rows[0]["coverage"]["attested"] = False
        partial = board.aggregate(rows)
        observed = partial["diagnostics"]["by_kind"]
        self.assertEqual(observed["buy"]["customers"], buy)
        self.assertEqual(observed["sell"]["customers"]["dealer"]["walked"], 1)
        self.assertEqual(recommend(state, BASE, partial)["negotiations"], {})
        rows[0]["contexts"]["buy"]["customers"]["dealer"]["retained"] = 2
        with self.assertRaises(ValueError):
            board.aggregate(rows)

    def test_receipt_links_once_across_restarts_and_intervening_steps(self):
        run = self.cli("start", "--authorized-ranked")["run"]
        original = self.cli("advise", data=EVENT)["pending"]
        self.cli("confirm", original, data=dict(HELD, delayed=True), fail=True)
        self.cli("receipt", original, data=dict(day=110, net=10), fail=True)
        delayed = dict(HELD, choice="auction", delayed=True)
        self.assertEqual(self.cli("confirm", original, data=delayed)["receipt_token"], original)
        other = self.cli("advise", data=dict(EVENT, day=108))["pending"]
        self.cli("confirm", other, data=HELD)
        self.assertEqual(self.cli("status")["awaiting_receipts"],
                         [dict(day=100, token=original, step=1)])
        for token, data in ((other, dict(day=110, net=10)), (original, dict(day=99, net=10)),
                            (original, dict(day=110, net=-1)), (original, dict(day=110, net=True)),
                            (original, dict(day=110, net=10, note="text"))):
            self.cli("receipt", token, data=data, fail=True)
        receipt = dict(day=111, net=5000)
        self.assertEqual(self.cli("receipt", original, data=receipt)["step"], 1)
        self.cli("receipt", original, data=receipt, fail=True)
        self.assertEqual(self.cli("status")["awaiting_receipts"], [])
        result = self.cli("finish", run, "--closed-ranked", data=CLOSE)
        self.assertEqual(result["profit"], CLOSE["profit"])
        stats = result["contexts"]["auction"]
        self.assertEqual((stats["delayed"], stats["received"], stats["net"]), (1, 1, 5000))
        self.assertEqual((stats["delta"], stats["seen"]), (0, 2))
        record, = board.read_board(self.shared)
        self.assertNotIn(original, board.encode(record))
        self.cli("receipt", original, data=receipt, fail=True)
        record["contexts"]["auction"]["received"] = 2
        with self.assertRaises(ValueError):
            board.validate(record)

    def test_unresolved_auction_blocks_learning_not_publication(self):
        for resolved in (False, True):
            with journal.journal(self.home) as db:
                run = journal.start(db, self.shared)
                for state, result in (
                    (dict(day=1, kind="opening", cash=50000, stock=2, profit=0), dict(HELD, choice="start")),
                    (dict(OFFER, actions=["accept", "pass"]), BOUGHT),
                    (EVENT, dict(HELD, choice="auction", delayed=True)),
                ):
                    token = journal.advise(db, state)["pending"]
                    journal.confirm(db, token, result)
                if resolved:
                    journal.receipt(db, token, dict(day=200, net=0))
                step = journal.advise(db, dict(OFFER, day=700, actions=["accept", "pass"]))
                journal.confirm(db, step["pending"], BOUGHT)
                result = journal.finish(db, self.shared, run["run"], CLOSE, all_decisions=True)
                self.assertEqual(result["eligible_for_policy"], resolved)
        snap = board.aggregate(board.read_board(self.shared))
        self.assertEqual((snap["evidence"]["eligible"], snap["evidence"]["partial"]), (1, 1))
        auction = snap["diagnostics"]["by_kind"]["auction"]
        self.assertEqual((auction["delayed"], auction["received"], auction["net"]), (1, 0, 0))

    def test_v3_journal_publishes_v3_and_rejects_new_inputs_before_reserving(self):
        with journal.journal(self.home) as db:
            run = journal.start(db, self.shared)
            snap = dict(run["board"], schema=board.V3)
            del snap["by_kind"]["wholesale"], snap["by_kind"]["full_set"]
            db.execute("UPDATE runs SET snapshot=?", (board.encode(snap),))
            for state in (dict(OFFER, customer_type="student"),
                          dict(day=1, cash=10, stock=1, profit=0, kind="full_set")):
                with self.assertRaises(ValueError):
                    journal.advise(db, state)
            token = journal.advise(db, EVENT)["pending"]
            with self.assertRaises(ValueError):
                journal.confirm(db, token, dict(HELD, choice="auction", delayed=True))
            journal.confirm(db, token, HELD)
            journal.finish(db, self.shared, run["run"], CLOSE)
        record, = board.read_board(self.shared)
        self.assertEqual(record["schema"], board.V3)
        self.assertNotIn("delayed", record["contexts"]["auction"])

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
