"""Synthetic private journals only."""

from itertools import combinations, product
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from iterloop import board, journal, study
from iterloop.__main__ import execute, parser
from iterloop.policy import BASE, BUYERS, BUYERS_V1, BUYER_ARMS, RISK, RISK_V1, RISK_V2, RISK_V3, TRIAL, recommend
from iterloop.policy import ENTRY, ENTRY_ARMS


PROTOCOL = board.parse((Path(__file__).resolve().parents[1] / "iterloop/agent.json").read_bytes())
EXAMPLES = PROTOCOL["synthetic_only"]["risk_trial"]
COUNTER = EXAMPLES["counter"]
PAIR = EXAMPLES["unidentified_pair"]
EXIT = EXAMPLES["exit"]
LATE = EXAMPLES["late_lot"]
STAFF = PROTOCOL["synthetic_only"]["buyer_trial"]
ASK = PROTOCOL["synthetic_only"]["entry_trial"]
LEDGER = dict(profit=1000, sold=750, held=250, other=0)


class RiskTests(unittest.TestCase):
    def test_entry_only_counters_affordable_free_nonpositive_buys(self):
        state = ASK["before"]
        old = dict(board.aggregate([]), risk_trial=RISK)
        for arm in ENTRY_ARMS:
            snap = dict(old, risk_trial=ENTRY, entry_arm=arm)
            for offer in (state, dict(state, quote=10000), dict(state, cash=10400)):
                advice = recommend(offer, BASE, snap)
                self.assertTrue(advice["entry_eligible"])
                self.assertFalse(advice["trigger"])
                self.assertEqual(advice["action"], ASK[arm]["action"])
            for changes in (dict(free_counter=False), dict(cash=10399), dict(actions=["haggle", "pass"]),
                            dict(actions=["accept", "pass"])):
                advice = recommend(dict(state, **changes), BASE, snap)
                self.assertFalse(advice["entry_eligible"])
                self.assertEqual(advice["action"], "pass")
            for other in (COUNTER["before"], PAIR["before"], EXIT["before"], LATE["before"]):
                self.assertEqual(recommend(other, BASE, snap), recommend(other, BASE, old))
            self.assertEqual(recommend(dict(state, quote=9999), BASE, snap)["action"], "accept")
            with self.assertRaises(ValueError):
                recommend(state, TRIAL, snap)
        self.assertEqual(recommend({k: v for k, v in state.items() if k != "free_counter"},
                                   BASE, dict(snap, entry_arm="counter"))["action"], "pass")
        for bad in (dict(state, free_counter=1), dict(state, kind="sell"), dict(state, free_counter=None)):
            with self.assertRaises(ValueError):
                recommend(bad, BASE, snap)
        for invalid in (old, dict(old, risk_trial=BUYERS, buyer_arm="hire"), dict(snap, entry_arm="bad")):
            with self.assertRaises(ValueError):
                recommend(state, BASE, invalid)

    def advice(self, state):
        return recommend(state, TRIAL, dict(board.aggregate([]), risk_trial=RISK))

    def test_only_hire_an_explicit_first_safe_opportunity(self):
        snap = dict(board.aggregate([]), risk_trial=BUYERS, buyer_arm="hire")
        state = dict(STAFF["before"], day=1155, stock=6, cash=90000)
        terms = state["traffic"]
        self.assertEqual(recommend(state, BASE, snap)["suggested_choice"], "buyers")
        self.assertEqual(recommend(state, BASE, snap, buyer_used=True)["suggested_choice"], "decline")
        for changes in (dict(day=1156), dict(stock=5), dict(cash=89999), dict(feasible=["decline"]),
                        dict(traffic=dict(terms, fee=9001)), dict(traffic=dict(terms, from_pct=60)),
                        dict(traffic=dict(terms, to_pct=76)), dict(traffic=dict(terms, safe_game_fee=False))):
            advice = recommend(dict(state, **changes), BASE, snap)
            self.assertFalse(advice["traffic"]["eligible"])
            self.assertEqual(advice["suggested_choice"], "decline")
        for terms_bad in (None, {}, dict(terms, fee=90.0), dict(terms, safe_game_fee=1),
                          dict(terms, to_pct=101), dict(terms, duration=105)):
            with self.assertRaises(ValueError):
                recommend(dict(state, traffic=terms_bad), BASE, snap)
        with self.assertRaises(ValueError):
            recommend(dict(state, feasible=["buyers"]), BASE, snap)
        unpriced = {k: v for k, v in state.items() if k != "traffic"}
        self.assertEqual(recommend(unpriced, BASE, snap)["suggested_choice"], "decline")
        for version in (None, RISK):
            old = dict(board.aggregate([]), risk_trial=version)
            self.assertNotIn("suggested_choice", recommend(unpriced, BASE, old))
            with self.assertRaises(ValueError):
                recommend(state, BASE, old)

    def test_buyer_arms_fix_non_staff_advice_to_direct_reserve_v4(self):
        old = dict(board.aggregate([]), risk_trial=RISK)
        for arm in BUYER_ARMS:
            snap = dict(old, risk_trial=BUYERS, buyer_arm=arm)
            for state in (COUNTER["before"], PAIR["before"], EXIT["before"], LATE["before"],
                          EXAMPLES["authentication"], PROTOCOL["synthetic_only"]["set_menu"]["before"]):
                self.assertEqual(recommend(state, BASE, snap), recommend(state, BASE, old))
            with self.assertRaises(ValueError):
                recommend(STAFF["before"], TRIAL, snap)

    def test_protocol_and_premium_bid(self):
        cmd = PROTOCOL["cli"]["commands"]["start"]
        self.assertTrue(parser().parse_args(cmd["argv"] + cmd["optional_argv"]).risk_trial)
        self.assertFalse(parser().parse_args(cmd["argv"]).risk_trial)
        self.assertEqual(PROTOCOL["risk_trial"]["id"], RISK)
        sale = EXAMPLES["premium_sale"]
        self.assertEqual(recommend(sale, TRIAL, board.aggregate([]))["action"], "haggle")
        self.assertEqual(self.advice(sale)["action"], EXAMPLES["expect_action"])
        self.assertFalse(self.advice(sale)["trigger"])
        self.assertEqual(self.advice(dict(sale, quote=10000))["action"], "pass")
        self.assertEqual(self.advice(dict(sale, actions=["pass"]))["action"], "pass")
        self.assertEqual(self.advice(COUNTER["before"])["action"], "haggle")

    def test_exit_hurdle_and_free_counter_boundary(self):
        before = EXIT["before"]
        self.assertEqual(self.advice(before)["action"], "haggle")
        for quote, action in ((2759, "pass"), (2760, "haggle"), (3000, "haggle"), (3001, "accept")):
            self.assertEqual(self.advice(dict(before, quote=quote))["action"], action)
        for terms in ({}, {"free_counter": False}, {"lot_card": [1, 2]}):
            advice = self.advice(dict(before, exit=terms))
            self.assertEqual(advice["action"], "pass")
            self.assertTrue(advice["exit_analysis"]["review_required"])
            self.assertIsNone(advice["exit_analysis"]["bid_minus_hold"])
        for hold, expected in ((0, "accept"), (2700, "accept"), (2800, "pass"), (3100, "pass")):
            advice = self.advice(dict(before, exit={"hold_value": hold}))
            self.assertEqual(advice["action"], expected)
        premium = dict(EXAMPLES["premium_sale"], exit={"hold_value": 11000})
        self.assertEqual(self.advice(premium)["action"], "pass")
        self.assertEqual(self.advice(dict(before, actions=["pass"]))["action"], "pass")
        for terms in ({"cost": 12}, {"hold_value": True}, {"hold_value": -1}, {"free_counter": 1},
                      {"lot_card": [1, 0]}, {"lot_card": "name"}, None):
            with self.assertRaises(ValueError):
                self.advice(dict(before, exit=terms))
        for version in (None, RISK_V1, RISK_V2):
            snap = dict(board.aggregate([]), risk_trial=version)
            with self.assertRaises(ValueError):
                recommend(before, BASE, snap)
            self.assertEqual(recommend({k: v for k, v in before.items() if k != "exit"},
                                       BASE, snap)["action"], "pass")
        old = dict(board.aggregate([]), risk_trial=RISK_V2)
        self.assertEqual(recommend(PAIR["before"], BASE, old)["suggested_choice"], "lot")

    def test_reserve_rounds_up_and_reranks(self):
        menu = EXAMPLES["wholesale"]
        self.assertEqual(recommend(menu, BASE, board.aggregate([]))["suggested_choice"], "lot")
        self.assertEqual(self.advice(menu)["suggested_choice"], EXAMPLES["expect_choice"])
        self.assertEqual(self.advice(dict(menu, cash=5000))["suggested_choice"], "decline")
        lot = dict(COUNTER["before"], kind="lot", cash=101, quote=76, reference=100,
                   actions=["accept", "pass"])
        self.assertEqual(self.advice(lot)["action"], "pass")
        self.assertEqual(self.advice(dict(lot, quote=75))["action"], "accept")

    def test_late_single_lot_hard_floor_and_spread_boundaries(self):
        lot = dict(EXIT["purchase"], day=841, cash=800, quote=700, reference=840)
        advice = self.advice(lot)
        self.assertEqual(advice["action"], "accept")
        self.assertEqual(advice["capital"]["standard_choice"], "pass")
        for change in (dict(day=840), dict(cash=799), dict(reference=839),
                       dict(quote=701, reference=950), dict(actions=["pass"])):
            self.assertEqual(self.advice({**lot, **change})["action"], "pass")
        self.assertEqual(self.advice(dict(lot, cash=801))["capital"]["minimum_cash"], 101)
        for version in (RISK_V1, RISK_V2, RISK_V3):
            prior = recommend(lot, BASE, dict(board.aggregate([]), risk_trial=version))
            self.assertEqual(prior["action"], "pass")
            self.assertNotIn("capital", prior)
        standard = recommend(lot, BASE, board.aggregate([]))
        self.assertEqual(standard["action"], "accept")
        self.assertNotIn("capital", standard)

    def test_late_menu_requires_strict_incremental_advantage(self):
        before = LATE["before"]
        advice = self.advice(before)
        self.assertEqual(advice["suggested_choice"], "lot")
        self.assertEqual(advice["reserve"], 5000)
        self.assertTrue(advice["quoted_spreads"]["lot"]["within_reserve"])
        capital = advice["capital"]
        self.assertEqual(capital["standard_choice"], "best_two")
        self.assertEqual((capital["lot_spread"], capital["rival_ceiling"]), (7200, 2600))
        self.assertEqual(capital["needed_release"], 3600)
        self.assertEqual(self.advice(dict(before, day=840))["suggested_choice"], "best_two")
        for price, expected in ((17399, "best_two"), (17400, "best_two"), (17401, "lot")):
            offers = dict(before["offers"], best_two=dict(quantity=2, quote=price))
            self.assertEqual(self.advice(dict(before, offers=offers))["suggested_choice"], expected)
            exact = {k: v for k, v in before.items() if k != "pool_references"}
            exact["offers"] = {k: dict(v, reference=40800 if k == "lot" else 21000)
                               for k, v in offers.items()}
            self.assertEqual(self.advice(exact)["suggested_choice"], expected)
        pair = dict(before, feasible=["best_two", "decline"], cash=22000,
                    offers={"best_two": before["offers"]["best_two"]})
        self.assertEqual(self.advice(pair)["suggested_choice"], "decline")
        self.assertFalse(self.advice(pair)["capital"]["lot_enabled"])
        missing = {k: v for k, v in before.items() if k not in ("pool_references", "offers")}
        self.assertNotIn("suggested_choice", self.advice(missing))

    def test_wholesale_prices_do_not_identify_a_pair(self):
        state = PAIR["before"]
        for policy in (BASE, TRIAL):
            advice = recommend(state, policy, dict(board.aggregate([]), risk_trial=RISK))
            self.assertEqual(advice["action"], "review")
            self.assertEqual(advice["suggested_choice"], PAIR["expect_choice"])
            self.assertEqual(advice["quoted_spreads"], PAIR["expect_spreads"])
        self.assertEqual(self.advice(dict(state, cash=14080))["suggested_choice"], "lot")
        self.assertEqual(self.advice(dict(state, cash=14079))["suggested_choice"], "best_two")
        self.assertEqual(self.advice(dict(state, cash=7919))["suggested_choice"], "decline")
        self.assertNotIn("suggested_choice", self.advice({k: v for k, v in state.items()
                                                         if k not in ("pool_references", "offers")}))
        for trial in (None, RISK_V1):
            with self.assertRaises(ValueError):
                recommend(state, BASE, dict(board.aggregate([]), risk_trial=trial))
        old = dict(board.aggregate([]), risk_trial=RISK_V1)
        self.assertEqual(recommend(EXAMPLES["wholesale"], BASE, old)["suggested_choice"], "best_two")
        self.assertNotIn("suggested_choice", recommend(EXAMPLES["authentication"], BASE, old))

    def test_bounds_match_every_possible_pair_including_ties_and_repeats(self):
        for refs, cash, lot, pair in product(([5, 3, 7, 5], [4, 4, 4, 4], [8, 2, 1]),
                                            (12, 20, 40), (7, 9, 12, 15, 21), (3, 6, 7, 9, 14)):
            offers = dict(lot=dict(quantity=len(refs), quote=lot), best_two=dict(quantity=2, quote=pair))
            state = dict(PAIR["before"], pool_references=refs, cash=cash, offers=offers)
            winners = set()
            for a, b in combinations(refs, 2):
                spreads = {}
                if lot * 4 <= cash * 3:
                    spreads["lot"] = sum(refs) - lot
                if pair * 4 <= cash * 3:
                    spreads["best_two"] = a + b - pair
                best = max(spreads.values(), default=0)
                if best <= 0:
                    winners.add("decline")
                else:
                    winners.update(k for k, v in spreads.items() if v == best)
            expected = winners.pop() if len(winners) == 1 else None
            self.assertEqual(self.advice(state).get("suggested_choice"), expected, state)

    def test_bounded_wholesale_requires_consistent_inputs(self):
        state = PAIR["before"]
        lot, pair = state["offers"]["lot"], state["offers"]["best_two"]
        for bad in (dict(kind="full_set"), dict(pool_references=[1, 2, 3]),
                    dict(pool_references=[1, 2, 3, True]), dict(pool_references=[1, 2, 0, 3]),
                    dict(pool_references=None), dict(offers={"lot": lot}),
                    dict(feasible=["lot", "best_two"]), dict(offers=dict(lot=lot, best_two=dict(pair, quote=0))),
                    dict(offers=dict(lot=lot, best_two=dict(pair, reference=3000))),
                    dict(offers=dict(lot=lot, best_two=dict(pair, quantity=3)))):
            with self.assertRaises(ValueError):
                self.advice({**state, **bad})
        only_pair = dict(state, feasible=["best_two", "decline"], offers={"best_two": pair})
        self.assertEqual(self.advice(only_pair)["suggested_choice"], "best_two")
        self.assertNotIn("suggested_choice", self.advice(dict(only_pair, pool_references=[100, 100, 3500, 5000])))

    def test_over_budget_options_do_not_require_hypothetical_terms(self):
        card = dict(EXAMPLES["authentication"], cash=10000)
        def choice(**changes):
            return self.advice(dict(card, auth={**card["auth"], **changes})).get("suggested_choice")
        checked = dict(failure_cost=300, success_cost=7300, commits=True)
        self.assertEqual(choice(quote=7501, **checked), "verify")
        self.assertIsNone(choice(quote=7500, **checked))
        for over in ("fee", "failure_cost"):
            self.assertEqual(choice(fake_loss=6000, **{over: 7501}), "buy_unchecked")
        for over in ("real_price", "success_cost"):
            self.assertEqual(choice(fake_loss=6000, commits=True, **{over: 7501}), "buy_unchecked")
            self.assertIsNone(choice(fake_loss=6000, commits=False, **{over: 7501}))
            self.assertIsNone(choice(fake_loss=6000, **{over: 7501}))
        self.assertEqual(choice(quote=7501, fee=7501), "pass")
        self.assertIsNone(choice(fake_loss=6000, real_price=7500))

    def test_authentication_is_conditional_on_actual_terms(self):
        card = EXAMPLES["authentication"]
        self.assertNotIn("suggested_choice", self.advice(card))
        self.assertEqual(self.advice(card)["analysis"]["max_fake_loss_for_positive_edge"], 11999)
        with self.assertRaises(ValueError):
            recommend(card, BASE, board.aggregate([]))
        terms = dict(card["auth"], fake_loss=6000, failure_cost=300, success_cost=7300, commits=True)
        def choice(**changes):
            return self.advice(dict(card, auth={**terms, **changes})).get("suggested_choice")
        self.assertEqual(choice(), "verify")
        self.assertEqual(choice(genuine_bps=10000), "buy_unchecked")
        self.assertEqual(choice(genuine_bps=0), "pass")
        self.assertIsNone(choice(commits=False))
        self.assertIsNone(choice(failure_cost=800))
        self.assertEqual(self.advice(dict(card, cash=7000, auth=terms))["suggested_choice"], "pass")
        for field in ("fake_loss", "failure_cost", "success_cost", "commits"):
            partial = {k: v for k, v in terms.items() if k != field}
            self.assertNotIn("suggested_choice", self.advice(dict(card, auth=partial)))
        for bad in (dict(genuine_bps=10001), dict(quote=True), dict(fee=-1), dict(name="text"),
                    dict(success_cost=100), dict(commits=1), dict(genuine_bps=0.8)):
            with self.assertRaises(ValueError):
                choice(**bad)


class StudyTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.shared = self.home / "board"
        self.shared.mkdir()

    def start(self, db, arm):
        with patch("iterloop.journal.secrets.choice", return_value=arm):
            run = journal.start(db, self.shared, risk_trial=True)
        self.assertEqual(run["policy"], arm)
        self.assertIsNone(run["board"]["assignment"])
        self.assertEqual(journal.status(db)["risk_trial"], RISK)
        return run["run"]

    def act(self, db, state, intent, result):
        token = journal.advise(db, state)["pending"]
        journal.attempt(db, token, intent)
        return journal.confirm(db, token, result)

    def counter(self, db, outcome="improved"):
        return self.act(db, COUNTER["before"], COUNTER["intent"],
                        dict(COUNTER["result"], outcome=outcome))

    def direct(self, db):
        self.act(db, COUNTER["before"], {"action": "accept"},
                 dict(COUNTER["settlement"], cash=35400))

    def start_buyer(self, db, arm):
        with patch("iterloop.journal.secrets.choice", return_value=arm):
            return journal.start(db, self.shared, buyer_trial=True)["run"]

    def start_entry(self, db, arm="counter"):
        with patch("iterloop.journal.secrets.choice", return_value=arm) as draw:
            run = journal.start(db, self.shared, entry_trial=True)
        draw.assert_called_once_with(ENTRY_ARMS)
        return run["run"]

    def test_entry_restart_link_and_exact_settlement(self):
        with journal.journal(self.home) as db:
            run = self.start_entry(db)
            result = self.act(db, ASK["before"], dict(action="haggle"), ASK["counter"])
        with journal.journal(self.home) as db:
            self.assertEqual(journal.status(db)["entry_arm"], "counter")
            link = dict(counter_token=result["counter_token"])
            for changes in ({}, dict(counter_token="wrong"), dict(link, day=71),
                            dict(link, actions=ASK["before"]["actions"])):
                with self.assertRaises(ValueError):
                    journal.advise(db, dict(ASK["follow"], **changes))
            step = journal.advise(db, dict(ASK["follow"], counter_token=result["counter_token"]))
            self.assertEqual(step["action"], "accept")
            self.assertNotEqual(step["pending"], result["counter_token"])
            journal.attempt(db, step["pending"], {"action": "accept"})
            for bad in (dict(ASK["settlement"], cash=15701), dict(ASK["settlement"], stock=5)):
                with self.assertRaises(ValueError):
                    journal.confirm(db, step["pending"], bad)
            journal.confirm(db, step["pending"], ASK["settlement"])
            closed = journal.finish(db, self.shared, run, LEDGER, all_decisions=True)
            self.assertEqual(closed["evidence"], "partial")
            self.assertNotIn("entry_arm", board.read_board(self.shared)[0])
            arm = study.evaluate(db, ENTRY)["arms"]["counter"]
            self.assertEqual((arm["opportunities"], arm["conversions"]), (1, 1))
            record, = arm["runs"]
            purchase, = record["offers"]
            self.assertEqual(purchase["debit"], 9300)
            self.assertEqual(purchase["displayed_profit_change"], 315)
            self.assertEqual(record["closing_profit"], 1000)

    def test_entry_reprices_only_with_strict_discount_and_rounded_reserve(self):
        with journal.journal(self.home) as db:
            for cash, quote, expected in ((12001, 9000, "accept"), (12001, 9001, "pass"),
                                          (25000, 9999, "accept"), (25000, 10000, "pass"),
                                          (25000, 10001, "pass"), (25000, 10400, "pass")):
                run = self.start_entry(db)
                result = dict(ASK["counter"], cash=cash, outcome="retained" if quote == 10400 else "improved")
                link = self.act(db, dict(ASK["before"], cash=cash), dict(action="haggle"), result)
                follow = dict(ASK["follow"], quote=quote, cash=cash, counter_token=link["counter_token"])
                step = journal.advise(db, follow)
                self.assertEqual(step["reserve"], 3001 if cash == 12001 else 6250)
                self.assertEqual(step["action"], expected)
                journal.attempt(db, step["pending"], dict(action="pass"))
                journal.confirm(db, step["pending"], dict(ASK["pass"], cash=cash))
                journal.finish(db, self.shared, run, LEDGER)
            arm = study.evaluate(db, ENTRY)["arms"]["counter"]
            self.assertEqual((arm["opportunities"], arm["conversions"], arm["incomplete"]), (6, 0, 0))
            self.assertEqual(arm["runs"][0]["deviations"], 1)

    def test_entry_walk_unmarked_and_missing_followup_never_count_as_conversions(self):
        with journal.journal(self.home) as db:
            run = self.start_entry(db)
            self.act(db, ASK["before"], dict(action="haggle"), dict(ASK["counter"], outcome="walked"))
            self.act(db, ASK["before"], dict(action="haggle"), ASK["counter"])
            journal.finish(db, self.shared, run, LEDGER)
            run = self.start_entry(db)
            token = journal.advise(db, ASK["before"])["pending"]
            journal.confirm(db, token, ASK["counter"])
            with self.assertRaises(ValueError):
                journal.advise(db, ASK["follow"])
            journal.finish(db, self.shared, run, LEDGER)
            arm = study.evaluate(db, ENTRY)["arms"]["counter"]
            self.assertEqual((arm["opportunities"], arm["conversions"], arm["incomplete"]), (3, 0, 2))
            walk, missing = arm["runs"][0]["offers"]
            self.assertEqual(walk["outcome"], "walked")
            self.assertIsNone(missing["debit"])
            self.assertIsNone(missing["displayed_profit_change"])

    def test_entry_no_hires_and_no_replacements_or_pooling(self):
        with journal.journal(self.home) as db, patch("iterloop.study.SAMPLE", 2):
            journal.exclude(db, self.start_entry(db))
            for arm in ("counter", "pass", "pass", "counter"):
                run = self.start_entry(db, arm)
                state = {k: v for k, v in STAFF["before"].items() if k != "traffic"}
                step = journal.advise(db, state)
                self.assertEqual(step["suggested_choice"], "decline")
                with self.assertRaises(ValueError):
                    journal.attempt(db, step["pending"], STAFF["hire"]["intent"])
                journal.attempt(db, step["pending"], STAFF["no_hire"]["intent"])
                for changed in (dict(cash=state["cash"] - 1), dict(stock=state["stock"] + 1)):
                    with self.assertRaises(ValueError):
                        journal.confirm(db, step["pending"], dict(STAFF["no_hire"]["result"], **changed))
                journal.confirm(db, step["pending"], STAFF["no_hire"]["result"])
                self.act(db, dict(COUNTER["before"], day=120), dict(action="accept"),
                         dict(COUNTER["settlement"], cash=35400))
                journal.finish(db, self.shared, run, LEDGER)
            result = study.evaluate(db, ENTRY)
            self.assertEqual(result["status"], "incomplete")
            self.assertFalse(result["policy_credit"])
            counter, control = (result["arms"][k] for k in ENTRY_ARMS)
            self.assertEqual((counter["assigned"], counter["excluded"], counter["outside_sample"]), (3, 1, 1))
            self.assertIsNone(counter["mean_closing_profit"])
            self.assertEqual(control["no_opportunity"], 2)
            self.assertEqual(control["mean_closing_profit"], 1000)
            self.assertEqual(study.evaluate(db)["observed"]["buy"], {})
            self.assertEqual(study.evaluate(db, BUYERS)["arms"]["hire"]["assigned"], 0)

    def test_hire_once_across_restart_exact_fee_and_separate_window(self):
        state, hire = STAFF["before"], STAFF["hire"]
        with journal.journal(self.home) as db:
            run = self.start_buyer(db, "hire")
            self.act(db, dict(state, traffic=dict(state["traffic"], safe_game_fee=False)),
                     STAFF["no_hire"]["intent"], STAFF["no_hire"]["result"])
            token = journal.advise(db, state)["pending"]
            with self.assertRaises(ValueError):
                journal.attempt(db, token, dict(action="review", choice="sellers"))
            journal.attempt(db, token, hire["intent"])
            with self.assertRaises(ValueError):
                journal.advance(db, token, dict(new_event=True, no_cost=True, delivered=0, next=EXIT["before"]))
            for bad in (dict(cash=111001), dict(stock=7), dict(cash=120000)):
                with self.assertRaises(ValueError):
                    journal.confirm(db, token, dict(hire["result"], **bad))
            journal.confirm(db, token, hire["result"])
        with journal.journal(self.home) as db:
            again = journal.advise(db, dict(state, day=89, cash=111000, profit=-3500))
            self.assertEqual(again["suggested_choice"], "decline")
            with self.assertRaises(ValueError):
                journal.attempt(db, again["pending"], hire["intent"])
            journal.attempt(db, again["pending"], STAFF["no_hire"]["intent"])
            journal.confirm(db, again["pending"], dict(STAFF["no_hire"]["result"], cash=111000, profit=-3500))
            sale = dict(day=193, cash=111000, stock=8, profit=-3500, kind="sell",
                        actions=["accept", "pass"], quote=10500, reference=10000)
            sold = dict(action="accept", outcome="settled", cash=121500, stock=7, profit=-3220)
            self.act(db, sale, dict(action="accept"), sold)
            self.act(db, dict(sale, day=194, cash=121500, stock=7, profit=-3220),
                     dict(action="accept"), dict(sold, cash=132000, stock=6, profit=-2940))
            finish = journal.finish(db, self.shared, run, LEDGER, all_decisions=True)
            self.assertEqual(finish["evidence"], "partial")
            self.assertFalse(finish["eligible_for_policy"])
            result = study.evaluate(db, BUYERS)
            self.assertFalse(result["policy_credit"])
            arm = result["arms"]["hire"]
            self.assertEqual(arm["verified_hires"], 1)
            row, = arm["runs"]
            self.assertEqual(row["closing_profit"], 1000)
            self.assertEqual(row["failed_checks"], {"terms": 1, "first": 1})
            offer = row["opportunity"]
            self.assertEqual(offer["step"], 2)
            self.assertEqual((offer["fee_paid"], offer["displayed_profit_change"]), (9000, -5500))
            self.assertEqual(offer["window"], dict(single_bids=1, sales=1, units=1, proceeds=10500,
                                                  sale_profit_change=280, unverified_steps=0))
            self.assertEqual(study.evaluate(db)["observed"]["sell"], {})
            self.assertNotIn("buyer_arm", board.read_board(self.shared)[0])

    def test_unverified_buyer_attempt_spent_across_restart_without_attribution(self):
        data = STAFF["unverified"]["advance"]
        contract = PROTOCOL["inputs"]["advance"]["buyer_attempt"]
        self.assertEqual(set(data), set(contract["required"]))
        with journal.journal(self.home) as db:
            run = self.start_buyer(db, "hire")
            old = journal.advise(db, STAFF["before"])["pending"]
            journal.attempt(db, old, STAFF["hire"]["intent"])
        with journal.journal(self.home) as db:
            result = journal.advance(db, old, data)
            new = result["pending"]
            self.assertNotEqual(new, old)
            self.assertFalse(result["eligible_for_policy"])
            self.assertEqual((result["unverified_step"], result["step"], result["action"]), (1, 2, "accept"))
            with self.assertRaises(ValueError):
                journal.advance(db, old, data)
            with self.assertRaises(ValueError):
                journal.confirm(db, old, STAFF["hire"]["result"])
        with journal.journal(self.home) as db:
            status = journal.status(db)
            self.assertEqual(status["pending"], new)
            self.assertEqual(status["last"]["before"], data["next"])
            self.assertEqual(status["unverified_steps"], [
                dict(step=1, kind="staff", next_day=91, unattributed_cash_change=-9000)])
            journal.attempt(db, new, dict(action="accept"))
            journal.confirm(db, new, dict(action="accept", outcome="settled", stock=7,
                                          cash=121500, profit=-2700))
            later = journal.advise(db, dict(STAFF["before"], day=95, cash=121500, stock=7, profit=-2700))
            self.assertEqual(later["suggested_choice"], "decline")
            with self.assertRaises(ValueError):
                journal.attempt(db, later["pending"], STAFF["hire"]["intent"])
            journal.attempt(db, later["pending"], STAFF["no_hire"]["intent"])
            journal.confirm(db, later["pending"], dict(STAFF["no_hire"]["result"], cash=121500,
                                                      stock=7, profit=-2700))
            closed = journal.finish(db, self.shared, run, LEDGER, all_decisions=True)
            self.assertEqual(closed["contexts"]["staff"]["choices"], {"decline": 1})
            self.assertFalse(closed["eligible_for_policy"])
            self.assertEqual(closed["evidence"], "partial")
            arm = study.evaluate(db, BUYERS)["arms"]["hire"]
            self.assertEqual((arm["verified_hires"], arm["verified_declines"], arm["unverified"]), (0, 0, 1))
            row, = arm["runs"]
            self.assertEqual(row["closing_profit"], LEDGER["profit"])
            offer = row["opportunity"]
            self.assertEqual(offer["unattributed_cash_change"], -9000)
            for key in ("actual", "fee_paid", "displayed_profit_change"):
                self.assertIsNone(offer[key])
            self.assertEqual(offer["window"]["proceeds"], 10500)
            self.assertEqual(offer["window"]["sale_profit_change"], 300)

    def test_buyer_gap_rejects_ambiguous_transitions_and_cash_only_confirmation(self):
        data = STAFF["unverified"]["advance"]
        with journal.journal(self.home) as db:
            self.start_buyer(db, "hire")
            token = journal.advise(db, STAFF["before"])["pending"]
            with self.assertRaises(ValueError):
                journal.advance(db, token, data)
            journal.attempt(db, token, STAFF["hire"]["intent"])
            before = journal.status(db)
            cash_only = STAFF["hire"]["result"].copy()
            del cash_only["hire_evidence"]
            for result in (cash_only, dict(cash_only, hire_evidence="debit")):
                with self.assertRaises(ValueError):
                    journal.confirm(db, token, result)
            changes = [dict(new_event=1), dict(unverified_buyer_attempt=False), dict(no_cost=True),
                       dict(delivered=0), dict(next=STAFF["before"]), dict(next=None)]
            for bad in (dict(day=88), dict(day=87), dict(kind="buy"), dict(stock=9), dict(stock=7),
                        dict(cash=111001), dict(cash=110999), dict(cash=120000), dict(quote=0)):
                changes.append(dict(next=dict(data["next"], **bad)))
            for change in changes:
                with self.subTest(change=change), self.assertRaises(ValueError):
                    journal.advance(db, token, dict(data, **change))
                self.assertEqual(journal.status(db), before)
            journal.confirm(db, token, dict(cash_only, hire_evidence="feedback"))

    def test_buyer_gap_not_available_to_declines_or_other_trials(self):
        with journal.journal(self.home) as db:
            for arm in ("hire", "no_hire", None):
                run = self.start_buyer(db, arm) if arm else self.start(db, BASE)
                state = STAFF["before"].copy()
                if not arm:
                    del state["traffic"]
                token = journal.advise(db, state)["pending"]
                journal.attempt(db, token, STAFF["no_hire" if arm else "hire"]["intent"])
                with self.assertRaises(ValueError):
                    journal.advance(db, token, STAFF["unverified"]["advance"])
                self.assertEqual(journal.status(db)["pending"], token)
                journal.exclude(db, run)

    def test_pinned_pilot_cannot_advance_or_replace_exclusions(self):
        with journal.journal(self.home) as db, patch.object(study, "SAMPLE", 1):
            run = self.start_buyer(db, "hire")
            token = journal.advise(db, STAFF["before"])["pending"]
            journal.attempt(db, token, STAFF["hire"]["intent"])
            pilot = dict(board.parse(journal.active(db)["snapshot"]), risk_trial=BUYERS_V1)
            db.execute("UPDATE runs SET snapshot=? WHERE id=?", (board.encode(pilot), run))
            self.assertEqual(journal.status(db)["risk_trial"], "buyers-v1")
            with self.assertRaisesRegex(ValueError, "pinned client"):
                journal.advance(db, token, STAFF["unverified"]["advance"])
            with self.assertRaisesRegex(ValueError, "pinned client"):
                journal.exclude(db, run)
            self.assertEqual(journal.status(db)["pending"], token)
            # Model the original client archiving its own unverifiable slot.
            db.execute("UPDATE runs SET state='excluded' WHERE id=?", (run,))
            first = study.evaluate(db, "buyers-v1")
            self.assertEqual(first["status"], "incomplete")
            self.assertEqual(first["arms"]["hire"]["excluded"], 1)
            fresh = self.start_buyer(db, "hire")
            self.assertEqual(journal.status(db)["risk_trial"], "buyers-v2")
            self.direct(db)
            journal.finish(db, self.shared, fresh, LEDGER)
            self.assertEqual(study.evaluate(db, "buyers-v1"), first)
            arm = study.evaluate(db, "buyers-v2")["arms"]["hire"]
            self.assertEqual((arm["assigned"], arm["closed"], arm["excluded"]), (1, 1, 0))

    def test_staff_gap_spends_opportunity_without_fabricating_a_control(self):
        with journal.journal(self.home) as db:
            for arm in BUYER_ARMS:
                run = self.start_buyer(db, arm)
                token = journal.advise(db, STAFF["before"])["pending"]
                if arm == "no_hire":
                    with self.assertRaises(ValueError):
                        journal.attempt(db, token, STAFF["hire"]["intent"])
                journal.attempt(db, token, STAFF["no_hire"]["intent"])
                next_state = dict(day=89, kind="auction", stock=8, cash=120000, profit=2000)
                data = dict(new_event=True, no_cost=True, delivered=0, next=next_state)
                step = journal.advance(db, token, data)
                journal.attempt(db, step["pending"], dict(action="review", choice="hold"))
                later = journal.advance(db, step["pending"], dict(data, next=dict(STAFF["before"], day=90)))
                self.assertEqual(later["suggested_choice"], "decline")
                journal.attempt(db, later["pending"], STAFF["no_hire"]["intent"])
                with self.assertRaises(ValueError):
                    journal.confirm(db, later["pending"], dict(STAFF["no_hire"]["result"], cash=119999))
                journal.confirm(db, later["pending"], STAFF["no_hire"]["result"])
                journal.finish(db, self.shared, run, LEDGER)
            for arm in study.evaluate(db, BUYERS)["arms"].values():
                self.assertEqual((arm["unverified"], arm["verified_declines"]), (1, 0))
                row, = arm["runs"]
                self.assertEqual(row["gaps"], 2)
                for key in ("actual", "fee_paid", "displayed_profit_change"):
                    self.assertIsNone(row["opportunity"][key])

    def test_verified_no_hire_and_unmarked_staff_are_distinct(self):
        with journal.journal(self.home) as db:
            for arm in BUYER_ARMS:
                run = self.start_buyer(db, arm)
                example = STAFF[arm]
                token = journal.advise(db, STAFF["before"])["pending"]
                if arm == "no_hire":
                    journal.attempt(db, token, example["intent"])
                journal.confirm(db, token, example["result"])
                journal.finish(db, self.shared, run, LEDGER)
            arms = study.evaluate(db, BUYERS)["arms"]
            self.assertEqual(arms["hire"]["unverified"], 1)
            self.assertEqual(arms["hire"]["verified_hires"], 0)
            self.assertEqual(arms["no_hire"]["verified_declines"], 1)
            self.assertEqual(arms["no_hire"]["runs"][0]["opportunity"]["fee_paid"], 0)

    def test_buyer_slots_count_no_exposure_and_exclusions_without_replacement(self):
        with journal.journal(self.home) as db, patch.object(study, "SAMPLE", 2):
            journal.exclude(db, self.start_buyer(db, "hire"))
            for arm in ("hire", "hire", "no_hire", "no_hire"):
                run = self.start_buyer(db, arm)
                self.direct(db)
                journal.finish(db, self.shared, run, LEDGER)
            run = self.start(db, BASE)
            self.direct(db)
            journal.finish(db, self.shared, run, LEDGER)
            result = study.evaluate(db, BUYERS)
            self.assertEqual(result["status"], "incomplete")
            hire = result["arms"]["hire"]
            self.assertIsNone(hire["mean_closing_profit"])
            self.assertEqual((hire["excluded"], hire["outside_sample"], hire["no_opportunity"]), (1, 1, 1))
            self.assertEqual(result["arms"]["no_hire"]["mean_closing_profit"], LEDGER["profit"])
            self.assertEqual(study.evaluate(db)["arms"][BASE]["assigned"], 1)

    def test_exit_chain_separates_displayed_profit_proceeds_and_ledger(self):
        with journal.journal(self.home) as db:
            run = self.start(db, BASE)
            pending = journal.advise(db, EXIT["purchase"])["pending"]
            journal.attempt(db, pending, {"action": "accept"})
            for prices in ([6000], [1, 2, 3], [True, 1, 5998], [-1, 1, 6000], None):
                with self.assertRaises(ValueError):
                    journal.confirm(db, pending, dict(EXIT["purchased"], lot_prices=prices))
            journal.confirm(db, pending, EXIT["purchased"])
            for card in ([2, 1], [1, 4]):
                with self.assertRaises(ValueError):
                    journal.advise(db, dict(EXIT["before"], exit={"lot_card": card}))
            step = journal.advise(db, EXIT["before"])
            self.assertEqual(step["exit_analysis"]["lot_price"], 2400)
            journal.attempt(db, step["pending"], {"action": "haggle"})
            token = journal.confirm(db, step["pending"], EXIT["counter"])["counter_token"]
            follow = dict(EXIT["follow"], counter_token=token)
            for changed in ({}, {"lot_card": [1, 1]}, {"lot_card": [1, 2], "hold_value": 3000}):
                with self.assertRaises(ValueError):
                    journal.advise(db, dict(follow, exit=changed))
            step = journal.advise(db, follow)
            self.assertEqual(step["action"], "accept")
            journal.attempt(db, step["pending"], {"action": "accept"})
            for bad in ({"stock": 2}, {"cash": 21099}, {"lot_prices": []}):
                with self.assertRaises(ValueError):
                    journal.confirm(db, step["pending"], {**EXIT["settled"], **bad})
            journal.confirm(db, step["pending"], EXIT["settled"])
            with self.assertRaises(ValueError):
                journal.advise(db, EXIT["before"])
            for bad in ([[1, 2]], [[2, 1]], [[1, 1], [1, 1]], None):
                with self.assertRaises(ValueError):
                    journal.finish(db, self.shared, run, dict(EXIT["ledger"], unsold_lot_cards=bad))
            closed = journal.finish(db, self.shared, run, EXIT["ledger"], all_decisions=True)
            self.assertFalse(closed["eligible_for_policy"])
            study_result = study.evaluate(db)
            self.assertFalse(study_result["policy_credit"])
            self.assertIsNone(study.evaluate(db, RISK_V2)["exits"])
            exits = study_result["exits"]
            self.assertEqual((exits["displayed_profit_change"], exits["proceeds"]), (60, 3100))
            self.assertEqual((exits["complete"], exits["settlements"]), (1, 1))
            measured, = exits["runs"]
            offer, = measured["offers"]
            self.assertEqual((offer["quote"], offer["lot_price"]), (2800, 2400))
            self.assertIsNone(offer["hold_value"])
            self.assertEqual(measured["closing_ledger"], EXIT["ledger"])
            for key in ("ledger_cost_basis", "unsold_lot_cards", "itemized_closing_value"):
                self.assertIsNone(measured[key])
        public = board.encode(board.read_board(self.shared))
        for key in ("lot_price", "lot_card", "closing_ledger", "hold_value", "free_counter"):
            self.assertNotIn(key, public)

    def test_direct_sale_against_supported_hold_value_is_not_a_counter(self):
        with journal.journal(self.home) as db:
            run = self.start(db, TRIAL)
            self.act(db, PAIR["before"], PAIR["intent"],
                     dict(PAIR["result"], lot_prices=[2700, 2200, 3000, 2660]))
            bid = dict(EXIT["before"], cash=5440, stock=7, profit=900,
                       exit={"lot_card": [1, 3], "hold_value": 2700})
            self.act(db, bid, {"action": "accept"}, dict(EXIT["settled"], cash=8240, stock=6))
            journal.finish(db, self.shared, run, EXIT["ledger"])
            exits = study.evaluate(db)["exits"]
            self.assertEqual(exits["counters"], 0)
            self.assertIsNone(exits["displayed_profit_change"])
            offer, = exits["runs"][0]["offers"]
            self.assertTrue(offer["followed"])
            self.assertEqual((offer["lot_price"], offer["hold_value"]), (3000, 2700))
            self.assertEqual((offer["displayed_profit_change"], offer["proceeds"]), (-40, 2800))

    def test_counter_walk_pass_and_unsettled_quote(self):
        with journal.journal(self.home) as db:
            for arm, outcome in ((BASE, "walked"), (TRIAL, "retained"), (BASE, "improved")):
                run = self.start(db, arm)
                purchased = {k: v for k, v in EXIT["purchased"].items() if k != "lot_prices"}
                self.act(db, EXIT["purchase"], {"action": "accept"}, purchased)
                result = self.act(db, EXIT["before"], {"action": "haggle"},
                                  dict(EXIT["counter"], outcome=outcome))
                if outcome == "retained":
                    follow = dict(EXIT["follow"], counter_token=result["counter_token"], quote=2800)
                    self.act(db, follow, {"action": "pass"},
                             dict(EXIT["counter"], action="pass", outcome="passed", profit=798))
                journal.finish(db, self.shared, run, dict(LEDGER, unsold_lot_cards=[[1, 2]]))
            exits = study.evaluate(db)["exits"]
            self.assertEqual(exits["status"], "incomplete")
            self.assertEqual((exits["counters"], exits["complete"], exits["settlements"]), (3, 2, 0))
            self.assertEqual((exits["displayed_profit_change"], exits["proceeds"]), (3, 0))
            for item in exits["runs"]:
                self.assertEqual(item["unsold_lot_cards"], [[1, 2]])
                self.assertIsNone(item["purchases"][0]["lot_prices"])
                self.assertIsNone(item["offers"][0]["lot_price"])
            self.assertIsNone(exits["runs"][-1]["offers"][0]["displayed_profit_change"])

    def test_wholesale_spread_is_not_displayed_profit_or_proof_of_purchase(self):
        with journal.journal(self.home) as db:
            run = self.start(db, TRIAL)
            token = journal.advise(db, PAIR["before"])["pending"]
            journal.attempt(db, token, PAIR["intent"])
            for bad in (dict(stock=5), dict(cash=5439)):
                with self.assertRaises(ValueError):
                    journal.confirm(db, token, {**PAIR["result"], **bad})
            effect = journal.confirm(db, token, PAIR["result"])
            self.assertEqual(effect["delta_profit"], PAIR["expect_displayed_delta"])
            self.assertNotEqual(effect["delta_profit"], PAIR["expect_spreads"]["lot"]["min_spread"])
            self.assertEqual(journal.finish(db, self.shared, run, LEDGER)["evidence"], "partial")
            self.assertEqual(study.evaluate(db)["arms"][TRIAL]["scored"], 0)
            self.assertNotIn("pool_references", board.encode(board.read_board(self.shared)))

    def test_late_exception_consumed_once_and_immediate_estimate_stays_private(self):
        with journal.journal(self.home) as db:
            run = self.start(db, BASE)
            self.act(db, LATE["before"], LATE["intent"], LATE["result"])
        with journal.journal(self.home) as db:
            later = dict(EXIT["purchase"], day=1100, cash=6400, stock=12,
                         profit=8660, quote=5500, reference=8000)
            fresh = recommend(later, BASE, dict(board.aggregate([]), risk_trial=RISK))
            self.assertEqual(fresh["action"], "accept")
            decision = journal.advise(db, later)
            self.assertEqual(decision["action"], "pass")
            self.assertTrue(decision["capital"]["already_used"])
            token = decision["pending"]
            journal.attempt(db, token, dict(action="pass"))
            passed = dict(action="pass", outcome="passed", cash=6400, stock=12, profit=8660)
            with self.assertRaises(ValueError):
                journal.confirm(db, token, dict(passed, isolated_worth=LATE["result"]["isolated_worth"]))
            journal.confirm(db, token, passed)
            journal.finish(db, self.shared, run, LEDGER)
            measured, = study.evaluate(db)["capital"]
            first, second = measured["late_offers"]
            self.assertTrue(first["exception"])
            self.assertFalse(second["exception"])
            self.assertEqual(first["cash_after"], 6400)
            self.assertEqual(second["actual"], "pass")
            trade, = measured["isolated_trades"]
            self.assertEqual(trade["estimated_change"], 3660)
            self.assertEqual(trade["displayed_profit_change"], 3660)
            self.assertTrue(trade["under_one_cent"])
            self.assertIsNone(study.evaluate(db, RISK_V3)["capital"])
        shared = board.encode(board.read_board(self.shared))
        for field in ("isolated_worth", "capital", "standard_choice", "estimated_change"):
            self.assertNotIn(field, shared)

    def test_verified_late_refusal_keeps_disabled_or_unknown_lot_visible(self):
        with journal.journal(self.home) as db:
            run = self.start(db, BASE)
            base = dict(day=900, kind="wholesale", stock=3, cash=100, profit=100)
            intent = dict(action="review", choice="decline")
            result = dict(intent, outcome="verified", stock=3, cash=100, profit=100)
            for state in (dict(base, feasible=["decline"], offers={}), base):
                self.act(db, state, intent, result)
            journal.finish(db, self.shared, run, LEDGER)
            disabled, unknown = study.evaluate(db)["capital"][0]["late_offers"]
            self.assertFalse(disabled["lot_enabled"])
            self.assertIsNone(unknown["lot_enabled"])
            for offer in (disabled, unknown):
                self.assertEqual(offer["actual"], "decline")
                self.assertFalse(offer["exception"])
                self.assertIsNone(offer["quoted_cash_left"])

    def test_unverified_decline_neither_consumes_nor_scores_capital(self):
        with journal.journal(self.home) as db:
            run = self.start(db, TRIAL)
            token = journal.advise(db, LATE["before"])["pending"]
            journal.attempt(db, token, dict(action="review", choice="decline"))
            lot = dict(EXIT["purchase"], cash=40000, stock=8, profit=5000,
                       quote=33600, reference=40800, day=1100)
            decision = journal.advance(db, token, dict(new_event=True, no_cost=True, delivered=0, next=lot))
            self.assertTrue(decision["capital"]["exception"])
            token = decision["pending"]
            journal.attempt(db, token, dict(action="accept"))
            result = dict(action="accept", outcome="settled", cash=6400, stock=12, profit=8659)
            for bad in (None, {"before": 0, "after": 0}, {"before": True, "after": 1},
                        {"before": 1}, {"before": 1, "after": -1}):
                with self.assertRaises(ValueError):
                    journal.confirm(db, token, dict(result, isolated_worth=bad))
            journal.confirm(db, token, dict(result, isolated_worth=LATE["result"]["isolated_worth"]))
            journal.finish(db, self.shared, run, LEDGER)
            measured, = study.evaluate(db)["capital"]
            self.assertEqual(len(measured["late_offers"]), 1)
            trade, = measured["isolated_trades"]
            self.assertEqual(trade["absolute_error"], 1)
            self.assertFalse(trade["under_one_cent"])

    def test_preserve_v3_exits_without_pooling_capital(self):
        with journal.journal(self.home) as db:
            with patch("iterloop.journal.RISK", RISK_V3):
                run = journal.start(db, self.shared, risk_trial=True)["run"]
            step = journal.advise(db, LATE["before"])
            self.assertEqual(step["suggested_choice"], "best_two")
            journal.attempt(db, step["pending"], LATE["intent"])
            with self.assertRaises(ValueError):
                journal.confirm(db, step["pending"], LATE["result"])
            journal.confirm(db, step["pending"], {k: v for k, v in LATE["result"].items()
                                                  if k != "isolated_worth"})
            journal.finish(db, self.shared, run, LEDGER)
            self.assertEqual(len(study.evaluate(db, RISK_V3)["exits"]["runs"]), 1)
            self.assertEqual(study.evaluate(db)["capital"], [])
            self.assertEqual(study.evaluate(db)["exits"]["runs"], [])

    def test_study_separates_pinned_versions(self):
        with journal.journal(self.home) as db:
            with patch("iterloop.journal.RISK", RISK_V1), patch("iterloop.journal.secrets.choice", return_value=BASE):
                old = journal.start(db, self.shared, risk_trial=True)
            self.assertEqual(journal.status(db)["risk_trial"], RISK_V1)
            self.direct(db)
            journal.finish(db, self.shared, old["run"], LEDGER)
            run = self.start(db, TRIAL)
            self.counter(db, "walked")
            journal.finish(db, self.shared, run, LEDGER)
            new = study.evaluate(db)
            self.assertEqual(new["trial"], RISK)
            self.assertEqual((new["arms"][BASE]["assigned"], new["arms"][TRIAL]["assigned"]), (0, 1))
        with patch.dict("os.environ", ITERLOOP_HOME=str(self.home)):
            previous = execute(parser().parse_args(["study", "--trial", RISK_V1]))
            self.assertEqual(previous["trial"], RISK_V1)
            self.assertEqual((previous["arms"][BASE]["assigned"], previous["arms"][TRIAL]["assigned"]), (1, 0))

    def test_study_only_reads_existing_local_journal(self):
        home = self.home / "local #1"
        remote = self.home / "unused"
        args = parser().parse_args(["study"])
        with patch.dict("os.environ", ITERLOOP_HOME=str(home), ITERLOOP_BOARD=str(remote)):
            with self.assertRaises(ValueError):
                execute(args)
            self.assertFalse(home.exists())
            home.mkdir()
            with journal.journal(home) as db:
                run = self.start(db, BASE)
                self.direct(db)
                journal.finish(db, self.shared, run, LEDGER)
            original = (home / "journal.sqlite").read_bytes()
            self.assertEqual(execute(args)["arms"][BASE]["scored"], 1)
            self.assertEqual((home / "journal.sqlite").read_bytes(), original)
            self.assertFalse(remote.exists())

    def test_recovered_unmarked_counter_cannot_link_or_block_next_offer(self):
        with journal.journal(self.home) as db:
            run = self.start(db, TRIAL)
            token = journal.advise(db, COUNTER["before"])["pending"]
            self.assertNotIn("counter_token", journal.confirm(db, token, COUNTER["result"]))
            self.assertIsNone(journal.status(db)["awaiting_counter"])
            with self.assertRaises(ValueError):
                journal.advise(db, dict(COUNTER["follow"], counter_token=token))
            follow = dict(COUNTER["follow"])
            del follow["counter_token"]
            self.act(db, follow, COUNTER["follow_intent"], COUNTER["settlement"])
            journal.finish(db, self.shared, run, LEDGER)
            result = study.evaluate(db)
            self.assertEqual(result["arms"][TRIAL]["unscored"], 1)
            self.assertEqual(result["observed"]["buy"]["unknown"]["haggle"]["scored"], 0)

    def test_legacy_counter_does_not_offer_unusable_token(self):
        with journal.journal(self.home) as db:
            run = journal.start(db, self.shared)
            snap = dict(run["board"], schema=board.V3)
            db.execute("UPDATE runs SET snapshot=? WHERE id=?", (board.encode(snap), run["run"]))
            self.assertNotIn("counter_token", self.counter(db))
            self.assertIsNone(journal.status(db)["awaiting_counter"])
            self.direct(db)

    def test_conflicting_category_and_unmarked_settlement(self):
        with journal.journal(self.home) as db:
            run = self.start(db, TRIAL)
            offer = dict(COUNTER["before"], customer_type="dealer")
            token = self.act(db, offer, COUNTER["intent"], COUNTER["result"])["counter_token"]
            follow = dict(COUNTER["follow"], counter_token=token)
            with self.assertRaises(ValueError):
                journal.advise(db, dict(follow, customer_type="student"))
            step = journal.advise(db, follow)
            journal.confirm(db, step["pending"], COUNTER["settlement"])
            journal.finish(db, self.shared, run, LEDGER)
            result = study.evaluate(db)
            self.assertEqual(result["status"], "incomplete")
            self.assertEqual(result["observed"]["buy"]["dealer"]["haggle"]["scored"], 0)

    def test_unchecked_outlay_does_not_generate_authenticity_evidence(self):
        with journal.journal(self.home) as db:
            run = self.start(db, BASE)
            intent = dict(action="review", choice="buy_unchecked")
            effect = self.act(db, EXAMPLES["authentication"], intent,
                              dict(intent, outcome="verified", cash=74000, stock=6, profit=230))
            self.assertEqual(effect, dict(delta_cash=-6000, delta_profit=0, followed=True))
            journal.finish(db, self.shared, run, LEDGER)
            self.assertEqual(study.evaluate(db)["observed"], {"buy": {}, "sell": {}})

    def test_counter_survives_restart_and_only_linked_settlement_scores(self):
        with journal.journal(self.home) as db:
            run = self.start(db, TRIAL)
            with self.assertRaises(ValueError):
                study.evaluate(db)
            token = self.counter(db)["counter_token"]
        with journal.journal(self.home) as db:
            self.assertEqual(journal.status(db)["awaiting_counter"], token)
            follow = dict(COUNTER["follow"], counter_token=token)
            for bad in (dict(counter_token="stale"), dict(quote=4600), dict(reference=5100),
                        dict(day=26), dict(actions=["accept", "pass", "haggle"]), dict(cash=40100),
                        dict(stock=2), dict(kind="sell"), dict(profit=91)):
                with self.assertRaises(ValueError):
                    journal.advise(db, {**follow, **bad})
            with self.assertRaises(ValueError):
                journal.advise(db, COUNTER["before"])
            step = journal.advise(db, follow)
            self.assertNotEqual(step["pending"], token)
            journal.attempt(db, step["pending"], COUNTER["follow_intent"])
            for bad in (dict(cash=35400), dict(stock=3)):
                with self.assertRaises(ValueError):
                    journal.confirm(db, step["pending"], {**COUNTER["settlement"], **bad})
            journal.confirm(db, step["pending"], COUNTER["settlement"])
            with self.assertRaises(ValueError):
                journal.advise(db, follow)
            self.counter(db, "walked")
            journal.finish(db, self.shared, run, LEDGER)
            result = study.evaluate(db)
            self.assertEqual(result["status"], "collect")
            stats = result["arms"][TRIAL]
            self.assertEqual(stats["scored"], 1)
            for name, expected in COUNTER["expect_one_execution"].items():
                self.assertEqual(stats[name], expected)
            self.assertEqual(result["observed"]["buy"]["unknown"]["haggle"]["scored"], 2)
            self.assertNotIn(token, board.encode(result))
            self.assertNotIn(token, board.encode(board.read_board(self.shared)))

    def test_retained_followed_by_pass_has_no_execution_gain(self):
        with journal.journal(self.home) as db:
            run = self.start(db, TRIAL)
            token = self.counter(db, "retained")["counter_token"]
            follow = dict(COUNTER["follow"], counter_token=token)
            with self.assertRaises(ValueError):
                journal.advise(db, follow)
            self.act(db, dict(follow, quote=4600), {"action": "pass"},
                     dict(COUNTER["result"], action="pass", outcome="passed"))
            journal.finish(db, self.shared, run, LEDGER)
            arm = study.evaluate(db)["arms"][TRIAL]
            self.assertEqual((arm["passes_after_counter"], arm["price_gain"], arm["walks"]), (1, 0, 0))

    def test_complete_pilot_cannot_become_policy_evidence(self):
        with journal.journal(self.home) as db:
            run = self.start(db, TRIAL)
            opening = dict(kind="opening", day=1, cash=40000, stock=3, profit=0)
            self.act(db, opening, dict(action="review", choice="start"),
                     dict(action="review", choice="start", outcome="verified", cash=40000, stock=3, profit=0))
            self.counter(db, "walked")
            self.act(db, dict(EXAMPLES["premium_sale"], day=700), dict(action="accept"),
                     dict(action="accept", outcome="settled", cash=30400, stock=2, profit=450))
            closed = journal.finish(db, self.shared, run, LEDGER, all_decisions=True)
            self.assertEqual(closed["evidence"], "partial")
            self.assertTrue(all(closed["coverage"][k] for k in ("opening", "early_trades", "late_trades")))
            result = study.evaluate(db)
            self.assertEqual(result["observed"]["sell"]["collector"]["accept"]["execution_edge"], 400)
            arm = result["arms"][TRIAL]
            self.assertEqual((arm["walks"], arm["walked_edge"], arm["execution_edge"]), (1, 400, 0))
        snap = board.aggregate(board.read_board(self.shared))
        self.assertEqual(snap["arms"], board.aggregate([])["arms"])
        self.assertEqual(snap["candidates"], [])
        self.assertEqual(snap["experiment_runs"], 0)

    def test_unsettled_or_excluded_cannot_be_replaced(self):
        with journal.journal(self.home) as db, patch("iterloop.study.SAMPLE", 1):
            run = self.start(db, TRIAL)
            self.counter(db)
            journal.finish(db, self.shared, run, LEDGER)
            journal.exclude(db, self.start(db, BASE))
            run = self.start(db, TRIAL)
            self.counter(db, "walked")
            journal.finish(db, self.shared, run, LEDGER)
            result = study.evaluate(db)
            self.assertEqual(result["status"], "incomplete")
            self.assertEqual(result["arms"][TRIAL]["unscored"], 1)
            self.assertEqual(result["arms"][TRIAL]["outside_sample"], 1)
            self.assertEqual(result["arms"][BASE]["excluded"], 1)
            self.assertIsNone(result["haggle_minus_accept_mean_edge_cents"])

    def test_fixed_sample_first_offer_only_with_gap(self):
        with journal.journal(self.home) as db:
            for _ in range(study.SAMPLE):
                run = self.start(db, BASE)
                self.direct(db)
                self.direct(db)
                journal.finish(db, self.shared, run, LEDGER)
                run = self.start(db, TRIAL)
                event = dict(kind="staff", day=18, cash=40000, stock=3, profit=90)
                token = journal.advise(db, event)["pending"]
                journal.attempt(db, token, dict(action="review", choice="decline"))
                step = journal.advance(db, token, dict(new_event=True, no_cost=True, delivered=0,
                                                       next=COUNTER["before"]))
                journal.attempt(db, step["pending"], COUNTER["intent"])
                journal.confirm(db, step["pending"], dict(COUNTER["result"], outcome="walked"))
                journal.finish(db, self.shared, run, LEDGER)
            result = study.evaluate(db)
            self.assertEqual(result["status"], "descriptive_only")
            self.assertEqual(result["haggle_minus_accept_mean_edge_cents"], -400)
            self.assertFalse(result["policy_credit"])
            self.assertEqual(result["arms"][BASE]["scored"], study.SAMPLE)
            self.assertEqual(result["observed"]["buy"]["unknown"]["accept"]["scored"], 2 * study.SAMPLE)
