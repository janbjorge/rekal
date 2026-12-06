# Injection relevance calibration

Calibration of the recency-free `min_relevance` gate against the judged
pydantic and sqlmodel benchmark runs recorded on 2026-08-02.

## Decision

Keep `DEFAULT_MIN_RELEVANCE = 0.0` (off).

The two material content-harm cases do not separate from useful recalls.
sqlmodel has a useful held-out recall below its harmful one, so every
nonzero floor that removes the sqlmodel harm also removes a measured win.
Counterfactual sweeps over the recorded runs did not find a floor that
improved pooled median cost.

Update 2026-12-02: the default is now `0.0625`. It replaces the hybrid
`min_score=0.25` floor (0.8 * relevance + 0.2 = 0.25 for a brand-new memory),
which dropped old memories regardless of relevance. The sweep above ran with
that hybrid floor still in place.

Update 2026-12-06: the floor value is unchanged, but what passes it changed.
FTS queries drop English stop words and chat filler, and an FTS hit counts
toward the floor only when the memory matches every query token; otherwise
the floor reads the vector part alone. On v3.5.0, 9 of 12 chatty prompts
("yes do that", "go ahead") injected a block on the pydantic seed and 10 of
12 on sqlmodel, carried by one incidental word with no vector support. After
the change: 0 of 12 and 1 of 12 (sqlmodel "continue", a one-word query that
literally matches two memories). Tier-1 hit@1 / MRR / right_in_top10 /
right_injected and bare-identifier recall did not drop on either seed. This
was validated offline only, against the frozen seed DBs with the real
embedding model; no paid arm was rerun.

This is a calibrated default, not an uncalibrated placeholder. Revisit it
after the benchmark matrix covers more repositories.

The offline `eval` command (Tier 1) is the cheap standing signal for this
recalibration: it scores right-subsystem recall (hit@1 / MRR) per repo for
$0, so a floor's effect on retrieval can be watched continuously without
rerunning the paid matrix.

## Method

For every `(repo, pair, role)`:

1. Recall from the frozen seed DB with `REKAL_MIN_RELEVANCE=0`.
2. Record the first result's hybrid score and recency-free relevance.
3. Compare median warm-seed cost with median warm-empty cost. This isolates
   the effect of recalled content from fixed hook overhead.
4. Recall every query again at each candidate floor and record which queries
   return no memories.
5. Replace those queries' warm-seed observations with the corresponding
   warm-empty observations. This estimates the no-injection outcome without
   paying to rerun the matrix.

The substitution is a counterfactual estimate, not a causal rerun. Before a
nonzero default ships, rerun candidate floors as real benchmark arms.

## Boundary cases

| repo | pair / role | relevance | hybrid | warm-seed - warm-empty | outcome |
|---|---|---:|---:|---:|---|
| sqlmodel | setattr-dual-write / heldout | 0.134 | 0.281 | -$0.076 | useful |
| sqlmodel | field-metadata / heldout | 0.138 | 0.284 | +$0.070 | harmful |
| sqlmodel | field-to-column / heldout | 0.142 | 0.287 | -$0.029 | useful |
| pydantic | validators / heldout | 0.161 | 0.295 | +$0.087 | harmful |
| pydantic | config / heldout | 0.166 | 0.299 | -$0.161 | useful |
| pydantic | serializers / heldout | 0.172 | 0.304 | -$0.022 | useful |

Negative cost deltas are wins: memory made the run cheaper. The overlap is
present in both recency-free relevance and the full hybrid score.

## Floor sweep

The table substitutes warm-empty observations for every query that returned
no memories at the tested floor, then pools all 120 warm observations from
both repositories. Quality is the mean judge score.

| floor | gated boundary cases | pooled median cost | mean quality |
|---:|---|---:|---:|
| 0.000 | none | $0.112 | 1.992 |
| 0.139 | sqlmodel setattr-dual-write + field-metadata | $0.117 | 1.992 |
| 0.143 | above + sqlmodel field-to-column | $0.115 | 1.992 |
| 0.162 | above + pydantic validators | $0.115 | 1.992 |
| 0.167 | above + pydantic config + sqlmodel init-lifecycle/select-dispatch | $0.117 | 1.992 |
| 0.173 | above + pydantic serializers + sqlmodel relationship-instrumentation | $0.127 | 1.992 |

The quality column above came from the original judge, which was saturated
(359/360 answers scored 2). It does not establish that gating is
quality-neutral. Issue #78 replaced the rubric with a strict
lowest-applicable one (tie-break toward the lower score). A 6-answer smoke
regrade of `field-metadata/heldout` under the new rubric split 5x1 / 1x2 on
answers the old judge had all scored 2 — the signal now discriminates, but
the full matrix must be re-judged before any quality-parity claim (and thus
any nonzero floor) is trusted.

## Recalibration bar

A future nonzero default needs:

- judged results from more than two repositories;
- a candidate floor that improves real (not substituted) warm-arm cost;
- no material quality regression under a discriminating judge; and
- a stable gap between harmful and useful top-hit relevance.
