# DEEP-RETRO.md — daily deep-retro procedure

Run once daily (after the last system brief). Never defer settlement grading to
"later" — grade what settled today, today.

## 1. Audit every strategy edit since last retro

- List each strategy/threshold/prompt edit (via `strategy_rev` in briefs).
- Verdict each: **keep** (evidence held), **sharpen** (partially held, follow-up
  proposal filed), or **revert** (evidence broke — roll back same session).

## 2. Grade the biggest estimation errors

- Pick the top 1–3 forecasts/estimates that missed worst (WR, signals/day, P&L).
- Record predicted vs actual with numbers; name the faulty assumption.

## 3. Reconcile forecast/skip coverage vs settled outcomes

- Every forecast and every skip ("no candidates pass", HOLD) gets a settled
  outcome row: right / wrong / unknowable, with payoff or cost of being wrong.
- Coverage check: share of settled outcomes that had a prior forecast. Gaps →
  proposals for missing coverage.

## 4. Extend counterfactual tables same-commit

- Update the counterfactual table (what the alternative action would have paid)
  in the SAME commit as the grading — never a deferred follow-up.

## Checklist

- [ ] All edits since last retro verdict-kept/sharpened/reverted
- [ ] Top estimation errors graded with predicted-vs-actual numbers
- [ ] Forecast/skip coverage reconciled vs settled outcomes
- [ ] Counterfactual table extended in same commit
- [ ] New structural oddities filed in `proposals.md`
- [ ] `proposals.md` open entries endorsed or rejected

## Commit convention

One commit per retro: `retro: <lesson>` (e.g. `retro: starvation-loosen rung
too coarse on low-ATR symbols`). The commit includes grading + counterfactual
update + any proposal endorsements/rejections together.
