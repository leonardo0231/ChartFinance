# Entry quality and regime filters · pre-comparison rules

Freeze Combined V3 (2a3be4046e63014eaaeff09ed5fc8e6e4c64c0406685a249e47905bdc77c9cb3), XAUUSD M15. One attempt per impulse. After full qualification consume the attempt even when vetoed, before arming a candidate. Observe occupied legs as before. Each test changes only one veto, evaluated at the closed bar. No combinations or threshold search.

| ID | Reject when | Hypothesis |
|---|---|---|
| efficiency | Absolute 12-bar net move / sum of absolute close changes < 0.20 (flat = 0) | Choppy price paths reduce follow-through |
| alignment | EMA55 is not beyond EMA200 in the direction of entry | Avoid trading a short-lived move against the larger trend |
| shock | Current true range > 2 times preceding ATR14 | An unusually wide recovery may be a temporary spike |
| stretch | Directional close distance past EMA21 > 1.5 current ATR14 | Avoid chasing an extended recovery |
| activity | Tick volume below half the median of 20 preceding bars | Thin activity can weaken a level test |
| room | (Capped reward minus existing estimated cost) / planned stop distance < 2 | Avoid obstacles too close to the trade |

Reuse prior entry-audit gates. Outcome is reaching the first R on the executable exit side before the original stop, measured among completed fills with research protection at 1R. Report missing opportunities including original targets, added fills and first-stop counts. A failed first R is a proxy, not proof of error. Require higher 1R rate, positive and higher net USD per closed trade, higher total net, at least 90% of baseline fills and no greater percentage tick drawdown in the costed research scenario. Test spread-only and fixed rounded SL/TP for sensitivity. Keep the deployment mode unchanged unless also supported there.

Development: June–December 2025 and January–June 2026, separate flat starts. Rank six single filters by pooled development change in first R rate among those passing the gate (use worst within-run drawdown), then net, then name. If none passes, show the best 1R change among filters retaining 90% as diagnostic only. Evaluate July 1–December 15 2026 with the same rules. No re-ranking for adoption on those dates. Other comparisons on those dates are descriptive. This latter interval has been used for earlier entry and exit experiments. It cannot certify independent OOS by itself. Preserve the previous requirement for confirmation on previously unused dates before default adoption.

Local MetaQuotes Demo archives, stored clock treated as UTC, closed bar at t+900 s, full fills with zero additional latency, first require a resting limit, Ask for buy and Bid for sell. Stop and target on the opposite quote. USD 10000, .10 lot, multiplier 100, point .01, no swap, 600 warmup bars per segment. Historical spread plus USD 3.50/lot/side commission and five points adverse slippage on stops and on limit entries capped by limit. No live or broker calls. No unfinished labels across boundaries.
