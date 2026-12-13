"""A small, versioned shop experiment. All money is integer cents."""

BASE = "direct-v1"
TRIAL = "counter-v1"
RISK_V1 = "reserve-v1"
RISK_V2 = "reserve-v2"
RISK_V3 = "reserve-v3"
RISK = "reserve-v4"
BUYERS_V1 = "buyers-v1"
BUYERS = "buyers-v2"
BUYER_TRIALS = (BUYERS_V1, BUYERS)
BUYER_ARMS = ("hire", "no_hire")
BUYER_FEE = 9000
BUYER_WINDOW = 105
ENTRY = "entry-v1"
ENTRY_ARMS = ("counter", "pass")
CAPITAL_TRIALS = (RISK, *BUYER_TRIALS, ENTRY)
EXIT_TRIALS = (RISK_V3, *CAPITAL_TRIALS)
RISK_TRIALS = (RISK_V1, RISK_V2, *EXIT_TRIALS)
LATE_START = 841
POLICIES = (BASE, TRIAL)
TARGET = 1_000_000
LIMIT = 1_000_000_000
KINDS = ("buy", "sell", "lot", "group")
ACTIONS = ("accept", "haggle", "pass")
CUSTOMERS = ("student", "collector", "old_collector", "dealer", "unknown")
BUNDLES = ("wholesale", "full_set")
REVIEW = {
    "opening": "Compare starting cash, inventory and demand. Keep opening choices consistent.",
    "delivery": "Compare net cost with added stock, turnover and remaining days.",
    "wholesale": "Compare total discounts, remaining cash and time to sell each bundle.",
    "full_set": "Compare total net premiums for all cards and the exact subset offered.",
    "auction": "Compare proceeds after fees with reference, lock time and direct offers.",
    "tip": "Price both success and failure, including time to exit. No guaranteed resale.",
    "investor": "Compare added deliveries with dilution on the entire run.",
    "staff": "Estimate incremental margin needed to recover the fee, not visitor count.",
    "booth": "Eligible sales must exceed fee / bonus rate. Check days remaining.",
    "loan": "Compare expected repayment with principal and cash locked until maturity.",
    "authentication": "Review explicit costs, losses and purchase commitment. Never infer them from the fee.",
    "other": "Pause and verify the rule, costs and enabled options before proceeding.",
}
OPTIONS = tuple(f"option_{i}" for i in range(1, 9))
CHOICES = {
    "opening": ("start",) + OPTIONS,
    "delivery": ("accept", "decline"),
    "wholesale": ("lot", "best_two", "decline"),
    "full_set": ("all", "half", "keep"),
    "auction": ("auction", "hold"),
    "tip": ("buy", "pass"),
    "investor": ("small", "big", "decline"),
    "staff": ("buyers", "sellers", "decline"),
    "booth": ("large", "small", "decline"),
    "loan": ("lend", "decline"),
    "authentication": ("verify", "buy_unchecked", "pass"),
    "other": OPTIONS,
}
EVENT_RULES = {k: v for k, v in CHOICES.items() if k not in ("opening", "other", *BUNDLES)}
FREE_REFUSALS = {
    "wholesale": "decline", "full_set": "keep", "auction": "hold",
    "tip": "pass", "investor": "decline", "staff": "decline",
    "booth": "decline", "loan": "decline", "authentication": "pass",
}


def rule(policy, kind, choice):
    if kind in ("buy", "sell"):
        require(choice == ("haggle" if policy == BASE else "accept"), "invalid trade change")
    else:
        require(type(kind) is str and choice in EVENT_RULES.get(kind, ()), "invalid event rule")
    require(policy in POLICIES, "invalid parent policy")
    return {"policy": policy, "kind": kind, "choice": choice}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def integer(value, low=0, high=LIMIT):
    require(type(value) is int and low <= value <= high,
            f"expected integer in [{low}, {high}]")


def fields(data, names):
    require(type(data) is dict and data.keys() == set(names),
            "expected exactly: " + ", ".join(names))


def event_exposed(state, choice):
    feasible = state.get("feasible", [])
    return len(feasible) >= 2 and choice in feasible


def reserve(cash):
    return (cash + 3) // 4


def authentication(state):
    terms = state["auth"]
    required = ("quote", "reference", "genuine_bps", "fee", "real_price")
    optional = ("fake_loss", "failure_cost", "success_cost", "commits")
    require(type(terms) is dict, "expected authentication terms")
    fields(terms, required + tuple(k for k in optional if k in terms))
    for k in ("quote", "reference", "real_price"):
        integer(terms[k], 1)
    integer(terms["fee"])
    for k in ("fake_loss", "failure_cost", "success_cost"):
        if k in terms:
            integer(terms[k])
    if "commits" in terms:
        require(type(terms["commits"]) is bool, "expected explicit purchase commitment")
    if "success_cost" in terms:
        require(terms["success_cost"] >= max(terms["fee"], terms["real_price"]),
                "successful purchase total below displayed costs")
    p = terms["genuine_bps"]
    integer(p, 0, 10000)
    budget = state["cash"] - reserve(state["cash"])
    genuine_edge = terms["reference"] - terms["quote"]
    analysis = {
        "spend_limit": budget,
        "unchecked_genuine_edge": genuine_edge,
        "unchecked_cash_left": state["cash"] - terms["quote"],
        "check_fee_cash_left": state["cash"] - terms["fee"],
        "reference_minus_real_price": terms["reference"] - terms["real_price"],
        "unchecked_positive_if": {"loss_multiplier": 10000 - p, "strictly_below": p * genuine_edge},
    }
    if p < 10000 and p * genuine_edge > 0:
        analysis["max_fake_loss_for_positive_edge"] = (p * genuine_edge - 1) // (10000 - p)
    feasible = state.get("feasible", [])
    if "pass" not in feasible:
        return analysis, None
    scores = {"pass": 0}
    if "buy_unchecked" in feasible and terms["quote"] <= budget:
        if "fake_loss" not in terms:
            return analysis, None
        loss = terms["fake_loss"]
        if loss <= budget:
            scores["buy_unchecked"] = p * genuine_edge - (10000 - p) * loss
    check_costs = ("fee", "failure_cost")
    if terms.get("commits") is True:
        check_costs += ("real_price", "success_cost")
    if "verify" in feasible and all(terms[k] <= budget for k in check_costs if k in terms):
        if (terms.get("commits") is not True or "success_cost" not in terms
                or "failure_cost" not in terms):
            return analysis, None
        cost, loss = terms["success_cost"], terms["failure_cost"]
        scores["verify"] = p * (terms["reference"] - cost) - (10000 - p) * loss
    analysis["edge_x10000"] = scores
    best = max(scores.values())
    winners = [k for k, score in scores.items() if score == best]
    if best == 0:
        return analysis, "pass"
    return analysis, winners[0] if len(winners) == 1 else None


def set_offers(state):
    """Translate visible set terms to ordinary offers, without repricing either button."""
    menu = state["set_menu"]
    enabled = state.get("feasible", [])
    keys = ["references"]
    if "all" in enabled:
        keys.append("all_quote")
    if "half" in enabled:
        keys.extend(("half_quote", "dearest"))
    require(len(keys) > 1 and "keep" in enabled, "include enabled set sales and Keep them")
    fields(menu, keys)
    refs = menu["references"]
    require(type(refs) is list and 0 < len(refs) <= state["stock"],
            "list every card in the offered set, not the entire inventory")
    for value in refs:
        integer(value, 1)
    total = sum(refs)
    integer(total, 1)
    offers = {}
    if "all" in enabled:
        offers["all"] = dict(quote=menu["all_quote"], reference=total, quantity=len(refs))
    if "half" in enabled:
        count = menu["dearest"]
        integer(count, 1, len(refs))
        offers["half"] = dict(quote=menu["half_quote"], reference=sum(sorted(refs)[-count:]),
                              quantity=count)
    return offers


def bundle_choice(state, floor=0):
    kind, offers = state["kind"], state["offers"]
    fallback = CHOICES[kind][-1]
    feasible = state.get("feasible", [])
    require(fallback in feasible, "include the enabled no-trade choice")
    fields(offers, [code for code in feasible if code != fallback])
    edges = {fallback: 0}
    for code, offer in offers.items():
        fields(offer, ("quote", "reference", "quantity"))
        for value in offer.values():
            integer(value, 1)
        price, mark, quantity = offer["quote"], offer["reference"], offer["quantity"]
        require(mark >= quantity, "expected at least one cent of reference per card")
        if kind == "wholesale":
            require(code != "best_two" or quantity == 2, "expected exactly two cards")
            if price <= state["cash"] - floor:
                edges[code] = mark - price
        else:
            require(quantity <= state["stock"], "not enough stock for set")
            edges[code] = price - mark
    whole, subset, _ = CHOICES[kind]
    if whole in offers and subset in offers:
        extra = offers[whole]["quantity"] - offers[subset]["quantity"]
        difference = offers[whole]["reference"] - offers[subset]["reference"]
        require(extra >= 0 and (difference >= extra if extra else difference == 0),
                "subset quantity or reference conflicts with the complete bundle")
    # Never break a positive tie by JSON key order.
    best = max(edges.values())
    winners = [code for code, edge in edges.items() if edge == best]
    if best == 0:
        return fallback
    return winners[0] if len(winners) == 1 else None


def wholesale_bounds(state):
    """Compare quoted spreads without guessing which two cards are offered."""
    refs = state["pool_references"]
    require(type(refs) is list and len(refs) >= 2, "list every card in the visible pool")
    for value in refs:
        integer(value, 1)
    total = sum(refs)
    integer(total, 1)
    ordered = sorted(refs)
    marks = {"lot": (total, total), "best_two": (sum(ordered[:2]), sum(ordered[-2:]))}
    feasible = state.get("feasible", [])
    require("decline" in feasible and len(feasible) > 1, "include purchases and the enabled refusal")
    offers = state["offers"]
    fields(offers, [code for code in feasible if code != "decline"])
    analysis = {}
    for code, offer in offers.items():
        fields(offer, ("quote", "quantity"))
        integer(offer["quote"], 1)
        integer(offer["quantity"], 1)
        require(offer["quantity"] == (len(refs) if code == "lot" else 2),
                "quantity does not match the pool or pair")
        low, high = marks[code]
        remaining = state["cash"] - offer["quote"]
        analysis[code] = dict(min_spread=low - offer["quote"], max_spread=high - offer["quote"],
                              quoted_cash_left=remaining, within_reserve=remaining >= reserve(state["cash"]))
    allowed = {code: item for code, item in analysis.items() if item["within_reserve"]}
    if all(item["max_spread"] <= 0 for item in allowed.values()):
        return analysis, "decline"
    for code, item in allowed.items():
        if item["min_spread"] > 0 and all(item["min_spread"] > other["max_spread"]
                                         for key, other in allowed.items() if key != code):
            return analysis, code
    return analysis, None


def observe(state, *, version=None):
    """Validate one observation and return any unambiguous bundle choice."""
    require(type(state) is dict, "expected an observation")
    keys = ("day", "cash", "stock", "profit", "kind")
    manual = state.get("kind") in tuple(REVIEW)
    if manual and "feasible" in state:
        codes = CHOICES[state["kind"]] if state["kind"] not in ("opening", "other") else ()
        feasible = state["feasible"]
        require(type(feasible) is list and feasible and all(c in codes for c in feasible)
                and len(feasible) == len(set(feasible)), "list unique feasible event codes")
        keys += ("feasible",)
    if state.get("kind") in BUNDLES and "offers" in state:
        keys += ("offers",)
        if version in (RISK_V2, *EXIT_TRIALS) and state["kind"] == "wholesale" and "pool_references" in state:
            keys += ("pool_references",)
    elif state.get("kind") == "full_set" and "set_menu" in state:
        keys += ("set_menu",)
    risk = version in RISK_TRIALS
    if version in (*BUYER_TRIALS, ENTRY) and state.get("kind") == "staff":
        require("decline" in state.get("feasible", []), "verify and include the free no-hire option")
        if version in BUYER_TRIALS and "traffic" in state:
            keys += ("traffic",)
            terms = state["traffic"]
            fields(terms, ("fee", "from_pct", "to_pct", "safe_game_fee"))
            integer(terms["fee"], 1)
            integer(terms["from_pct"], 0, 100)
            integer(terms["to_pct"], 0, 100)
            require(type(terms["safe_game_fee"]) is bool, "expected explicit in-game fee check")
    if version in EXIT_TRIALS and state.get("kind") == "sell" and "exit" in state:
        keys += ("exit",)
        terms = state["exit"]
        require(type(terms) is dict and terms.keys() <= {"hold_value", "free_counter", "lot_card"},
                "use only directly evidenced exit terms")
        if "hold_value" in terms:
            integer(terms["hold_value"])
        if "lot_card" in terms:
            lot_key(terms["lot_card"])
        if "free_counter" in terms:
            require(type(terms["free_counter"]) is bool, "expected explicit counter terms")
    if risk and state.get("kind") == "authentication" and "auth" in state:
        keys += ("auth",)
    if version == ENTRY and state.get("kind") == "buy" and "free_counter" in state:
        require(type(state["free_counter"]) is bool, "expected explicit buy counter terms")
        keys += ("free_counter",)
    if state.get("kind") in ("buy", "sell") and "customer_type" in state:
        require(state["customer_type"] in CUSTOMERS, "unknown customer category")
        keys += ("customer_type",)
    fields(state, keys if manual else keys + ("quote", "reference", "actions"))
    integer(state["day"], 0, 1260)
    integer(state["cash"])
    integer(state["stock"])
    integer(state["profit"], -LIMIT)
    if manual:
        if "offers" in state and "pool_references" not in state:
            return bundle_choice(state, reserve(state["cash"]) if risk else 0)
        return
    integer(state["quote"], 1)
    integer(state["reference"], 1)
    require(state["kind"] in KINDS, "unsupported offer; review manually")
    if state["kind"] in ("sell", "group"):
        require(state["stock"] > 0, "no inventory to sell")
    actions = state["actions"]
    require(type(actions) is list and all(a in ACTIONS for a in actions)
            and len(actions) == len(set(actions)) and "pass" in actions,
            "list only unique, enabled actions including pass")
    if state["kind"] in ("lot", "group"):
        require("haggle" not in actions, "unsupported bundle negotiation")


def lot_key(card):
    require(type(card) is list and len(card) == 2, "expected [purchase step, position]")
    for number in card:
        integer(number, 1)
    return tuple(card)


def exit_choice(state):
    terms = state.get("exit", {})
    price = state["quote"]
    hold = terms.get("hold_value")
    hurdle = state["reference"] if hold is None else hold
    analysis = dict(hurdle=hurdle, hurdle_source="reference" if hold is None else "hold_value",
                    bid_minus_hold=None if hold is None else price - hold)
    if "accept" not in state["actions"]:
        return "pass", "direct trade unavailable", analysis
    if price > hurdle:
        return "accept", "net bid beats the exit hurdle; protect the bid", analysis
    if (terms.get("free_counter") and "haggle" in state["actions"]
            and (hurdle - price) * 100 <= hurdle * 8):
        return "haggle", "try one free nonbinding counter instead of passing", analysis
    if hold is None:
        analysis["review_required"] = True
        return "pass", "review before passing; no supported hold value or qualifying counter", analysis
    return "pass", "bid does not beat the supported hold value", analysis


def late_allocation(state, bounds, used):
    """Release at most half the ordinary reserve for a clearly stronger full lot."""
    cash = state["cash"]
    menu = state["kind"] == "wholesale"
    if menu:
        lot = state.get("offers", {}).get("lot")
        enabled = "lot" in state["feasible"] if "feasible" in state else None
    else:
        lot = state
        enabled = "accept" in state["actions"]
    floor = (cash + 7) // 8
    allocation = dict(standard_reserve=reserve(cash), minimum_cash=floor, lot_enabled=enabled,
                      already_used=used, exception=False)
    if lot is None:
        return dict(allocation, quoted_cash_left=None, lot_spread=None, rival_ceiling=None, needed_release=None)
    if bounds:
        spread = bounds["lot"]["min_spread"]
        rival = bounds.get("best_two", {}).get("max_spread", 0)
    else:
        spread = lot["reference"] - lot["quote"]
        pair = state.get("offers", {}).get("best_two")
        rival = pair["reference"] - pair["quote"] if pair else 0
    remaining = cash - lot["quote"]
    release = max(0, reserve(cash) - remaining)
    advantage = spread - max(0, rival)
    eligible = (not used and enabled
                and release > 0 and remaining >= floor
                and spread * 5 >= lot["quote"] and advantage > release)
    return dict(allocation, quoted_cash_left=remaining,
                lot_spread=spread, rival_ceiling=max(0, rival), needed_release=release,
                exception=eligible)


def buyer_opportunity(state, arm, used):
    terms = state.get("traffic", {})
    checks = dict(first=not used, enabled="buyers" in state["feasible"],
                  terms=terms == dict(fee=BUYER_FEE, from_pct=55, to_pct=75, safe_game_fee=True),
                  inventory=state["stock"] >= 6, liquidity=state["cash"] >= 10 * BUYER_FEE,
                  runway=state["day"] + BUYER_WINDOW <= 1260)
    return dict(arm=arm, eligible=all(checks.values()), checks=checks)


def recommend(state, policy, snapshot, *, release_used=False, buyer_used=False, linked_buy=False):
    risk = snapshot.get("risk_trial") in RISK_TRIALS
    bundle = observe(state, version=snapshot.get("risk_trial"))
    require(policy in POLICIES, "unknown policy")
    trial = snapshot.get("assignment")
    require(not (risk and trial), "cannot mix risk and discovery trials")
    late = snapshot.get("risk_trial") in CAPITAL_TRIALS and state["day"] >= LATE_START
    buyers = snapshot.get("risk_trial") in BUYER_TRIALS
    entry = snapshot.get("risk_trial") == ENTRY
    if entry:
        require(policy == BASE and snapshot.get("entry_arm") in ENTRY_ARMS, "invalid entry trial assignment")
    if buyers:
        require(policy == BASE and snapshot.get("buyer_arm") in BUYER_ARMS, "invalid buyer trial assignment")
    change = None
    if trial and trial["arm"] == "candidate" and trial["rule"]["kind"] == state["kind"]:
        change = trial["rule"]["choice"]
    if state["kind"] in REVIEW:
        advice = {"action": "review", "reason": REVIEW[state["kind"]], "trigger": False,
                  "policy": policy, "context": snapshot["by_kind"][state["kind"]],
                  "choice_codes": CHOICES[state["kind"]]}
        if change and event_exposed(state, change):
            advice["suggested_choice"] = change
        if entry and state["kind"] == "staff":
            advice.update(no_hire=True, suggested_choice="decline", reason="No hires in either entry arm.")
        if buyers and state["kind"] == "staff":
            traffic = buyer_opportunity(state, snapshot["buyer_arm"], buyer_used)
            hire = traffic["eligible"] and traffic["arm"] == "hire"
            advice.update(traffic=traffic, suggested_choice="buyers" if hire else "decline",
                          reason="One in-game buyer hire; duration and efficacy unknown." if hire
                          else "No hire: control arm or failed eligibility check.")
        if "set_menu" in state:
            advice["set_offers"] = set_offers(state)
            bundle = bundle_choice(dict(state, offers=advice["set_offers"]))
        if bundle:
            advice["suggested_choice"] = bundle
            advice["reason"] = "Largest positive executable net edge, or no trade if none."
        if risk and state["kind"] == "wholesale":
            advice["reserve"] = reserve(state["cash"])
            advice["reason"] = "Keep the cash reserve. Compare only known total edges above zero."
            if "pool_references" in state:
                advice["quoted_spreads"], choice = wholesale_bounds(state)
                if choice:
                    advice["suggested_choice"] = choice
                    advice["reason"] = ("No reserve-safe positive quoted spread is possible."
                                        if choice == "decline" else
                                        "Strictly highest positive quoted spread within reserve for every pair; not profit.")
                else:
                    advice["reason"] = "Review: no strict positive spread winner across all possible pairs."
            if late:
                capital = late_allocation(state, advice.get("quoted_spreads"), release_used)
                capital["standard_choice"] = advice.get("suggested_choice")
                advice["capital"] = capital
                if capital["exception"]:
                    advice["suggested_choice"] = "lot"
                    advice["reason"] = "One late reserve exception: extra quoted spread exceeds cash released."
                    advice["reserve"] = capital["minimum_cash"]
                    if "quoted_spreads" in advice:
                        advice["quoted_spreads"]["lot"]["within_reserve"] = True
        if "auth" in state:
            advice["analysis"], choice = authentication(state)
            if choice:
                advice["suggested_choice"] = choice
                advice["reason"] = "Best positive expected reference edge within reserve, else pass."
            else:
                advice["reason"] = "Review uncertain terms or tied alternatives; never infer authenticity."
        return advice
    kind, price, mark = state["kind"], state["quote"], state["reference"]
    buying = kind in ("buy", "lot")
    edge = mark - price if buying else price - mark
    affordable = not buying or state["cash"] >= price
    enabled = state["actions"]
    capital = late_allocation(state, None, release_used) if late and kind == "lot" else None
    exit_analysis = None
    if snapshot.get("risk_trial") in EXIT_TRIALS and kind == "sell":
        action, reason, exit_analysis = exit_choice(state)
    elif not affordable:
        action, reason = "pass", "insufficient cash"
    elif capital and capital["exception"]:
        action, reason = "accept", "one late reserve exception for a large quoted spread"
    elif risk and kind == "lot" and state["cash"] - price < reserve(state["cash"]):
        action, reason = "pass", "lot breaks the cash reserve"
    elif "accept" not in enabled:
        action, reason = "pass", "direct trade unavailable"
    elif edge <= 0:
        action, reason = "pass", "no positive edge against current reference"
    else:
        action, reason = "accept", "positive edge at the visible quote"

    # Keep thin-edge exposures separate from counters on otherwise rejected asks.
    trigger = action == "accept" and "haggle" in enabled and edge * 100 <= mark * 8
    if risk and kind == "sell":
        trigger = False
    other = action
    if trigger:
        if (change or ("haggle" if policy == TRIAL else "accept")) == "haggle":
            action, reason = "haggle", "test a counter on a thin edge; visitor may walk"
        else:
            other = "haggle"

    advice = {
        "policy": policy, "action": action, "reason": reason,
        "shadow": other, "trigger": trigger, "edge_cents": edge,
        "context": snapshot["by_kind"][kind],
    }
    if entry and kind == "buy":
        if linked_buy:
            advice["reserve"] = reserve(state["cash"])
            if action == "accept" and state["cash"] - price < advice["reserve"]:
                advice.update(action="pass", shadow="pass", reason="counter price breaks the cash reserve")
        elif edge <= 0:
            eligible = affordable and "accept" in enabled and "haggle" in enabled and state.get("free_counter", False)
            advice["entry_eligible"] = eligible
            if eligible and snapshot["entry_arm"] == "counter":
                advice.update(action="haggle", reason="try one free nonbinding counter instead of passing")
            elif eligible:
                advice["shadow"] = "haggle"
    if exit_analysis is not None:
        advice["exit_analysis"] = exit_analysis
    if capital:
        capital["standard_choice"] = "pass" if capital["exception"] else action
        advice["capital"] = capital
    if kind in ("buy", "sell"):
        customer = state.get("customer_type", "unknown")
        advice["negotiations"] = {
            p: stats["customers"][customer] for p, stats in advice["context"].items()
            if customer in stats.get("customers", {})
        }
    return advice


def verify(state, decision, result):
    keys = ("action", "outcome", "cash", "stock", "profit")
    manual = state["kind"] in REVIEW
    if "traffic" in decision and type(result) is dict and result.get("choice") == "buyers":
        require(result.get("hire_evidence") in ("history", "feedback"),
                "require matching hire history or explicit feedback; cash alone is not evidence")
        keys += ("hire_evidence",)
    if state["kind"] == "auction" and type(result) is dict and "delayed" in result:
        require(result["delayed"] is True and result.get("choice") == "auction",
                "mark delayed only for a confirmed auction awaiting settlement")
        keys += ("delayed",)
    fields(result, keys + ("choice",) if manual else keys)
    followed = result["action"] == decision["action"]
    if manual:
        choice = result["choice"]
        require(choice in CHOICES[state["kind"]], "invalid choice for this event")
        if "feasible" in state and choice not in state["feasible"]:
            followed = False
        if "suggested_choice" in decision and choice != decision["suggested_choice"]:
            followed = False
    integer(result["cash"])
    integer(result["stock"])
    integer(result["profit"], -LIMIT)
    action, outcome = result["action"], result["outcome"]
    allowed = state.get("actions", ["review"])
    require(action in allowed, "action not offered")
    valid = {"accept": ("settled",), "pass": ("passed",),
             "haggle": ("improved", "retained", "walked"), "review": ("verified",)}
    require(outcome in valid[action], "action and outcome disagree")
    if decision.get("no_hire") and choice == "decline":
        require(result["stock"] == state["stock"] and result["cash"] == state["cash"],
                "unexpected movement on staff decline")
    if "traffic" in decision:
        require(choice == "decline" or choice == decision["suggested_choice"] == "buyers",
                "out-of-scope hire; stop and reconcile")
        fee = state["traffic"]["fee"] if choice == "buyers" else 0
        require(result["stock"] == state["stock"] and result["cash"] == state["cash"] - fee,
                "staff cash or stock mismatch; stop and reconcile")
    if action in ("pass", "haggle"):
        require((result["cash"], result["stock"]) == (state["cash"], state["stock"]),
                "unexpected movement without a trade; reconcile or stop")
    if state["kind"] in BUNDLES:
        direction = 1 if state["kind"] == "wholesale" else -1
        quantity = direction * (result["stock"] - state["stock"])
        price = direction * (state["cash"] - result["cash"])
        if choice == CHOICES[state["kind"]][-1]:
            require(quantity == price == 0, "unexpected movement without a bundle trade")
        else:
            require(quantity > 0 and price > 0, "bundle trade direction mismatch")
            require(choice != "best_two" or quantity == 2, "expected exactly two cards")
            offers = set_offers(state) if "set_menu" in state else state.get("offers", {})
            offer = offers.get(choice)
            if offer:
                require((quantity, price) == (offer["quantity"], offer["quote"]),
                        "bundle totals do not reconcile")
    if action == "accept":
        buying = state["kind"] in ("buy", "lot")
        delta = -state["quote"] if buying else state["quote"]
        require(result["cash"] == state["cash"] + delta,
                "cash does not reconcile; recheck net quote or stop")
        change = result["stock"] - state["stock"]
        require(change > 0 if buying else change < 0, "inventory direction mismatch")
        if state["kind"] in ("buy", "sell"):
            require(abs(change) == 1, "expected one card to change hands")
    return {
        "followed": followed,
        "delta_profit": result["profit"] - state["profit"],
        "delta_cash": result["cash"] - state["cash"],
    }
