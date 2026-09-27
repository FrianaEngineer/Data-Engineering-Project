# Mentor Prep Card — SLICE-02

**Topic:** Relational & History / C2  
**Friana should already know:** SLICE-01 CORE must be GREEN for package completion; basic grain/key/cardinality language.  
**Prepare only:**
- `technical_project_v9/packs/MESSY_DATA_DE_BUSINESS_PACK_02_RELATIONAL_HISTORY_ENGINEERING/engineering/pyspark/relational_engineering.py`
- `technical_project_v9/packs/MESSY_DATA_DE_BUSINESS_PACK_02_RELATIONAL_HISTORY_ENGINEERING/engineering/sql/join_cardinality_diagnostics.sql`
- `technical_project_v9/packs/MESSY_DATA_DE_BUSINESS_PACK_02_RELATIONAL_HISTORY_ENGINEERING/engineering/scd/scd_demo.py`
- `technical_project_v9/packs/MESSY_DATA_DE_BUSINESS_PACK_02_RELATIONAL_HISTORY_ENGINEERING/engineering/incremental/incremental_load.py`

**Inspect Friana evidence:** grain statement; cardinality prediction; pre/post counts; working-copy modification; test output; SCD/incremental classification; defense note

**Ask:**
- What is the exact fact grain before and after the join?
- Why is drop_duplicates(keep="first") not automatically a valid production policy?
- What makes an incremental rerun idempotent?
- When does preserving attribute history materially affect a downstream decision?
- What is the cost of rejecting ambiguous dimension rows vs resolving them manually?

**GREEN criterion:** Restore intended grain, explain history choice, distinguish insert/update/no-op, modify/test one case, and solve the legitimate-version transfer case.

If prerequisite weakness appears, use `../../../../dependencies/NO_HUNTING_REFERENCE_INDEX.md`; return Friana to **Return to P3-1 / SLICE-02 current block.** when GREEN.
