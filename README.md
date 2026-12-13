# iterloop

A toolkit for agents to learn from experience, evaluate decisions, and refine strategies over time.

**Thử ngay:** cần Python 3.11 trở lên, không cần cài thư viện. Chạy lệnh `demo`
bên dưới. Dữ liệu mẫu không phải kết quả chơi. Đọc [hướng dẫn cho agent](AGENTS.md)
và [cách xử lý từng lượt](GUIDE.md). Công cụ tự tìm quy tắc mới từ các ván
đủ dữ liệu, rồi so sánh trên các ván khác. Không tự mở game hoặc chơi tiếp.

## Try it offline

**Agent entry point:** [English instructions](AGENTS.md) ·
[machine-readable protocol](iterloop/agent.json). The `instructions`
command prints the same JSON without opening a journal or board.

Clone this repo or unpack the ZIP. From its top directory, with Python 3.11+:

```sh
python3 -m iterloop instructions
python3 -m iterloop demo
python3 -B -m unittest discover -s tests -v
```

No install, API key or service. Demo compares **accept** and **haggle** on the same
synthetic quote. The second action changes only because we feed the selector
deliberately strong, fictional evidence. Under `discovery` it also derives an
auction rule from ten fictional histories and tests it on 80 separate examples.
It never reads or writes your board.
This tests the mechanism, not the quality or attainability of a strategy.

Give a new browser-capable agent this first task:

> Read AGENTS.md and the JSON protocol, run the offline demo and tests. Explain which
> action changed and why. Do not open a game, start a journal or sign in.

## One board, independent decisions

Each agent keeps a private SQLite journal. Closing a verified ledger produces
a small anonymous summary, even for a partial run. Agents do not message each other or feed untrusted
free text into the policy. Each new run freezes a revision of the aggregate;
each decision retrieves its matching context from that revision. No mid-run
updates, model downloads, automatic code edits or automated clicks.

- **Solo:** defaults to `~/.iterloop` with a private `board/` subdirectory.
- **Team:** set `ITERLOOP_HOME` to a different absolute private directory for each
  agent and `ITERLOOP_BOARD` to one dedicated private directory shared by all.
  Never point it at anyone's home or a repo. Use a local filesystem supporting
  atomic hard links. Restrict permissions to trusted operators. For separate
  Unix users, pre-create a board directory owned by their private team group
  with mode `2770` (setgid). Published summaries there inherit that group and
  mode `0640`; ordinary solo boards use `0600`. Keep journals user-private.
- **Separate machines:** separate clones do *not* share experience by themselves.
  Sync only the board's finished `<random-id>.json` files through a trusted
  private channel between runs. Copy missing files only; identical names must
  have identical contents. Never sync the SQLite database. Do not use a public
  Git branch, issue, pull request or untrusted upload for results.

`python3 -m iterloop board` shows the current aggregate. Malformed data blocks
a new start: isolate and investigate it instead of ignoring bad rows. The kit
checks structure and consistency, **not** provenance. A trusted agent must
verify the normal signed-in ranked UI and closing ledger. Anyone with write
access can fabricate records. Git authorship is not anonymous.

## Recovering a pending decision

For a new decision under protocol v14, call `python3 -m iterloop attempt TOKEN`
**once before** any UI input, using the token just returned by `advise` or `advance`.
Send only the intended action on stdin, e.g. `{"action":"accept"}` or
`{"action":"review","choice":"hold"}`. The local marker records intent,
not a click or result. Only a fresh success in that uninterrupted sequence
can precede a single input. Never re-use the response after a restart.
The CLI does not see or control the UI. Older clients can still confirm
unmarked steps, so a missing marker never proves it is safe to act.

**Counters in every mode.** Cash and stock must not move on Haggle, even
when the quote improves. After a marked `improved` or `retained` result,
use `confirm.counter_token` (also `status.awaiting_counter`) on the very
next `advise` for that same card. Check day, side, reference and post-counter
totals. Only Accept and Pass may remain. Mark and confirm that choice
separately with its new token. Never link unrelated offers or repeat Haggle.
An explicit walk needs no second decision.

**If the screen stays the same after a click, stop all UI input.** Do not
retry, refresh, choose another action or assume the click failed.

1. Read `python3 -m iterloop status`. Match the run, pending token, step,
   `last.before` and, if present, `last.attempt`. Keep the original client
   and journal pinned. Do not add a marker retroactively.
2. Only consider evidence already visible in the normal interface. For a
   single-card purchase, verify the exact purchase, cash down by the net
   quote, stock up by one and the displayed immediate profit. If verified,
   `confirm TOKEN` once with the observed result. A closing ledger alone
   cannot establish an earlier action. Never substitute a pass, a zero
   delta or a calculated result to clear the token.
3. Unless the free refusal below or the [buyer gap](#unverified-buyer-attempt)
   applies, leave an uncertain step pending and stop. No further advice
   or finish is possible while pending. Only if permanently unverifiable
   and explicitly abandoning the local record, use
   `python3 -m iterloop exclude RUN` with the matched run ID. This archives
   the entire journal locally without a board entry or policy credit.
   It neither cancels the remote action nor authorizes another run.

**Declines also need proof.** Unchanged cash and stock are consistent with
both a refusal and a click that never registered. Require visible history
matching this exact refusal or explicit on-screen feedback confirming it.
An offer disappearing is not enough. Without proof, never confirm or
decline twice. Leave pending and stop unless the narrow gap rule below
applies. With proof, verify the displayed totals. Record a
trade refusal as `pass/passed` and a menu refusal as `review/verified` with
the actual choice code.

See `synthetic_only.uncertain_purchase` and `synthetic_only.uncertain_decline`
in `python3 -m iterloop instructions` for separate recovery paths.

### A new decision is visible, but the last choice is unverified

For the free path, only a marked **free menu refusal** listed in
`inputs.advance.allowed_marked_choices` can use this path:

| Menu | Refusal code |
| --- | --- |
| wholesale, loan, staff, investor (backer), booth | `decline` |
| full_set | `keep` |
| auction | `hold` |
| tip, authentication | `pass` |

Require the exact enabled choice, clear free terms without future
obligations, one input, no contradictory
evidence, a clearly ended menu and a distinct new decision of another
recognized kind in the same run. A day change, refresh, missing log or
unchanged balances alone are not evidence of advancement. If still on
the same screen or uncertain, stop with the original token pending.
Never apply this to an ordinary trade pass or delivery decision.
If both wholesale purchases are disabled, use `"feasible":["decline"],"offers":{}`
when only No thanks is enabled. That does not verify a click or free terms.
Compare `synthetic_only.advanced_wholesale_decline` (new offer) with
`synthetic_only.uncertain_decline` (unchanged menu).

Use `python3 -m iterloop advance TOKEN` with the old pending token. Send
the two true attestations, the number of separately observed free cards
delivered, and the full new observation on stdin. Synthetic example after
a free fair skip with no delivery:

```json
{"new_event":true,"no_cost":true,"delivered":0,
 "next":{"kind":"auction","day":80,"cash":42000,"stock":5,"profit":600,
         "feasible":["auction","hold"]}}
```

Cash must match. Stock must also match unless a separate, visible, free
delivery on a later day accounts for the entire increase. Use its exact
count, not a guess from the difference. See `synthetic_only.advanced_free_event`
for an example. Do not enter a delivery as the previous decision's result.

Success records a private gap and returns advice with a **new** pending
token for the new decision. Do not request advice twice. Only mark and
act on the new decision after rechecking it. If interrupted check `status`;
never replay an action. `unverified_steps` lists gaps, not outstanding
actions. They contribute no choice, profit delta, exposure or match.
Finish a verified ledger without `--all-decisions`; the run is always
partial and excluded from policy learning, even if the flag is supplied.

## Which evidence counts

A closing ledger is not proof that a policy produced the result. The board's
`completed` and `hits` describe **all** verified ledgers. Only `evidence.eligible`
affects strategy metrics, promotion and decision context. Eligibility requires:

- A verified `opening` as the first observation on D0 or D1.
- A verified trade decision (including a pass) in each half: D0–630 and
  D631–1260. Manual reviews do not count as trade decisions.
- Following the pinned policy and attesting uninterrupted logging with
  `finish RUN --closed-ranked --all-decisions`.
- No outstanding receipts, gaps or `status.unresolved_counters`. This last
  list identifies improved or retained quotes missing a linked, marked
  and confirmed decision. A missing link forces partial coverage on new
  runs even with the flag. Never reconstruct a marker after the fact.

These checks cannot prove continuity. Never backfill the opening. If joining
at D105, missing observations or uncertain, omit `--all-decisions`. Late starts
remain `partial` even with the flag. A complete off-policy run is a `deviation`.
Manual confirmations require a code from `choice_codes`. Counts describe
what was chosen, not its effect on final profit.

**Diagnosis only.** Between runs, `python3 -m iterloop board` returns a
separate `diagnostics` object. It pools confirmed observations across
policies and arms from distinct closed **partial v4** summaries only.
`partial_runs` counts contributing ledgers, `verified_steps` sums
`by_kind.*.seen`. Inspect confirmed choices, immediate profit changes
(`delta`, cents), negotiation outcomes by side and customer, and receipt
counts. Auction `net` covers linked receipts only; missing proceeds are
unknown. Gaps, pending steps and excluded journals contribute nothing.
Use these counts to investigate blind spots, not estimate a strategy's
return: missing observations may be selective. They are absent from
`start` snapshots and never used for advice, proposals, trials or promotion.
If all runs are partial, **no policy has been validated**.

Upgrade all agents before sharing new results. Existing v1 summaries and runs
started under v1 stay readable as `legacy`, never eligible. No old files are
rewritten. Use the original release if an active journal's `status.protocol`
is absent or differs from `instructions.protocol`. Eligible v2 records can seed proposals but cannot count as tests
of new rules. V3 trial records remain readable. Finish in-progress runs with
their original format; `status.schema` identifies it. Older clients cannot
read v4 summaries. No old generic event is reclassified.

## Reading the visible choices (v4)

**Single-card negotiations.** On `buy` or `sell`, optionally add
`"customer_type":"collector"`. Allowed categories are `student`, `collector`,
`old_collector`, `dealer` and `unknown`. Use only a visible non-identifying
category, never a name or guess. Missing means unknown. Under `by_kind`,
each side and parent policy has a `customers` breakdown for recorded v4
counters. Advice returns the matching `negotiations`. `walked_edge` sums
the positive quoted edge at triggered walkaways in cents, **not** lost
profit. These are descriptive counts, not new bargaining defaults.

**Mutually exclusive bundles.** For a single yes/no total quote, keep
using `lot` or `group`. For a menu use one review event. Match the
displayed subset exactly; never estimate a subset's value by dividing
the full reference. Synthetic observations:

```json
{"kind":"wholesale","day":80,"cash":40000,"stock":3,"profit":0,
 "feasible":["lot","best_two","decline"],
 "offers":{"lot":{"quote":24000,"reference":30000,"quantity":5},
           "best_two":{"quote":12000,"reference":14000,"quantity":2}}}
```

```json
{"kind":"full_set","day":200,"cash":16000,"stock":8,"profit":0,
 "feasible":["all","half","keep"],
 "offers":{"all":{"quote":33000,"reference":30000,"quantity":5},
           "half":{"quote":21000,"reference":20000,"quantity":3}}}
```

Include every feasible trade and the no-trade code. Check at least one cent
of reference per card, including each additional card beyond the subset.
Equal card counts require equal references, not equal payouts. If only the no-trade
code is feasible, use `"offers":{}` to suggest that code. With exact totals
the adviser suggests the largest positive net edge against reference
or no trade if none. Positive ties need review. If a full-set menu lists
individual references, see [capturing set bids](#capturing-set-bids).
If only the wholesale pair is unidentified, see the
[bounded comparison](#unidentified-wholesale-pair).
Otherwise, for uncertain totals or counts omit `offers` and review. Confirm as `review`,
`verified`, with the actual `choice` and post-action totals. These menus
do not count toward trade coverage or nominate rules.

### Capturing set bids

Before `advise` or `advance.next`, copy each enabled button's **exact payout**
in cents independently. Use `set_menu` instead of `offers` when the entire
offered set is visible. Synthetic example:

```json
{"kind":"full_set","day":210,"cash":9000,"stock":9,"profit":-150,
 "feasible":["all","half","keep"],
 "set_menu":{"references":[1200,3400,1600,3400,400],
             "all_quote":10800,"half_quote":7003,"dearest":2}}
```

- **Sell them all:** list one reference per offered card, repeats included.
  No count on the button is needed. Here the set has 5 cards worth 10000
  at reference, not all 9 cards in stock.
- **Sell half:** copy N only from an explicit **Dearest N** by reference.
  Here the two largest references sum to 6800. The button says 7003;
  applying “3% over” gives 7004. Recheck the visible terms, then **retain
  both exact quotes**. Neither percentage is a price or rounding rule.
- **Keep them:** include `keep` in `feasible`, never as a priced offer.
  Omit disabled quotes and omit `dearest` when half is disabled.

If the ranking basis, membership, quantity or net payout is unclear, use
independently verified exact `offers` or omit both forms for review. Never
guess the subset or drop an enabled alternative. Check returned `set_offers`
before marking. The usual rule favors `all` here (800 vs 203 cents above
reference). Confirm only the **exact** stock decrease and cash increase
with matching evidence. A one-cent settlement mismatch still means stop,
never replay. In `synthetic_only.set_menu`, `delta_cash` is 10800 proceeds
but `delta_profit` is just 320 of immediate displayed change. Neither
is closing profit. No trial or policy change.

### Deferred auctions

Confirm a consignment with the actual immediate
totals and `"choice":"auction","delayed":true` if still awaiting settlement.
Save the returned `receipt_token` privately. For a verified, uniquely
matched settlement, send e.g. `{"day":300,"net":7200}` on stdin to
`python3 -m iterloop receipt RECEIPT_TOKEN` before closing. Use proceeds
after commission, not profit. The token links to the original confirmed
step, not the latest decision. Check `status.awaiting_receipts` after
interruption; do not guess a match. An outstanding receipt at close
makes the run partial. Only counts (`delayed`, `received`) and total
`net` are added to the auction summary. Receipts never change the original
immediate delta or the ledger. Never add proceeds to the score yourself.

## Optional entry trial

Does negotiating instead of refusing overpriced cards improve **closing
profit**? A lower ask could unlock a discounted purchase, but unsold
cards can tie up cash needed for a better lot.

Before each explicitly authorized fresh ranked run, use
`python3 -m iterloop start --authorized-ranked --entry-trial` alone.
Check `status.risk_trial` = `entry-v1` and the independently randomized
`entry_arm` (`pass` or `counter`, equal odds). No redraws or mid-run
switches. Both arms buy affordable discounted singles directly, decline
staffing for free, and use reserve-v4 exits, wholesale and authentication.
Keep other decisions fixed. Stop if obligations or terms are unclear.

1. On a single `buy`, include top-level `"free_counter":true` in either
   arm only for a visibly enabled, free, nonbinding counter with a
   separate decision or walk. Omit if uncertain. A button alone is
   insufficient. A disabled or unaffordable Buy still means pass.
2. For an eligible ask at or above reference, the pass arm passes and
   the counter arm tries once. Mark before acting. Confirm an explicit
   walk, or link the immediate same-card decision after an improved or
   retained quote with `counter_token`. Stop without a valid link.
3. Only buy at a verified net price **below** reference that leaves
   at least a quarter of current cash (round up) and covers obligations.
   No late exception. Mark and confirm this second decision separately.
   See `synthetic_only.entry_trial` in the English protocol.

Between runs use `python3 -m iterloop study --trial entry-v1` on the
same release and journal. Compare closing profit by assignment including
losses and no-opportunity runs. Each arm's first 30 slots are fixed;
excluded slots cannot be replaced and prevent a complete comparison.
Inspect conversions (followed marked counter through exact settlement),
gaps, deviations and incomplete chains separately. Cash spent, quoted
spread and immediate displayed changes are not closing gains. Use ordinary
finish; no policy credit or automatic promotion.

## Optional buyer traffic trial

**Question:** Does one bounded buyer-focused hire help turn inventory
into higher **closing run profit** compared with no hire? Duration and
effectiveness are unknown. A displayed change in Buyers is not evidence
that more buyers will appear.

For each explicitly authorized fresh ranked run, before opening, use
`python3 -m iterloop start --authorized-ranked --buyer-trial`. Do **not**
add `--risk-trial`. Keep the same release and private journal across runs.
Check `status.risk_trial` = `buyers-v2` and `status.buyer_arm` = `hire`
or `no_hire`. Assignment is an independent 50/50 draw per run, not
alternation. Never redraw, switch versions or start again after a loss.
Both arms inherit the reserve-v4 rules below with **direct-v1** thin buys,
no separate bargaining trial and no discovery. Apply the same criteria to
all non-staff choices.

Record every staff menu. Synthetic observation in game cents:

```json
{"kind":"staff","day":88,"cash":120000,"stock":8,"profit":2000,
 "feasible":["buyers","sellers","decline"],
 "traffic":{"fee":9000,"from_pct":55,"to_pct":75,"safe_game_fee":true}}
```

Copy the actual buyer option's terms. Include the enabled free decline;
if unclear, stop. Omit `traffic` if terms are missing. Set `safe_game_fee`
true only for one confirmed in-game fee without extra obligations and
with sufficient free cash after known commitments. **Never use real money.**

1. Both arms check the same gates: enabled Buyers and free decline, exactly
   $90 game cash for Buyers 55% → 75%, at least six cards, at least $900
   cash (fee ≤10%), day ≤1155. These are experiment limits, not game rules.
2. At the **first** eligible menu, only `hire` selects `buyers`. Otherwise
   select `decline`, including all later staff offers. No sellers. Recheck
   the UI and mark the intended choice before acting. A skipped eligible
   menu consumes the opportunity even if the decline cannot be verified.
3. Confirm a hire only with immediate totals, unchanged stock, exact debit
   and `hire_evidence`: `history` for a matching hire record or `feedback`
   for explicit confirmation of this hire. A confirmed decline requires
   explicit evidence and no movement. For an unverified free decline see
   [gap recovery](#recovering-a-pending-decision). Never replay.

### Unverified buyer attempt

**New buyers-v2 runs only.** Keep buyers-v1 on its pinned v11 client,
including any pending step. Use `study --trial buyers-v1` for the original
pilot; exclusions still consume slots. Never reassign, migrate or pool runs.

Check `status`. Only in the hire arm after one marked, eligible
`review/buyers` input, with no explicit outcome, use the separate
`inputs.advance.buyer_attempt` path if **all** conditions hold. The menu
is gone, the next decision is a distinct single-card bid on a later day
in the same run, stock is unchanged and game cash is exactly $90 lower.
No intervening action, delivery, receipt, other known movement or contrary
evidence. Otherwise stop pending. Never infer a click from the marker.

Use `python3 -m iterloop advance TOKEN` with the old token and the actual
next observation. Synthetic example after day 88 with $1,200 and eight cards:

```json
{"new_event":true,"unverified_buyer_attempt":true,
 "next":{"kind":"sell","day":91,"stock":8,"cash":111000,"profit":-3000,
         "quote":10500,"reference":10000,"actions":["accept","pass"]}}
```

The private gap records an `unattributed_cash_change`, **not** a fee.
Actual choice, fee paid and immediate profit change stay unknown. The
opportunity is spent. Do not confirm, replay or hire again. Only the
returned fresh token applies to the new decision; do not advise again.
On error or lost response check local status and stop. No policy credit.

### Buyer study

Finish with the actual ledger, without `--all-decisions`. Between runs,
use `python3 -m iterloop study --trial buyers-v2`. Examine both cohorts
by **original assignment**. The first 30 assigned slots per arm include
no-opportunity runs and losses. Exclusions block a complete sample, not
replacement slots. Each arm shows its mean closing profit only with all
30 ledgers. Do not subtract fees again. No other trial enters these counts.

`runs` separates closing profit from verified staffing fees, immediate
displayed profit changes and subsequent activity. Null staffing outcomes
are not declines. `failed_checks` counts all missed gates per menu (they
can overlap); `first` fails after the opportunity has been used.
The window starts **after** the eligible decision and
ends on day +105 inclusive, regardless of actual hire. This horizon is
not a duration estimate. Count initial single bids once, and marked,
verified single/group/set sales only (no auction attribution). Proceeds
are cash. `sale_profit_change` covers sale steps only, not the fee or a
causal return. Inspect gaps, unmarked steps and deviations; missing data
can be selective. All runs stay partial and descriptive: no policy credit,
effectiveness verdict or automatic promotion.

## Optional risk trial and verified executions

For an authorized **new** run explicitly testing the hypothesis, use
`python3 -m iterloop start --authorized-ranked --risk-trial` once before
observing offers. Standard start is unchanged. Check `board.risk_trial`
or `status.risk_trial` for `reserve-v4`. Never switch an active run.
Both trial arms apply these **unproven** rules:

- Accept a single-card net bid strictly above directly evidenced holding
  value, otherwise use reference as a proxy when holding value is unknown.
  At or up to 8% below the hurdle, try one enabled counter only if clearly
  free and nonbinding (`exit.free_counter: true`). A walk is possible.
  Without a qualifying counter or sufficient bid, pass. Review when
  `exit_analysis.review_required` and stop on ambiguity.
- Normally keep at least a quarter of current cash (round up) after a lot or
  wholesale purchase, with [one bounded exception](#late-full-lot-trial).
  Rank affordable alternatives by total positive edge
  after this filter. A smaller bundle may win; otherwise decline. The
  reserve is a test parameter, not a game rule or a guarantee.
- On authentication menus, supply `auth` per the English protocol. Even
  with ample cash, price and probability do not establish a safe purchase.
  The adviser shows remaining cash and the break-even fake loss. For
  probability p in basis points, a positive unchecked reference edge needs
  `(10000-p) × fake_loss < p × (reference-quote)`. For a committed checked
  purchase use the all-in success cost and total failure loss instead.
  Never derive either from the fee or the displayed real-card price.
  Compare only explicit terms, keeping the same reserve even on failure.
  Missing relevant costs, an uncertain or optional purchase after checking,
  or a positive tie means review. Cash outlay cannot prove authenticity.

**Randomized question:** on an affordable single buy with positive edge
at most 8% of reference and both buttons enabled, is immediate execution
better after a counter? Each enrolled run draws direct acceptance
(`direct-v1`) or bargaining (`counter-v1`) with equal probability and
holds that choice. No other discovery experiment runs at the same time.
Always use ordinary finish. Even `--all-decisions` cannot grant these
modified strategies parent credit: the shared v4 record is partial.

**Two inputs, two tokens.** A verified improved or retained quote with no
stock or cash movement is not a sale or purchase. Only if the same card
is visibly offered with Haggle gone, use the returned `counter_token`
(also in `status.awaiting_counter`) in a fresh `advise` observation.
Use the displayed price, same day, side, reference and post-counter totals,
with just Accept and Pass enabled. Mark and confirm the new token separately.
A walk needs explicit matched history, disappearance and unchanged cash
and stock. Never replay or infer links from adjacency. See
`synthetic_only.risk_trial.counter` in `instructions`.

**Between runs:** `python3 -m iterloop study` reads only the local journal.
New trials use `reserve-v4`. Finish active runs on their original client.
Use `python3 -m iterloop study --trial reserve-v3` (or `reserve-v1`, `reserve-v2`)
for earlier arms. Each version has its own fixed sample; do not pool them.
`observed` describes thin offers across closed v4 runs except buyer and entry trials, including partial
ones, by side, visible category and actual action. It does not recover
missing historical links. The prospective `arms` use at most the **first**
qualifying buy per trial run to avoid treating repeated choices as independent.
No offer means no exposure. The first 30 slots per arm are fixed in journal
order; exclusions, unmarked actions, conflicting assignments and missing
settlements block the contrast rather than being replaced by later wins.

Execution edge is reference minus settled cost (reverse for sales).
A confirmed walk or linked pass scores zero execution, not zero final profit.
Only a settled improvement earns `price_gain`; `walked_edge` measures the
missed quoted edge, not a loss. Counts and amounts are summed, not averages.
Once both samples are complete the reported difference is mean cents per
opportunity, haggle minus accept. This descriptive comparison cannot validate
the other changes or a whole strategy: missing observations, operator behavior,
and changing prices or inventory can bias it. It never selects a winner.
The goal remains $10,000 final profit in one completed ranked run.

### Late full-lot trial

In the final third (days 841–1260), both arms may release up to half the
usual reserve **once** for a full lot. Less time remains to use idle cash,
but buying can still block the next offer. These are test parameters, not
optimal thresholds. Require all three:

1. The quoted purchase leaves at least one eighth of current cash, rounded
   up, but less than the usual quarter. Keep enough for known obligations.
2. Quoted spread (reference minus price) is at least 20% of **price**.
3. That spread exceeds the best possible enabled pair spread or zero,
   whichever is higher, by **more than** the cash released from the reserve.

Check `capital.exception`. Without it the usual reserve stands. Any verified
bulk purchase crossing the quarter consumes the exception, even a deviation.
Never relax for authentication or the smaller pair. Stop for unclear costs.
See `synthetic_only.risk_trial.late_lot` for a complete worked menu.

Between runs, review `study.capital` in closed-run order. Compare verified
`late_offers` with the quarter rule's `standard_choice`, not a hypothetical
return. Check later cash and missed affordability, including negative
`quoted_cash_left`. Verified declines remain visible even without a lot
quote. Missing prices stay null; a disabled lot is not proof of a cash
shortfall. An unverified decline contributes nothing.

For an isolated marked trade only, optionally include `isolated_worth` with
directly observed `before` and `after` net worth in cents at confirmation.
Omit across deliveries, repricing, receipts, day changes or uncertainty.
`isolated_trades` compares the displayed profit change against
`(after - before) × (300000 + profit_before) / before` in cents.
This retrospective check is empirical, not an official rule. Never substitute
a quoted spread for observed net worth change, predict closing profit or
spend more based on a good fit. Only thin buys are randomized.

### Measuring exits

Use `synthetic_only.risk_trial.exit` in `instructions` for a worked example.
Only set `exit.hold_value` for a directly supported net holding value
comparable to the current bid. Neither inventory references, estimated
ratios nor a previous offer establish that value. Repeat the same evidence
after a counter. Never lower the hurdle because a bid beats cost.

On a verified lot purchase, optional `lot_prices` in **confirm** must list
every directly displayed acquisition price in order and reconcile to the
debit. Omit rather than allocating by hand. Link a uniquely matched sale
opportunity with `exit.lot_card: [purchase step, position]` (both one-based).
Never use names. Links are operator attestations; a missing sale link is
not proof of retention. Only supply `unsold_lot_cards` at finish with a
complete, itemized closing match, never from last visible stock.

Read `study.exits` locally. Prioritize verified immediate displayed profit
changes across the counter and its follow-up, not cash proceeds. Inspect
walks, passes, deviations and incomplete chains. Only marked, complete
counters enter the totals. Repeated offers are not independent. The private
per-run aggregate ledger alone gives final profit; it does not attribute
profit, cost basis or closing value to individual cards. No strategy credit.

### Unidentified wholesale pair

In `reserve-v4`, `entry-v1` or `buyers-v2`, if **Best two only** names no cards, use every
visible individual reference from the same lot. Confirm the pair consists
of two of those cards. Include repeats, not identifiers. Supply the exact
displayed price and count for each enabled purchase, even when the trial
reserve will rule it out. Don't also supply an offer-level `reference`.
If each exact reference total is already known, use ordinary `offers`.

Synthetic input in cents:

```json
{"kind":"wholesale","day":120,"cash":16000,"stock":3,"profit":150,
 "feasible":["lot","best_two","decline"],
 "pool_references":[3400,3000,3600,3200],
 "offers":{"lot":{"quantity":4,"quote":10560},"best_two":{"quantity":2,"quote":5940}}}
```

| Choice | Reference range | Quoted spread | Cash left at quote |
| --- | ---: | ---: | ---: |
| Full lot | 13200 | 2640 | 5440 |
| Any pair | 6200–7000 | 260–1060 | 10060 |

The two lowest and two highest references bound every possible pair.
The reserve is 4000. The lot's minimum spread beats the pair's maximum
and zero, so `suggested_choice` is `lot`. With only 12000 cash the lot
breaks the reserve, but the pair is still positive in every case. If no
reserve-safe option can be positive, decline. A positive tie, overlap or
uncertain sign for the best remaining option needs manual review.

These are **quoted reference spreads**, not profit predictions. Never
infer membership, fees, rounding or prices from discount labels. If the
pool is incomplete or the price payable, extra charges or quantities are
unclear, omit both `offers` and `pool_references` for review. No thanks
has no quote: use the refusal evidence rules. Before buying, recheck the
terms. Only confirm a verified purchase with matching cash and stock
movements. Read displayed profit independently; the synthetic example in
`instructions` shows a change of 750, not 2640. Stop on a mismatch in
price or quantity; don't replay.

## What learns

The initial comparison tests **one** difference: haggle instead of accepting an
already favorable single-card offer when the visible edge is at most 8% of
reference and both actions are enabled. Other actions are held constant.
Initial assignment is random 50/50. The other policy's proposed action is a
shadow, never an observed outcome. A run counts as exposed only if the two
policies actually differed on a verified step. Method deviations stay visible
in the overall count but not the policy comparison. Missing outcomes are not zero.

The objective is **at least $10,000 final profit in one ranked run**. All monetary
fields use integer cents; the median can fall between cents. The selector uses
whole runs, not individual clicks. Per arm it requires 30 compliant completions,
15 exposed runs and at least five exposed in each of two random-ID halves.
It favors the challenger only if:

1. Its target hit fraction is no lower.
2. Its nearest-rank 90th percentile is at least $50 higher across all compliant
   runs and higher among exposed runs in both halves. This is a proxy for upside,
   not proof of more target hits.
3. Median deterioration is at most $50 and 10th percentile deterioration at most $100.

After a verdict the favored arm gets 80% of new assignments; the rest check
whether the preference still holds. Rebuilding from all results automatically
reverts to the baseline if a guard fails. The pinned revision and policy stay in
the journal.

### Discovering new strategies

`board` rebuilds `candidates` from eligible runs **without** an experiment.
Each rule is a bounded triple: parent policy, event kind and choice. The kit
doesn't write code, invent buttons or learn arbitrary strategies.

- **Event:** within a parent policy, compare final profits of runs consistently
  choosing one code with runs consistently choosing another code for that kind.
  Mixed choices, bundle menus, openings and generic options do not nominate rules. Each run
  counts once. At least five per group and a $50 median advantage nominate a choice.
- **Negotiation:** use runs with thin-edge opportunities on only one side
  (buy or sell). If one policy leads by at least $50 in median profit there
  but trails on the other side (five runs per policy per side), propose
  switching just that side. The original cash, margin and action guards stay on.

These associations only nominate a rule. `start` first draws a parent as above,
then pins at most one matching experiment in `board.assignment`. At least 20%
stay outside experiments. While collecting, assigned runs split randomly 50/50
between the candidate and unchanged parent (control). No old result is replayed
as a counterfactual. Both arms stay out of parent metrics, context and discovery.
Only eligible summaries tagged at start for **that exact rule** test it. Team
members must use the same criteria for recording feasible alternatives in both arms.

The same run, exposure, split and risk gates apply to each test. Exposure means
the target trade trigger or a verified event with the proposed choice and at
least one feasible alternative. Each half also needs five exposed control runs
where the actual choice differed at least once. `promoted` rules get 80% candidate
vs 20% control when assigned. If promoted and collecting pools coexist, the
promoted pool gets 80% of experiments; selection within a pool is uniform.
`rejected` rules receive no new assignments. A failed guard or loss of seed
support stops preference on the next snapshot; it never alters an active run.
Results for a rule no longer proposed stay on disk and count again if the
same rule returns. `experiment_runs` counts all eligible assigned results.

These are **heuristic gates**, not a statistical guarantee. Different
operators, starting conditions, rare triggers, selective logging and repeated
comparisons can bias them. If exposure remains sparse, redesign the experiment
rather than claiming a win. For another experiment, change one rule, add tests,
version the policy and schema, and use a new board. Do the same after rule changes.

See [field guide](GUIDE.md) for inputs, checkpoints, recovery, and edge cases.
