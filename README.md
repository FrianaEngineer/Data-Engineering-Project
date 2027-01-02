# Data Engineering Project

**Live demo: [patient-pipeline.streamlit.app](https://patient-pipeline.streamlit.app)** (synthetic data; the demo
logins are on the sign-in page). If the app is asleep, click the button to wake it and give it a moment to start.

A patient-tracking data pipeline built on synthetic hospital data. Daily census files (one per day, listing the
patients in hospital) are stored in a database (Postgres or DuckDB), checked day against day, and turned into patient, admission and
coverage tables through a bronze → silver → gold pipeline. A Streamlit app is used to add days, run validation
gates and the pipeline, review held rows and view the results.

**Full guide: [2_PROJECT/README.md](2_PROJECT/README.md)**

## Architecture

![The app reads the last 7 days from Redis and older days from Postgres; saves go to Postgres and then through the pipeline](2_PROJECT/docs/architecture.svg)

## Quick start

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/). From the repository root:

```bash
uv sync
uv run python 2_PROJECT/app/demo_accounts.py       # makes the sign-in accounts, once
uv run streamlit run 2_PROJECT/app/streamlit_app.py
```

No database server is needed: by default the app keeps its data in a local DuckDB file, which starts empty. Postgres, Redis,
Groq and Ollama are optional; the [full guide](2_PROJECT/README.md#launch-the-app) covers them and the sample data.

## Where to find things

| Looking for | Go to |
|---|---|
| The app's pages | [`2_PROJECT/app/streamlit_app.py`](2_PROJECT/app/streamlit_app.py) |
| The pipeline steps, in order | [`2_PROJECT/app/pipeline.py`](2_PROJECT/app/pipeline.py); the scripts are in [`2_PROJECT/engineering/`](2_PROJECT/engineering/) |
| Duplicate patient scoring | [`2_PROJECT/engineering/duplicate_patients.py`](2_PROJECT/engineering/duplicate_patients.py) |
| Ask the data | [`2_PROJECT/app/ask_ai.py`](2_PROJECT/app/ask_ai.py) |
| Database tables | [`2_PROJECT/db/`](2_PROJECT/db/) and the [data model picture](2_PROJECT/docs/data_model.svg) |
| Tests | [`2_PROJECT/tests/`](2_PROJECT/tests/) |
| What every file does | [Project layout](2_PROJECT/README.md#project-layout) |
