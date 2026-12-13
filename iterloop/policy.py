"""A small, versioned shop experiment. All money is integer cents."""

BASE = "direct-v1"
TRIAL = "counter-v1"
POLICIES = (BASE, TRIAL)
TARGET = 1_000_000
LIMIT = 1_000_000_000
KINDS = ("buy", "sell", "lot", "group")
ACTIONS = ("accept", "haggle", "pass")
REVIEW = {
    "opening": "Compare starting cash, inventory and demand. Keep opening choices consistent.",
    "delivery": "Compare net cost with added stock, turnover and remaining days.",
    "auction": "Compare proceeds after fees with reference, lock time and direct offers.",
    "tip": "Price both success and failure, including time to exit. No guaranteed resale.",
    "investor": "Compare added deliveries with dilution on the entire run.",
    "staff": "Estimate incremental margin needed to recover the fee, not visitor count.",
    "booth": "Eligible sales must exceed fee / bonus rate. Check days remaining.",
    "loan": "Compare expected repayment with principal and cash locked until maturity.",
    "authentication": "Budget the fee even on failure, plus purchase cost on success.",
    "other": "Pause and verify the rule, costs and enabled options before proceeding.",
}
OPTIONS = tuple(f"option_{i}" for i in range(1, 9))
CHOICES = {
    "opening": ("start",) + OPTIONS,
    "delivery": ("accept", "decline"),
    "auction": ("auction", "hold"),
    "tip": ("buy", "pass"),
    "investor": ("small", "big", "decline"),
    "staff": ("buyers", "sellers", "decline"),
    "booth": ("large", "small", "decline"),
    "loan": ("lend", "decline"),
    "authentication": ("verify", "buy_unchecked", "pass"),
    "other": OPTIONS,
}
EVENT_RULES = {k: v for k, v in CHOICES.items() if k not in ("opening", "other")}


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


def observe(state):
    require(type(state) is dict, "expected an observation")
    keys = ("day", "cash", "stock", "profit", "kind")
    manual = state.get("kind") in tuple(REVIEW)
    if manual and "feasible" in state:
        codes = EVENT_RULES.get(state["kind"], ())
        feasible = state["feasible"]
        require(type(feasible) is list and feasible and all(c in codes for c in feasible)
                and len(feasible) == len(set(feasible)), "list unique feasible event codes")
        keys += ("feasible",)
    fields(state, keys if manual else keys + ("quote", "reference", "actions"))
    integer(state["day"], 0, 1260)
    integer(state["cash"])
    integer(state["stock"])
    integer(state["profit"], -LIMIT)
    if manual:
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


def recommend(state, policy, snapshot):
    observe(state)
    require(policy in POLICIES, "unknown policy")
    trial = snapshot.get("assignment")
    change = None
    if trial and trial["arm"] == "candidate" and trial["rule"]["kind"] == state["kind"]:
        change = trial["rule"]["choice"]
    if state["kind"] in REVIEW:
        advice = {"action": "review", "reason": REVIEW[state["kind"]], "trigger": False,
                  "policy": policy, "context": snapshot["by_kind"][state["kind"]],
                  "choice_codes": CHOICES[state["kind"]]}
        if change and event_exposed(state, change):
            advice["suggested_choice"] = change
        return advice
    kind, price, mark = state["kind"], state["quote"], state["reference"]
    buying = kind in ("buy", "lot")
    edge = mark - price if buying else price - mark
    affordable = not buying or state["cash"] >= price
    enabled = state["actions"]
    if not affordable:
        action, reason = "pass", "insufficient cash"
    elif "accept" not in enabled:
        action, reason = "pass", "direct trade unavailable"
    elif edge <= 0:
        action, reason = "pass", "no positive edge against current reference"
    else:
        action, reason = "accept", "positive edge at the visible quote"

    # The two arms differ only on thin, already-favorable single-card quotes.
    trigger = action == "accept" and "haggle" in enabled and edge * 100 <= mark * 8
    other = action
    if trigger:
        if (change or ("haggle" if policy == TRIAL else "accept")) == "haggle":
            action, reason = "haggle", "test a counter on a thin edge; visitor may walk"
        else:
            other = "haggle"

    return {
        "policy": policy, "action": action, "reason": reason,
        "shadow": other, "trigger": trigger, "edge_cents": edge,
        "context": snapshot["by_kind"][kind],
    }


def verify(state, decision, result):
    keys = ("action", "outcome", "cash", "stock", "profit")
    manual = state["kind"] in REVIEW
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
    if action == "pass" or outcome == "walked":
        require((result["cash"], result["stock"]) == (state["cash"], state["stock"]),
                "unexpected movement without a trade; reconcile or stop")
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
