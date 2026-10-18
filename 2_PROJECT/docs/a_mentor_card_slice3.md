# Mentor Prep Card — SLICE-03

**Topic:** Temporal / CDC / Leakage
**Friana should already know:** Slice 1 and Slice 2 (P3-1).

**Prepare only:**
- `2_PROJECT/engineering/cdc/cdc_pipeline.py`
- `2_PROJECT/engineering/python/leakage_safe_features.py`
- `2_PROJECT/engineering/sql/temporal_labels.sql`

**Inspect Friana evidence:** decision-time statement; unsafe/safe feature comparison; late-arrival decision note; diff; tests; transfer explanation

**Ask:**
- At exactly what time was this value knowable?
- Why can historical replay leak future data?
- When should a late event cause restatement instead of hold?
- Which is worse here: stale data or temporally invalid data?
- What user-facing claim must change if corrections arrive after publication?

**GREEN:** Diagnose/remove one leakage case, reason through late arrival, modify/test temporal behavior, and transfer to a different reporting latency.
**YELLOW:** can run/describe but needs prompts, cannot justify a key choice, has incomplete evidence, or cannot transfer.
**RED:** cannot state the central boundary, cannot trace core behavior, makes unsafe decisions.

**Changed case (transfer):** change from real-time admission-time use to a next-day finalized dashboard and redefine the safe as-of boundary.
