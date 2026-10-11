# Slice 3 — Time, Changes and Leakage

Put this `Slice-03` folder next to `Slice-02` in your repo.

Start with `1_READ_FIRST/b_friana_card_slice3.md`.

Run the scripts from inside `Slice-03/2_PROJECT`, in this order:

1. `python engineering/cdc/cdc_pipeline.py` — what changed between day 1 and day 2?
2. `python engineering/python/medallion_pipeline.py` — builds the trusted (silver) admissions.
3. `python engineering/python/leakage_safe_features.py` — features that only use the past.

`engineering/sql/temporal_labels.sql` builds a 30-day readmission label.

`test_files/admissions_READMIT.csv` has one patient admitted twice — copy it over `data/bronze/admissions.csv` to see readmission in action (`admissions_ORIGINAL.csv` puts it back).

Before you run anything, write down what you expect to see.
