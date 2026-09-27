# Friana Current-Block Card — SLICE-02

**Block ID:** P3-1-SLICE-02-B01  
**Topic:** Relational & History  

### What am I learning?
grain; primary/business/foreign keys; 1:1, 1:M, M:1, M:M; join multiplier; record loss; SCD1/SCD2; idempotent incremental loading

### Why does it matter?
Preserve the intended fact grain and business history so joins and incremental processing do not silently multiply, lose, or rewrite facts.

### What do I do before the mentor session?
1. Read the business + technical purpose in the complete slice card.
2. Open only the listed code anchors.
3. Write one prediction about the CORE exercise before running anything.
4. Attempt the exercise and record what confused you.

### What do I do independently?
Repair a copied non-unique dimension join, show pre/post row counts and uniqueness, change one history value, classify SCD1 vs SCD2 outcome, then add one unchanged incoming row and prove no-op behavior.

### What do I modify/debug/test?
- Modify: Repair the join or dimension policy in a working copy and explain why the chosen policy matches the business grain.
- Debug: Find the first place cardinality departs from expectation and prove whether the defect is source, dimension, join predicate, or history logic.
- Test: Add or run a deterministic cardinality/history test including insert/update/no-op behavior.

### What evidence do I keep?
grain statement; cardinality prediction; pre/post counts; working-copy modification; test output; SCD/incremental classification; defense note

### What proves GREEN?
Restore intended grain, explain history choice, distinguish insert/update/no-op, modify/test one case, and solve the legitimate-version transfer case.

### Changed case
Two rows share a business key but have different valid effective dates. Decide whether this is a defect or legitimate history.

### If I am YELLOW/RED
Use `../../../../dependencies/NO_HUNTING_REFERENCE_INDEX.md` and then return to: **Return to P3-1 / SLICE-02 current block.**
