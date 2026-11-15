# UI redesign plan: current app vs `sample_screens/`

Compares the running Streamlit app ([streamlit_app.py](../app/streamlit_app.py)) with the four mockups in
`sample_screens/`. For each part it says what stays the same, what is added or changed, and how it would be
built. **Status: implemented** (decisions in section 5).

The mockups:

| Mockup | Role | Page shown |
|---|---|---|
| `Admin · Home-html/Proposal-Admin.dc.html` | Admin | Home (new) |
| `Receptionist · Home-html/Proposal-Receptionist.dc.html` | Receptionist | Home (new) |
| `Audit Reviewer · Approvals-html/Proposal-Auditor.dc.html` | Audit Reviewer | Approvals |
| `Insurance Verifier · Insurance changes › Review-html/Proposal-Verifier.dc.html` | Insurance Verifier | Insurance changes → Review |

Only the `.dc.html` files are design. `support.js` and `vendor/` are the mockup runtime and are not used.

---

## 1. What stays the same

The redesign changes the screens, not the data or the pipeline.

- **Pipeline, gates and medallion logic.** `pipeline.py`, `gates.py` and the engineering scripts are not touched.
  RED still writes no gold rows, gates still check structure only, and only days in the DB are checked.
- **Pipeline output schema.** No new summary keys or columns, and `required_columns` is unchanged. Every number
  on the new screens is read from what the run record and DuckDB already hold.
- **Business modules.** `approvals.py` (maker/checker, `APPROVER = {'receptionist': 'admin', 'admin': 'auditor'}`),
  `coverage_cases.py` (states, `DECISIONS`, `REASONS`, notifications), `coverage_forms.py`, `change_form.py`,
  `flags.py`, `issues.py`, `snapshot.py`, `changes.py`, `events.py` and `store.py` keep their functions. The UI
  calls them the same way.
- **Sign-in.** `auth.py` hashing, `secrets.toml` accounts, `demo_accounts.py`, and `can()` / `require()` before
  every action. The roles stay Admin, Receptionist, Insurance Verifier and Audit Reviewer.
- **Rules the screens explain.**
  - A change to a past day needs a second person's approval, and nobody approves their own.
  - A coverage change is held until it is verified.
  - A request that is sent back needs a reason.
  - Approving a change, or verifying a coverage case, reruns the pipeline.
- **Page content that moves without changes.** These keep their current code and only move to a different page
  or tab:
  - Summary hero cards and charts
  - Daily patients tabs: Days, Add a day, Historical ingest, View / edit a day
  - The coverage gate shown when a save changes coverage
  - Rows to review
  - Audit trail
  - What changed
  - Change report
  - Flag tracking
  - Pipeline steps and logs
  - File changes
  - Run history
  - Ingest log
  - Day history
  - Query DuckDB
- **Date picker behaviour.** It follows the latest day until someone picks a date. Only how it looks changes
  (see 2.2).

---

## 2. What changes: shared parts (all four screens)

### 2.1 Look and feel

| Now | Mockup |
|---|---|
| Default Streamlit theme, emoji status icons (✅ ⚠️ ⛔) | IBM Plex Sans/Mono, light grey page (`#F3F5F8`), navy sidebar (`#162235`), white cards with 12px corners |
| `st.success` / `st.warning` / `st.error` banners | Small rounded **status pills** with an icon: `fix` red, `wait` amber, `ok` green, `info` blue, `off` grey |
| Long `st.markdown` paragraph at the top of each page | Title, one-line subtitle, and details in a collapsed **More information** section |
| Buttons: primary or default | Primary blue `#1F5FD1`, fix red `#B42318`, approve green `#16703A`, danger outline, all at least 44px high |

**How:**
- Add `.streamlit/config.toml` with a `[theme]` section (primary colour, background, text, fonts) and a
  `[theme.sidebar]` section for the navy sidebar.
- Add a new `app/ui.py` that injects one `<style>` block with `st.html`. It holds the classes for pills,
  task cards, the red panel and stats, copied from the mockups' `<helmet><style>`.
- `ui.py` also has small helpers:
  - `pill(kind, text)` returns HTML for a pill with its SVG icon.
  - `task_card(kind, label, title, button, on_click, key)` uses `st.container(border=True)`, a pill, a title and
    an `st.button`.
  - `fix_panel(title, wrong, todo, buttons, more)` draws the red-bordered panel.
  - `stat(label, value, sub='')` draws one "At a glance" number.
  - `more(text)` is an `st.expander('More information')`.
- Map button colours with `st.button(type='primary')` plus a `key` prefix that CSS targets (`.st-key-fix_*`,
  `.st-key-ok_*`), so red and green buttons don't need custom components.
- `STATUS_ICON` / `STATUS_COLOR` stay for charts; pills replace them in text.

### 2.2 Sidebar and menu

| Now | Mockup |
|---|---|
| `st.title`, "Signed in as", Sign out at the **top** | Logo and name at the top; name, role and Sign out at the **bottom** |
| `st.radio('Go to', …)` with 7 pages: Summary, Daily patients, Gates & run, Results & review, Coverage verification, Approvals, Admin | Menu per role with jobs as names and **count badges** (Home 4, Approvals 1, Rows to review 2) |
| Admin tools all in one "Admin" page with tabs | A separate **Technical tools** group under the main menu (Admin only) |
| Notifications expander in the sidebar | **Bell button** at the top right of the page with a red count and a drop-down list |
| Date picker and "Latest run" caption in the sidebar | "Data date: Nov 7 (latest)" button and "Last run: RED, gold not updated" pill in the page header |
| Approvals waiting shown as an `st.warning` in the sidebar | It becomes a task card on Home and a badge on Approvals |

**How:**
- Replace `PAGES` and the radio with `st.navigation({...})` and `st.Page(func, title=…, url_path=…)`.
  Streamlit 1.66 supports grouped sections. Use `{'': main_pages, 'Technical tools': tool_pages}` for the
  Admin, and a single section for the other roles.
- Show counts as part of the page title, for example `st.Page(home, title='Home · 4')`. A sidebar `st.html` row
  could draw an amber badge, but text in the title is simpler and works with keyboard and screen readers.
- Keep `st.session_state['goto']` jumps by calling `st.switch_page(page)` from task-card buttons.
- Put the user block at the bottom of `st.sidebar` after `st.navigation`, so it sits below the menu.
- Add a page header helper `ui.header(title, subtitle, right=…)`. It uses `st.columns([4, 2])`:
  - left: H1 and caption
  - right: run-status pill, data-date `st.popover` with the existing `date_picker()` inside, and a bell
    `st.popover` with the existing notification list, plus "Mark all read" and "See all"

### 2.3 Menu per role (with the permission changes)

| Role | Menu in the mockup | Uses existing code |
|---|---|---|
| **Admin** | Home · Summary · Daily patients · Insurance changes · Approvals · Rows to review. **Technical tools:** Gates & pipeline run · Run logs & file changes · Flags & history · Ingest log & day history · Query the database | Summary, Daily patients, `page_cases`, `page_approvals`, `rows_to_review`, `page_gates`, `page_admin` tabs |
| **Receptionist** | Home · Daily patients · Insurance changes · My requests · Rows to review | Daily patients, `page_cases`, the "Your requests" part of `page_approvals`, `rows_to_review` |
| **Audit Reviewer** | Approvals · Audit trail · Flags & runs · Insurance changes (view only) | `page_approvals`, `audit_tab`, `flag_tracking` and Run history, `page_cases` read-only |
| **Insurance Verifier** | Insurance changes · Coverage change report | `page_cases`, `change_report` |

Permission changes in `auth.ROLES` these imply:

1. **Admin loses `cases.verify` and `forms.verify`.** The mockup says "Only the Insurance Verifier records
   decisions". Today `admin` has `set(PERMISSIONS)`, so this becomes `set(PERMISSIONS) - {'cases.verify', 'forms.verify'}`.
2. **Receptionist loses `page.gates`.** Gates & run isn't in their menu. Their saves still run the pipeline
   through `auto_run()`.
3. **New page permissions** replace `page.results` and `page.admin`:
   - `page.home`
   - `page.issues`
   - `page.audit`
   - `page.report`
   - `page.requests`
   - `page.tools`

   The tab permissions inside them (`issues.view`, `audit.view`, `flags.view`, `runs.view`, `admin.tools`) stay
   as they are.
4. **Verifier no longer has a Results & review page.** They keep `report.coverage` through the "Coverage change
   report" page.

These are decisions to confirm before building (see section 5).

---

## 3. What changes: page by page

### 3.1 Home (new page for Admin and Receptionist)

There is no Home page today. The Admin lands on Summary and the Receptionist on Daily patients.

**Layout from the mockups:**
1. Header: "Home" with a subtitle ("Everyday work first…" for the Admin, "Your work for today, most urgent
   first." for the Receptionist).
2. **Your tasks (N):** a grid of task cards, most urgent first: red "Blocking gold" or "Needs fixing", then
   amber "Waiting for you" or "To do today", then blue "Needs a check" or "Waiting on someone else".
3. **Fix needed:** the red panel for the most urgent blocking task, with "What's wrong", "What to do", one-click
   fix buttons and More information.
4. The rest depends on the role (below).

**Where each task comes from.** All of these read existing data; nothing new is stored.

| Task | Role | Source |
|---|---|---|
| Duplicate patient blocking gold | Admin | `issues.build(...)` rows from `rows_to_review(run)` with rule `duplicate_patient_id`, when the run is RED |
| Approve CR-x from … | Admin | `approvals.requests("WHERE status='pending'")` filtered by `approvals.can_decide(r, me)` |
| Confirm a readmission | Admin | the readmission rows `rows_to_review` already passes to `readmission_check` |
| Flag needs review | Admin | `flags.all_flags()` where status is in `flags.UNRESOLVED` |
| Insurance form C-x was sent back | Receptionist | `coverage_cases.cases("WHERE status='returned' AND created_by=?")` |
| Enter today's roster | Receptionist | today's date is missing from `day_files.batch_date`. This reads the DB only and never scans folders |
| Request CR-x is waiting for an Admin | Receptionist | `approvals.requests("WHERE requested_by=? AND status='pending'")` |

Build these in a pure function `home_tasks(user, run)` that returns a list of
`(kind, label, title, button, target)`. It can then be unit-tested without Streamlit. Card buttons call
`st.switch_page` to the target page, with `st.session_state` keys to preselect the item (for example
`case_pick='C-103'` or `request_pick='CR-21'`).

**Admin Home, added parts:**
- **Fix panel for a duplicate** with "Keep the South row", "Keep the East row" and "They're different people:
  new ID". Today `duplicate_fixer(name, pid, key)` asks with an `st.radio('Keep', …)` and a save button.
  - Move its save into a function `keep_duplicate_row(date, pid, keep_index | 'new_id')`.
  - Call that from both the old radio and the new buttons, then render one button per duplicate row,
    labelled with the column that differs. Find that column by comparing the rows' `DAY_COLUMNS`.
  - It goes through `roster_change(...)`, so a past day becomes an approval request as the panel says.
  - More information uses the flag's rule, `first seen` and `open_for_text` from `flags.by_key()`, plus the
    last released run from `store.runs()`.
- **At a glance:** four `ui.stat` tiles with the same numbers as the Summary heroes:
  - Admissions in gold
  - In hospital on the date
  - Rows held back: `len(run['review']['held_rows'])`
  - Average stay

  Move that maths out of `page_summary` into a helper `summary_numbers(date, source)` so both pages use it.
  Add an "Open Summary" button.
- **Insurance changes summary:** pills counting `coverage_cases.cases()` by status: waiting for verification,
  sent back (with who it was sent back to), verified. Then a "Track status" button and the note "Only the
  Insurance Verifier records decisions".

**Receptionist Home, added parts:**
- **Fix panel for a returned case:**
  - The verifier's reason and notes, quoted, come from the last `decide` event in `coverage_cases.log(case_id)`.
  - "What to do" comes from the reason. For a date reason, run `date_problems(change, …)` to say which date
    would pass ("Nov 7 or later").
  - "Fix the form" opens Insurance changes on that case with `fix_case(case)`. "Correct the roster instead"
    opens Daily patients → View / edit a day on `changed_on`.
- **Your insurance changes:** the user's cases as rows (case, patient, old → new, pill, next step, Fix button),
  plus the step line "1 Submit a form → 2 Insurance Verifier reviews → 3 Verified" and "Submit a new form".
  Uses `coverage_cases.cases("WHERE created_by=?")` and `STATUS_LABEL`.
- **Your change requests:** one row per request with a **Withdraw** button on each pending row. Today it is a
  dataframe plus `st.selectbox('Withdraw a waiting request')`. Each row's button calls `approvals.withdraw(rid, me)`.

### 3.2 Approvals (Audit Reviewer mockup; Admin uses the same page)

| Now | Mockup |
|---|---|
| Intro paragraph about maker/checker | Subtitle "Check changes to past roster days before they are saved." and a task banner "1 request from an Admin is waiting for your approval." |
| Three subheaders on one page: waiting, your requests, all requests | **Tabs:** Waiting for you (count) · Decided · All requests |
| Card shows the summary and a full dataframe of removed and added rows | Card title "CR-20 · Change facility for P-1004 on Nov 3", "Asked by … · time", a pill, and a **compact diff table** (Patient · Field · Now (struck through, red background) · After approval (bold, green background)). The full rows and the "second person must approve" text go in More information |
| "Approve and save" primary, "Reject" default | **Green** "Approve and save", **red outline** "Reject", note "required if you reject" |
| – | "Recently decided" list (last few decided requests, with who decided and when) and a "See all requests" button |
| – | Read-only note at the bottom for the Auditor |

**How:**
- Add `approvals.field_diff(preview_df)`. It pairs each removed row with the added row for the same
  `patient_id` and returns `(patient, field, old, new)` for each column that differs. Rows that are only
  removed or only added show as "removed row" or "new row". Render it with `st.html` using the `.diff` grid CSS.
- The approve, reject and withdraw calls are not changed.
- "Decided" tab: `approvals.requests("WHERE status IN ('approved','rejected')")`. "All requests" is the current
  dataframe.
- "My requests" moves to its own page for the Receptionist (3.1) and stays on this page for the Admin.

### 3.3 Insurance changes (Verifier mockup; replaces "Coverage verification")

| Now | Mockup |
|---|---|
| Page called "Coverage verification" with an intro paragraph and 4 metrics | Called **Insurance changes**, subtitle "Submit a form, review it, and track its status, all in one place." |
| Waiting cases listed one under another, each with a full radio-based `verify_case` form | Task banner "2 coverage changes to verify. The oldest has waited 2 days." with a **Start with C-104** button |
| Form attaching is under Results & review → Coverage forms | **Workflow tabs:** `1 · Submit a form (reception)` · `2 · Review` · `3 · Track status`. A tab you can't use is greyed out |
| – | **List and details side by side:** case list on the left (oldest first, age pill, "Scanned form: check by hand" pill) and "Decided by you recently (3)"; the chosen case on the right |
| Decision `st.radio(DECISIONS)` | Three large **choice buttons** (Verify / Send back for correction / Can't verify, each with a hint), an optional note, and a button whose label follows the choice ("Record decision: Verify") |
| Matching checks run only when a form is submitted | **Automatic checks** with Pass or Fail on the case: patient, DOB and facility match; effective date is after the old coverage ended; first coverage change or not |
| Form opened from a download in the Coverage forms tab | "Open form F-204 (PDF)" button on the case |
| Notifications in the sidebar | The bell drop-down shown open: newest highlighted, "Mark all read", "See all" |

**How:**
- Tabs: `st.tabs(['1 · Submit a form', '2 · Review', '3 · Track status'])`. `st.tabs` can't disable a tab, so a
  tab the role can't use shows a short "Done by reception" caption instead of greying out.
  - Submit = `coverage_form_upload(run)`, moved here from Results & review (`forms.attach`).
  - Review = verify mode (`cases.verify`), or fix mode for returned cases (`cases.resubmit`).
  - Track = the "All cases" dataframe and `log_table(coverage_cases.log())`.
- Side by side: `st.columns([1, 2])`.
  - The left column has one `st.button` per case with the key `case_<id>`, styled as a `.case` card, and stores
    `st.session_state['case_pick']`. The chosen case gets the `.on` style.
  - Sort by `updated_at` ascending. Age = today minus `updated_at` in days.
- **"Scanned form: check by hand":** the stored form record doesn't say whether the PDF was filled in on the
  page or uploaded. Two options:
  - (a) Use the existing `note`. The gate stores `'Uploaded with the coverage change'` for uploads. This needs
    no schema change but is fragile.
  - (b) Add a `source VARCHAR` column (`'filled'` / `'uploaded'`) to the **app's** `coverage_forms` table with
    `ALTER TABLE … ADD COLUMN IF NOT EXISTS`. This table is the app's, not pipeline output. **Recommended: (b).**
- **Automatic checks:** a pure function `case_checks(case, form, roster_row)` that returns
  `[(passed, text)]`. It reuses `record_values` + `record_mismatches` (identity), `date_problems` (effective date
  vs old end) and `coverage_cases.change_count` (first change, or "⚠️ changed N times", which replaces today's
  `st.warning`). Render each with `ui.pill('ok'|'fix', 'Pass'|'Fail')`.
- **Decision choice:** `st.segmented_control('Your decision', DECISIONS, format_func=…)`, styled as cards
  with CSS. When a send-back option is chosen, show the existing `REASONS` selectbox and notes. The record
  button label is `f'Record decision: {choice}'`. It submits through the existing
  `coverage_cases.check_decision` / `decide` / `verified_and_rerun` path in `verify_case`. Only the widgets
  change.
- "Open form (PDF)": `st.download_button` with `coverage_forms.pdf(form_id)`, moved to the case header.
- "Decided by you recently": the last 3 `coverage_cases.log()` events where `actor=me` and the event is a
  decision, in an `st.expander`.

### 3.4 Pages that move with little change

| Page now | Becomes | Change |
|---|---|---|
| Summary | Summary (Admin) | New page header only. Shares `summary_numbers()` with Home |
| Daily patients | Daily patients | New page header only. Tabs unchanged |
| Gates & run | Technical tools → Gates & pipeline run (Admin) | Moved; Receptionist loses it |
| Results & review → Rows to review | **Rows to review** page | Own page. Run status block (`run_status`) shown at the top, made shorter: pill + one line, details in More information |
| Results & review → Audit trail | **Audit trail** page (Auditor; Admin under Technical tools) | Own page |
| Results & review → What changed | Inside Daily patients → View a day, or under Technical tools | Needs a decision (not in any mockup) |
| Results & review → Change report | **Coverage change report** page (Verifier); Admin under Summary or Technical tools | Own page |
| Results & review → Coverage forms | Insurance changes → 1 · Submit a form | Moved |
| Admin → Flags | Technical tools → Flags & history (Admin); **Flags & runs** (Auditor, read-only) | Own page; Auditor's page also gets Run history |
| Admin → Pipeline steps + File changes | Technical tools → Run logs & file changes | Two tabs on one page |
| Admin → Ingest log + Day history | Technical tools → Ingest log & day history | Two tabs on one page |
| Admin → Query DuckDB | Technical tools → Query the database | Own page |

---

## 4. Build order

Each step leaves the app working.

1. **Theme and `ui.py`.** Add `config.toml`, the CSS and the helper functions. Nothing moves yet.
2. **Menu.** Switch to `st.navigation` with the page list for each role (2.3), the new page header, and the bell
   and date popovers. Existing page functions go in unchanged and Results & review and Admin are split into
   their pages. Apply the `auth.ROLES` permission changes.
3. **Receptionist Home.** `home_tasks()`, task cards, the returned-case fix panel, "Your insurance changes",
   and the My requests page with a Withdraw button on each row.
4. **Insurance changes page.** Workflow tabs, case list and details, `case_checks()`, the decision choices, and
   the form `source` column.
5. **Approvals.** Tabs, `approvals.field_diff()`, the green and red buttons, Recently decided.
6. **Admin Home.** `keep_duplicate_row()`, the duplicate fix panel, At a glance via `summary_numbers()`, and the
   insurance summary.
7. **Tests.** Unit tests in `2_PROJECT/tests/` for:
   - `home_tasks`
   - `case_checks`
   - `field_diff`
   - `keep_duplicate_row`
   - the new `ROLES` (Admin can't verify, Receptionist has no Gates page)

   Then run each role in the app with the `run` skill and compare against the mockups.

---

## 5. Decisions made

1. **Admin loses verifying coverage**: yes. Only the Insurance Verifier has `cases.verify` and `forms.verify`.
2. **Receptionist keeps Gates & pipeline run**: they add patients every day, so they need to see that the
   pipeline runs.
3. **What changed**: under Daily patients → View / edit a day, for the chosen day. Both Receptionist and Admin
   (`changes.view`) can view a single day.
4. **Form source**: option (b), a `source` column (`'filled'` / `'uploaded'`) on the app's `coverage_forms` table.
   Older forms get one from their file name.
5. **Count badges**: a number in the menu text ("Approvals · 1").
6. **Mockup data**: the mockup names, regions and IDs are placeholders. The app keeps its own data.

Added on review:

- **Summary** shows actual counts instead of ratios: admission types and sex as numbers, with bar charts.
- **Changed rows are never shown twice.** Approvals and the day editor show an edited row once, with the old value
  struck through next to the new one, and a deleted row once. The day editor changes a value in place in its cell,
  and has a **delete** tick column to remove a row easily.
