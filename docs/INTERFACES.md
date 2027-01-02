# Module interfaces

This file is the contract between the foundation (dictionary, storage, intake) and the
modules built on top of it: the fee grid, the synthetic BC book, the test catalog and
runner, review, reporting and the desktop app. Modules talk only through these tables and Python entry
points.

## 1. Dictionary (11 reports + fee ledger + control totals)

Source: the "Reports & Columns" sheet of the A4A program workbook (the 11 reports of the
data request and their standard columns), with the programs' "Columns Used" giving each
column's procedure refs and scope (A4A, A4B, Both, None). It is compiled into
`src/bcfee/dictionary/data/dictionary.yaml` (generated, committed) by
`bcfee dictionary build --workbook <A4A.xlsx> --fraud <A4B.xlsx>`. Client header variants
and client file names are hand-kept in `dictionary/data/aliases.yaml`; the fee ledger (GL)
and the Bank's control totals (CT), which the programs use but the data request does not
list, are in `dictionary/data/extensions.yaml` (`origin: extension`).

| Fact | Value |
|---|---|
| Reports | 13: numbers 1 to 11, GL, CT |
| Column rows (standard) | 100 (+10 extension) |
| Unique standard column names | 73 |
| Business types | Text 45, Date 16, Code 16, Amount 13, Flag 7, Integer 3 |
| Required | Key 18, Y (Core) 27, N (Additional) 55 |

```python
from bcfee.dictionary import load_dictionary

d = load_dictionary()
d.reports                       # tuple[ReportSpec], numbers 1..11, GL, CT
d.report("4")                   # by number, standard name, slug or slugifiable name
r = d.report("portfolio")
r.slug, r.name, r.number        # "portfolio", "Portfolio file", "1"
r.name_variants                 # client file names used for detection
r.key_columns                   # ("report_month", "lan")
r.required_columns              # Key + Core columns
r.columns                       # tuple[ColumnSpec] in sheet order
r.arrow_schema()                # pyarrow schema of the Silver table (without lineage)
r.pydantic_model()              # Pydantic row model; Key columns required
c = r.column("product_type")
c.data_type, c.allowed_values   # DataType.CODE, ("MFI", "BMS", "BSS", "OTHER")
c.aliases, c.required, c.scope, c.procedure_refs, c.pii, c.format
d.alias_index                   # normalised alias -> standard name, all reports
```

**Report slugs** are the table names everywhere (`silver_<slug>`, folder names):
`portfolio, customer_master, disbursements, collections, loan_events, charges,
accounts_opened, cash_transactions, insurance, scheme_enrolments, complaints, fee_ledger,
control_totals`.

**Formats.** The sheet's "Format / allowed values" sets the type: `Date (...)` -> Date,
`Number ...` -> Amount, `Whole number` -> Integer, `Y / N` -> Flag, `Text: A / B` -> Code
(with allowed values when every value is a code), `Rate (percent)` -> Rate, anything else -> Text.

**Rules the builder enforces**: every alias maps to one standard column across all
reports, a standard name has one type everywhere, every report has a Key column and all 11
reports are present. Aliases are matched after normalisation: lower case, `%` -> `pct`,
every other non-alphanumeric run -> one space (`"Loan A/c No."` -> `"loan a c no"`).

Each alias also matches with its spaces left out (`AgreementNo` = `Agreement No`).

**Additional columns of the client's file** (`client_columns:` in `extensions.yaml`, `origin:
client`, `c.additional`) belong to a report of the 11 without being asked for: loaded when
received, never required or listed as missing, ignored by report detection, and a value that
cannot be read is left blank with a warning instead of rejecting the row. In that report the
heading belongs to the additional column even where another column lists it as an alias
(`Stage`, `Product Name` in the Portfolio); other reports are unchanged. **Suggestions**
(`suggestions:` in `aliases.yaml`, `c.hints`) are headings only ever suggested for a column,
such as `UCID` for `customer_id`.

**Gaps in a file do not stop the rest.** Rows with an unreadable value or a blank Key go to
`rejects_<report>` and the other rows are analysed. Without the PII key the personal columns are
left blank (`LoadRecord.blank_columns`); a rebuild with the key fills them. A Key column that no
heading resembles is left blank too; one that a heading may be waits for confirmation
(`needs_mapping`). Test directives: `-- requires: a, b|c` (reports needed; `|` = any of),
`-- partial: d` (reports only a part of the test reads: it runs without them and its message says
so) and `-- needs: portfolio.asset_class` (without the column, or when it has no value, the test is *Not run* rather than
clean). `-- months: 2`: not run until that many monthly Portfolio files are loaded. Confirming headings that are already matched is recorded without a rebuild.

**Categories** (`bcfee.categories`). The client's values of a Code column are mapped to the
standard ones by the auditor (`categories: {"cash_transactions.transaction_status": {"TXN OK":
"SUCCESS"}}` in `settings.yaml`) and applied in the `silver_<report>` views. Where the Portfolio
has no `product_type`, `asset_class` or `book_status`, they are read from `business_vertical`,
`npa_category` and `product_category_new` (`SOURCES`) once mapped. Unmapped loans stay blank: the
fee views show a blank product as `NOT MAPPED` and give it no fee. Loans whose `book_status` is
not `LIVE` are left out of the Standard AUM and the GNPA. `POST /settings` never changes the
categories; `run.json` keeps those a run used, and `categories_changed` (overview runs, checks)
says that they are different now.

## 2. Data types

| Business type | Silver type | Accepted raw forms |
|---|---|---|
| Amount | `DECIMAL(18,2)` | `1,00,000.50`, `(500)` = -500, `-500`, `₹ 5,000`, `Rs. 75`, `INR 10`, `1,500 Cr` = -1500, `1500Dr` = 1500, `1.5E+07` |
| Rate | `DECIMAL(9,4)` | `12.5`, `12.5%`. Stored as percent. A warning is logged if most values are under 1 |
| Integer | `INTEGER` (`BIGINT` for `*_count`) | `12`, `1,200`, `12.0`. `12.5` is rejected |
| Date | `DATE` (`TIMESTAMP` for `*_timestamp`) | One format detected per column (day-first wins ties; only years 1900-2100 count, so `01-Jul-26` is `%d-%b-%y`); same field order with other separators; a time of day on a `DATE` column is dropped (`01-Jul-2026 10:34:08`); ISO; Excel serials. Years outside 1900-2100 rejected |
| Flag | `BOOLEAN` | Y/N, Yes/No, 1/0, True/False, T/F |
| Code | `VARCHAR` | Upper-cased, trimmed, inner spaces collapsed |
| Text | `VARCHAR` | Trimmed, Unicode NFC |

Blank, `-`, `--`, `NA`, `N/A`, `N.A.`, `NULL`, `NONE`, `NIL`, `#N/A` mean missing for every
type. A `Cr` suffix or brackets mark a credit and give a negative amount (`-500 Cr`,
`(500) Cr` and `(500)` are all -500); a `Dr` suffix is a debit and keeps the sign.

**PII columns** (`customer_name`, `employee_name`) are `VARCHAR` tokens in Silver:
`"T" + hex(HMAC-SHA256(engagement_key, normalised_value))[:20]` (upper case, single
spaces). The same value gives the same token in every report. KYC, mobile and bank account
numbers arrive masked by the Bank (`*_masked`) and are kept as received, so the shared-KYC
and shared-mobile tests can match on them. Use `bcfee.intake.make_token(key, value)` in tests to compute
expected tokens. The key comes from `BCFEE_PII_KEY`.

## 3. Engagement folder and layers

```
<engagement>/
  landing/<report>/as_on_date=YYYY-MM-DD/<sha12>_<original name>   read-only copy
  bronze/<report>/as_on_date=YYYY-MM-DD/part-<load_id>.parquet     all VARCHAR, client headers
  silver/<report>/as_on_date=YYYY-MM-DD/part-<load_id>[.vN].parquet standard names, typed
  silver/_rejects/<report>/as_on_date=YYYY-MM-DD/part-<load_id>[.vN].parquet
  results/run_id=<uuid>/exceptions.parquet, check_runs.parquet, run.json   (check engine)
  review/dispositions/part-<stamp>-<id>.parquet                    auditor decisions, append-only
  exports/run_id=<first 8 of uuid>/Analytics_Workbook_<stamp>.xlsx  analytics workbook
  exports/run_id=<first 8 of uuid>/Analytics_Workbook_<stamp>_csv/  full exception lists (CSV)
  exports/run_id=<first 8 of uuid>/summary_<stamp>.pdf             PDF summary
  cache/v_*-<fingerprint>.parquet     loan and tranche views of a large book (500,000+ rows), safe to delete;
  cache/profile-<report>-<fingerprint>.json  the data profile of a loaded file, safe to delete
                                     made at the end of a load (`checks.sql.prepare`)
  settings.yaml                                                    client, FY, threshold, sign-off
  mappings/<report>.yaml                                           header mapping, auditor-edited
  manifest.json                                                    every load
  catalog.duckdb                                                   views; safe to delete
```

`as_on_date=` in the path is the date the file was drawn up to (for the FY files, the
period end), also stored in each row as `_tape_date`. It is a folder label, not a Hive
partition column. Monthly reports carry their own `report_month`.

Parquet: zstd level 3, row groups of 1,000,000 rows, written once
(`bcfee.storage.write_query` refuses to overwrite).

### Lineage columns (every Bronze and Silver row)

| Column | Type | Meaning |
|---|---|---|
| `_load_id` | VARCHAR | manifest load |
| `_source_file` | VARCHAR | original file name |
| `_source_hash` | VARCHAR | SHA-256 of the original file |
| `_sheet` | VARCHAR | worksheet, XLSX only |
| `_row_no` | BIGINT | physical row/line number in the source file |
| `_tape_date` | DATE | as-on date of the load |
| `_loaded_at` | TIMESTAMP | UTC load time |

### Silver

One table per report. Columns are exactly the report's standard columns in sheet order, with
the physical types above, followed by the lineage columns. Columns the client file lacked
are present and NULL. Rows reconcile: `rows_bronze = rows_silver + rows_rejected`.

A row is rejected (raw values kept in `rejects_<report>` with a `_reasons VARCHAR[]`) when a
present value does not parse, a Key column is blank, or a Key holds a footer such as
`Grand Total`. **Duplicate keys are not rejected**; they stay in Silver for DCI-02 and are
counted in the manifest. A Code outside its allowed values is kept (DCI-03 reports it).

### Catalog views (`bcfee.storage.open_catalog(engagement)`)

| View | Contents |
|---|---|
| `silver_<slug>` | All current loads, typed. Exists for all 13 reports; empty when not received |
| `bronze_<slug>` | Current loads as received (only when received) |
| `rejects_<slug>` | Rejected rows (only when any) |
| `loads` | The manifest: `load_id, report, as_on_date, source_name, sha256, status, rows_bronze, rows_silver, rows_rejected, duplicate_keys, missing_required, control_totals, loaded_at, is_current` |
| `exceptions`, `check_runs` | Union of all Results files (only when any) |

Test readiness should use `loads` (is the report received? are its required columns
present?) rather than counting rows in an empty view.

Layer folders are named `as_on_date=<date>`. Every `read_parquet` over a layer passes
`hive_partitioning=false`; otherwise DuckDB reads the folder name as a column and overwrites
a raw Bronze header of that name.

## 4. Intake

```python
from bcfee.intake import ingest_file, restandardise
rec = ingest_file(engagement, "01_Portfolio_file.csv", date(2027, 3, 31),
                  report=None,        # detected from file name, then headers
                  sheet=None, header_row=None, pii_key=key, force=False)
rec.status            # "silver" | "needs_mapping"
rec.mapping           # per header: source, standard, method, score
rec = restandardise(engagement, rec.load_id, pii_key=key)  # after editing mappings/<report>.yaml
```

- Formats: CSV/TXT/TSV (delimiter sniffed, UTF-8 or Latin-1), XLSX/XLSM. Fixed-width and
  `.xls` are not supported yet.
- Header row: the row among the first 30 with the most known aliases (title rows above it
  are skipped).
- Report detection: file name against report names, numbers' names and the client file
  names in `aliases.yaml` (longest match), else Jaccard overlap of headers with each
  report's columns.
- Header mapping: `files.<as-on date>` (mapping file, what was confirmed for that file) >
  `confirmed` (the report's, where later files start from) > `exact` (this report's names/aliases) >
  `other_report` (recorded, not loaded) > `fuzzy` (suggestion, not loaded until confirmed)
  > `unmapped`. Two headers on one column -> `conflict`, neither loaded.
- If a Key column is not mapped, the load stops at Bronze with status `needs_mapping`.
- Same bytes, same report, same as-on date: returns the existing load. A different file for
  the same report and date supersedes the earlier one. Same bytes under another date: refused
  (rows would count twice); with `force` the load moves to the new date.
- Portfolio and Customer master (`storage.files.SNAPSHOTS`): refused, before any copy is made,
  when the rows sampled from the file are all of one month and it is not the as-on date's.
- **Months in a file.** `from_month` (a day of the first month; the last is that of the as-on
  date) is what the auditor chose on Load data: the as-on month itself for *One month in the
  file*, an earlier one for *Several months in the file*. With it, every report is checked: no
  sampled row in those months, or a Portfolio / Customer master file of several months loaded as
  one, is refused; rows outside, and months without rows, are `months in the file: ...` warnings.
  Each row belongs to the month of its own date (`storage.files.month_column`);
  `LoadRecord.months` holds the rows per month end for every report. Loading the same file again
  with another choice only records it. `files.clashes` also finds two files of one register
  (`files.REGISTERS`) covering a month, leaving out months below 5% of a file's rows.
- `LoadRecord.included`: whether tests, screens and outputs use the load.
  `Manifest.current_loads()` = the loads in use; `kept_loads()` = also those left out.
- Disk space (`storage.files`): files are written once and never changed. Earlier Silver
  versions of a rebuilt load are deleted after the rebuild; files of replaced loads only when
  the auditor asks (`free_space`). Manifest records always stay (`removed_at`).

## 5. Results contract (check engine)

`bcfee.schemas.EXCEPTIONS_SCHEMA` (one row per exception):
`run_id, check_ref, entity_type, entity_id, severity, amount_at_risk DECIMAL(18,2),
expected, actual, difference DECIMAL(18,2), details (JSON text), as_on_date,
source_report, source_load_id, source_row_no, status, reviewer, comment`.

A test that finds more than 10 lakh exceptions (`engine.LIST_ROWS`) lists the most severe and
largest 10 lakh; `exception_count` and `amount_at_risk` of its run row cover all of them and
its message says so.

`bcfee.schemas.CHECK_RUNS_SCHEMA` (one row per test per run):
`run_id, check_ref, status, population_count, exception_count, amount_at_risk, parameters
(JSON text), started_at, runtime_seconds, code_version, message`.

`Severity`: High, Medium, Low. `CheckStatus`: Not started; Not run, data not received;
Run, no exceptions; Run, exceptions to review; Reviewed; Run failed.

Write them to `engagement.results_dir(run_id)/exceptions.parquet` and `check_runs.parquet`.
`bcfee.schemas.ddl(name, schema)` gives the DuckDB `CREATE TABLE`.

`run.json` beside them is the run manifest: `run_id, engagement, created_at, period_start,
period_end, as_on_date, sheets, refs, code_version` and `loads` (every current Silver load
the run read: `load_id, report, as_on_date, source_name, sha256, rows_silver,
rows_rejected`). Working papers print it so every number traces to a client file.

**Dispositions** (`bcfee.review`). Results files never change, so the status, reviewer and
comment columns of `exceptions.parquet` stay NULL; decisions go to
`review/dispositions/*.parquet` (`bcfee.schemas.DISPOSITIONS_SCHEMA`: `check_ref, entity_id,
status, reviewer, comment, run_id, decided_at`). `Disposition`: Open; Explained, no
misstatement; Misstatement; Control deficiency; Follow up with client. The latest row per
`(check_ref, entity_id)` wins and applies to every run that flags that entity.
`review.record(e, [(ref, entity_id), ...], status, reviewer, comment, run_id)` and
`review.latest(e)`.

**Reading a run back** (`bcfee.reporting`): `list_runs(e)`, `load_run(e, run_id=None)`
(newest by default; exceptions with dispositions applied, no decision = Open) and
`check_table(run)` (one row per test in program order with the program's columns: code,
type, fee tests, risk, subheader, procedure, reports, columns used, assertions, core;
the run status, population, exceptions by severity, open items, amount at risk,
`sample_size` (0; all of 1 to 25; 25 of 26 to 250; 40 above) and a draft
`conclusion`; status becomes *Reviewed* when no exception of the test is Open).
`by_type(run)` and `by_fee(run, con=None)` (`bcfee.reporting.summary`) give one row per
Type of Analytics and per fee stream F1 to F9 (with a catalog connection, also the
recomputed fee, the booked fee and the difference). Status is *Done* when every test in
scope ran and nothing is Open.

`write_working_papers(e, run_id=None, out=None, max_rows=None)` writes the analytics
workbook in the Loans Analytics layout and house style, `Analytics_Workbook_<stamp>.xlsx`,
with the sibling folder `Analytics_Workbook_<stamp>_csv/` holding every exception list in
full (`exception_register.csv`, `lan_wise_exceptions.csv` (CSV only, no sheet), `bc_fee_computation.csv` (every Portfolio row counted, exact repeated rows described, counted and
valued per tranche), `bc_fee_each_loan_once.csv` (their extra copies left out), one `<report slug>.csv` per client
report with exceptions). Sheets: How to use (with the run and settings), Summary (headline
numbers, by type and by fee, by branch and product), MIS and Charts (15 charts, each
beside its data), Basic Analytics and Fraud Risk Analytics in the programs' 15 columns (Analytics Code ...
Team Conclusion) followed by severity counts, open items, amount at risk, links to the
exceptions (sheet and CSV), parameters and sign-off, Exception register, LAN-wise exceptions
BC fee schedule (by stream over the review period and by month), Input reports (the
Master Reco layout by month and quarter, `bcfee.reporting.reco`, variances above
`workbook.tolerable_deviation_pct` in orange), High-risk samples and High-risk customers
(`insights.pick_samples`: one per test with exceptions except DCI/CRC, then by risk score
across branches; counts `workbook.risk_samples` / `risk_customers`), BC fee
computation (per tranche and month, with Excel formulas for the average, 90+ DPD % and fees), Control
totals, Data profile, Review and sign-off, Configuration (engagement values, review period, holidays, team and every test parameter with its default, client value and value used), and
Exception files (an index of the exception CSVs, below). A sheet is capped at `max_rows` (default 1,000,000); the CSV holds every
row. The Exception register sheet stops at `REGISTER_ROWS` (1,00,000): above that it shows the most
severe and largest of each test. The analyses behind the sheets are in `bcfee.reporting.insights`. Exports are never
overwritten.
`write_summary_pdf(e, run_id=None, out=None)` (extra `pdf`, ReportLab) writes the PDF: run
facts, headline figures, fee recomputed vs booked by stream, results by type, top tests by
amount at risk, tests not run, portfolio by product and the files read.
`bcfee demo <engagement>` generates a synthetic book next to the engagement, loads it, runs
A4A and A4B and writes both exports.

## 5a. Test engine (`bcfee.checks`)

```python
from bcfee.checks import run_checks
s = run_checks(engagement, refs=None, sheets=("a4a", "a4b"),
               period_start=None, period_end=None,          # default: first / last month loaded
               params={"ATC-05": {"min_items": 3}})         # per-test overrides
s.results["ATC-01"].status, s.flagged("ATC-01"), s.results_dir
```

CLI: `bcfee check list [--sheet a4a]`, `bcfee check run <engagement> [--refs A,B]
[--sheet a4b] [--period-start D] [--period-end D]`. `bcfee catalog build --workbook
<A4A.xlsx> --fraud <A4B.xlsx>` refreshes the program fields of every spec (code, type, fee
tests, risk, subheader, procedure, reports, columns used, assertions, core) and keeps the
rest (`impl`, `builds_on`, `params`).

- **Catalog.** Specs are `checks/<sheet>/*.yaml` (override the folder with
  `BCFEE_CHECKS_DIR`). The implementation is the spec's `impl.file`, next to it: a `.sql`
  file, or a `.py` module with `run(ctx)` returning a SQL string, an Arrow table or a
  DataFrame. Python modules may set `REQUIRES`, `POPULATION`, `PARAMS` and `SEVERITY`.
- **SQL header directives:** `-- requires: portfolio, fee_ledger` (report slugs; else the
  spec's reports), `-- population: <SQL returning one count>`, `-- param name = <yaml value>`
  (implementation default), `-- severity high = <SQL condition>`.
- **Parameters:** implementation defaults, then non-null spec defaults, then run
  overrides. `{{name}}` in SQL becomes a literal of a parameter, of the engagement settings
  (`threshold`, `fy_start`, `fy_end`, `holidays`; `bcfee.settings`, edited on Start) or of
  `period_start`, `period_end`, `as_on_date`. An unknown name is an error.
- **Fee grid** (`bcfee.feegrid`, `fee_grid.yaml`): the BC fee structure as macros:
  `base_rate_pct(product)`, `perf_fee_pct(ratio)` / `perf_slab`, `coll_fee_pct(dpd, who)`,
  `dpd_bucket_of`, `account_fee(type, amount)`, `txn_fee(amount)`, `insurance_fee(type)`,
  `scheme_fee(type, date)`, `clawback_pct(pct)` / `clawback_slab`, `charges_share_pct()`,
  `free_look_days()`.
- **Helper views and macros** (installed per run, `bcfee.checks.sql`): `v_portfolio`
  (`month`, `is_live`, `is_standard`), `v_months(month, prev_month)`, `v_customer` / `v_customer_m`,
  `v_loan`, `v_last` (each loan's latest month), `v_disb` (register joined to the portfolio, `tranche`,
  `fee_product` = the Portfolio file's product, else the register's), `v_coll` (`month`,
  `is_reversed`), `v_events`, `v_complaints` (`quarter`), `v_std_aum` (average Standard AUM
  by product and month), `v_tranche` (per month and tranche = `product_type`, `branch_code`,
  disbursement month `tranche`, `tranche_id` = branch|YYYYMM: disbursed, opening / closing /
  average Standard POS, GNPA and written-off POS, `pos_90`, `dpd90_pct` = pos_90 /
  disbursed, slab, `perf_pct`, `base_pct`, `days`), `v_fee_tranche` (`base_fee`, `perf_fee`,
  `total_fee` per tranche = avg_std x rate x days / 365),
  `v_complaint_rate`, `v_fee_recomputed` (fee_month, fee_code, recomputed_fee for F1 to
  F9), `v_fee_booked` (non-estimate ledger entries), `v_fee_compare` (difference = booked -
  recomputed), `v_run_exceptions` (exceptions of tests already run in this run, for
  `builds_on` tests); macros `days(a, b)`, `mdiff(a, b)`, `month_end(d)`, `q_start(d)`,
  `yn(x)`.
- **Output columns:** `entity_id` (required), `entity_type`, `severity`, `amount_at_risk`,
  `expected`, `actual`, `difference`, `as_on_date`, `source_report`, `source_load_id`,
  `source_row_no`. Any other column goes into `details` (JSON), including `reason`.
  Severity comes from the output column, else the severity rules, else Medium.
- **Statuses:** no implementation file = Not started; a required report not received, or
  `bcfee.checks.raw.DataNotAvailable` raised = Not run, data not received; an error = Run
  failed (the message is stored and the run continues).
- **Order:** `builds_on` (topological); `ALL` runs after everything else.
- **PII:** Silver holds tokens. A check that must test the raw value (PAN format, age from
  birth date, name matches) builds a query with `bcfee.checks.raw.bronze_sql(ctx, report,
  columns, keys)`. The raw value is used inside that query only; outputs carry keys and
  derived values, never the PII.
- **Results** are written once per run to `results/run_id=<uuid>/` (section 5).
- **Golden scoring:** `bcfee.synthetic.generate(Config(n_loans, seed, plant), out)` writes
  a synthetic BC book (11 reports, fee ledger, control totals; 1,000+ loans when planted)
  with `truth/anomalies.csv` (99 planted cases) and `truth/touched.csv`;
  `bcfee.checks.golden.ingest_synthetic(synth_dir, engagement, key)` loads it and
  `score_run(results_dir, truth_dir)` gives found, missed and unexplained exceptions per
  test. `tests/test_checks_golden.py` requires every planted case found and a quiet clean
  book.

## 5b. Dashboards (removed)

The Streamlit dashboards were removed in December 2026; the desktop app (5c) is the only UI.
The workflow functions it used stay in `bcfee.workflow` (`default_workspace`,
`list_engagements`, `create_engagement`, `key_bytes`, `key_status` / `check_pii_key`,
`ingest_uploads` / `folder_files` / `ingest_paths`, `confirm_mappings`, `list_exports`,
`run_demo`), and the dashboard queries in `bcfee.reporting.portfolio` (Silver only, so PII
stays tokenised).

## 5a-bis. Engagement settings (`bcfee.settings`)

`<engagement>/settings.yaml`, rewritten on save (the data layers stay immutable). Top level:
the engagement values `client`, `period`, `fy_start`, `fy_end`, `threshold` (rupees),
`prepared_by`, `reviewed_by`, `holidays` (ISO dates); then `review: {period_start,
period_end}` (blank = the financial year), `params: {"<ref>:<name>": value}` (per test; blank
keeps the SQL's `-- param` default) and `team: {firm, frn, partner, preparer, reviewer}`.

* `load_settings(e)` / `save_settings(e, doc)` - the whole document, validated (dates, FY
  order, threshold a non-negative number, review period order); unknown keys are dropped.
* `read(e)` / `write(e, values)` - the flat engagement values only; `write` keeps the rest.
* `sql_params(e)` - `threshold`, `fy_start`, `fy_end`, `holidays` for the SQL placeholders.
* `parameter_catalog(catalog)` - one row per test and parameter: `key`, `name`, `label`,
  `unit_label`, `default`, `ref`, `title`, `section` (the type of analytics), `sheet`.
* `check_params(e, catalog)` - `{ref: {name: value}}` overrides for `run_checks(params=)`.

`bcfee.config_io` exports these settings and the confirmed column mappings (never data) to
`exports/config/BCFee_config_<e>_<stamp>.json` (`format: bcfee-config`) and imports them.

Display names: the app, the workbook and the PDF call the A4A program **Basic Analytics**
and the A4B program **Fraud Risk Analytics** (`bcfee.reporting.PROGRAM_NAMES`); `a4a` / `a4b`
stay as the catalog and API identifiers. Screen 9 is **MIS and Charts**.

## 5c. Desktop app (`python -m bcfee desktop [--workspace <dir>] [--port 8512] [--window]`)

React screens in `desktop/` (Vite, built to `desktop/dist`; Electron shell in
`desktop/electron/`) served by `bcfee.api`, a standard-library HTTP server on `127.0.0.1`
with a JSON API over `bcfee.workflow`, `run_checks`, `bcfee.review`, `bcfee.signoff` and
`bcfee.reporting`. It is the Loans Analytics desktop app with the BC programs; the default
port is 8512 (Loans Analytics: 8502) so both run side by side. `--window` opens an Edge or
Chrome app window and stops the engine when it closes (`bcfee.window`), never while a window
is open.

* Security, request limits, jobs and the token: as in Loans Analytics (see
  `docs/SECURITY.md`). Headers: `X-Bcfee-Token` (every `/api/` call), `X-Bcfee-Key` (the PII
  key, on calls that load or rebuild data; never stored). Token file:
  `%LOCALAPPDATA%\Lekha\bcfee-desktop-<port>.token`.
* Calls (`<e>` is the engagement folder name): `GET /api/state` (`catalog.a4a`,
  `catalog.a4b`), `POST /api/workspace`, `POST /api/engagements`, `POST /api/demo` (job;
  `{name, loans}`, 1,000 to 20,000), `GET /api/jobs/<id>`, `GET /api/folder?path=&recursive=`,
  `GET /api/e/<e>` (overview and step status), `GET /api/e/<e>/loads`,
  `POST /api/e/<e>/upload?file=&tape=&report=&sheet=&header_row=&force=` (raw body; `tape` is
  the as-on date), `POST /api/e/<e>/load-folder`, `GET|POST /api/e/<e>/mapping`
  (reports with a file still to confirm first, newest first; each report's `files` are its
  loads, newest first, each with its own `headers`, `samples`, `checked_at`, `rebuild` (its
  columns changed since it was built), `no_key` and `previous` (`{file, tape, new, gone}`
  headings against the file loaded before it); a header's method is `carried` when its column
  was chosen for another file and is still to confirm for this one. POST `{report, updates,
  load_id, confirm, force, rebuild, background}`: the choices are for the file `load_id`,
  `confirm` confirms its other headings as filled in, `force` rebuilds it although nothing
  changed; without `load_id` the choices go to every file of the report. `background` makes it
  a load task with its percentage), `GET|POST /api/e/<e>/categories` (the values of
  `disbursements.product_type` carry `also`: what the Portfolio file calls the same loans; one entry per
  category column: `{key, heading, options, values: [{value, rows, standard, likely}], todo}`;
  POST `{maps: {"portfolio.asset_class": {"SUB": "NPA"}}}`),
  `GET /api/e/<e>/readiness`, `GET|POST /api/e/<e>/runs` (POST `{sheets: [a4a, a4b],
  period_start, period_end, load_ids}` starts a job; `load_ids` = the files to use from now
  on, 409 when two of them hold the same data; `run.json` keeps `loads` and `left_out`),
  `GET /api/e/<e>/files` (`{files, clashes, replaced, unused}`: the files to choose from, and
  the bytes nothing uses), `POST /api/e/<e>/free-space` (deletes the files of replaced loads), `GET /api/e/<e>/runs/<id>/checks`,
  `.../exceptions?check=&severity=&status=&q=&limit=`, `POST /api/e/<e>/dispositions`,
  `GET|POST /api/e/<e>/exports` (POST `{kind: xlsx|pdf, run_id, background}`; `background`
  makes it a task `Write outputs` with `percent` and `stage`; the seconds of each step go to
  the audit trail), `GET /api/e/<e>/exports/file?path=`,
  `POST /api/e/<e>/exports/open`, `GET|POST /api/e/<e>/settings`,
  `POST /api/e/<e>/config/export|import`, `GET /api/e/<e>/sources`, `POST /api/e/<e>/find`,
  `GET|POST /api/e/<e>/sql`, `GET /api/system`, `POST /api/system/limits|clear`,
  `GET /api/ping`, `GET /api/e/<e>/review?run=`, `POST /api/e/<e>/review/sign|notes`.
* `GET /api/e/<e>/moves` - the Month on month tab and sheet: `{months, tables: [{key, title, note,
  cols: [[heading, kind]], rows}]}` (kind: text, month, int, amount, num).
* BC pages: `GET /api/e/<e>/portfolio` - `{months, latest_month, kpis: {recomputed, booked,
  difference, difference_pct, pos, std_aum, loans, npa_pct}, fees (by stream), fee_months
  (by month and stream), aum, products, dpd (latest month), dpd_all, npa, coll90,
  complaints, by_type}`; `GET /api/e/<e>/lan/<lan>` - `{profile (register), history
  (portfolio months), receipts}`; `GET /api/e/<e>/schedules?run=` - `{run_id, period_start,
  period_end, threshold, by_fee (F1 to F9 with tests and recomputed / booked /
  difference), by_type}` over the review period (default the financial year);
  `GET /api/e/<e>/review` also gives the `threshold`; `GET /api/e/<e>/fee-tranches?month=&q=&limit=500&version=every|once` -
  `{months, month (default latest), rows (bcfee.reporting.portfolio.TRANCHE_COLUMNS; the first
  `limit` matching `q` on product, branch or month), count, matching, totals (all tranches),
  columns: [{key, label}], version, fees: {every, once}, duplicates: {loans, rows, pos}}`, the BC
  fee computation by tranche. `once` counts each loan once: the extra copies of rows repeated
  exactly (view `v_extra`; every client column equal in the same month) are left out.

## 6. Synthetic data

`bcfee.synthetic` (standard library only) simulates 20 branches in 4 states, MFI / BMS / BSS
/ OTHER loans from March 2026 to March 2027 (good, late and defaulting borrowers, cures,
partial recoveries over 90 DPD, write-offs, Bank-agency collections), customers,
liabilities, insurance, schemes and complaints, then books the fee ledger from the
recomputed fee (monthly estimates, invoices and the F9 clawback). `synthetic_plants.py`
plants one or more cases for every test and records them in `truth/`. Files use the
standard column names as headers and the programs' file names
(`01_Portfolio_file.csv` ... `11_Complaints_registers.csv`, `GL_Fee_ledger.csv`,
`CT_Bank_control_totals.csv`).

## Open questions

1. The fee grid's assumptions (performance fee nil at 5%+, the Bank-agency 10% replacing the
   slab rate, F9 on the quarter's fees, F7 rate per product) follow the A4A program; agree
   them to the signed BC agreement before relying on the fee recompute.
2. The threshold (default ₹1,00,000) is an engagement setting; the partner approves it.

### Changes of 18 Dec 2026

* Settings: `workbook: {password, risk_samples, risk_customers, tolerable_deviation_pct}`.
  With a password every sheet is protected; only `_FILL_INPUT` (yellow) cells are unlocked.
  Every sheet's header block starts with `Audit firm` (`team.firm` · FRN); `HEADER_ROWS` = 9.
* The run's default period is the settings' financial year up to its latest tape; the
  workbook and PDF show that period (`period_text`) and times in IST (`bcfee.timeutil`).
* Engine: a test whose spec `columns:` were not received still runs; `message` names them
  (`missing_columns`).
* API (5c): `POST /api/engagements {name, firm?, frn?, client?}`; `POST /api/pick-folder
  {initial}` -> `{path|null}` (the PC's own folder dialog; 501 where there is none);
  `GET /api/folder` also returns `preview: [{file, report, method, score, candidates}]`
  (`workflow.preview_files`); `POST /api/e/<e>/load-folder` takes `reports: {file: slug}`.

### Changes of 18 Dec 2026 (outputs, phase 1)

* Exception files (`bcfee.reporting.exception_files.write_files`) replace the per-report
  CSVs and `Exc - <report>` sheets. CSV names are cut so that no path passes 218 characters
  (Excel's limit; `results.fit`). In the `_csv` folder:
  `1 By report/<report> - tests on this report only.csv` (tests whose only report is that
  one and whose exceptions are its records, with a `Test details` column);
  `2 By test/<code> <title>.csv` (every other test; the linked record's columns when all
  its exceptions sit in one report, else the LAN profile);
  `3 Duplicates/DCI-02 Duplicates - <report>.csv` (with `Duplicate type` and `Times in the file`; the Portfolio's also with the duplicate's
  description, its extra rows and their closing POS);
  `4 Reconciliations/CRC-01.<n> <report> <key> not in the <target>.csv`.
  Every row: the exception columns, then Account number / LAN, `Period date (<column>)`,
  Customer name (from the Customer Master as received), Customer ID, Branch, Product,
  Agent, the report's other non-PII columns, Source file, Source row. Cash transactions
  take customer and branch from Accounts opened.
* `insights.control_totals(con)`: one row per report and month, the report's main amount
  (`insights.CT_PARTS`, as DCI-01) and records, against report CT, with differences. The
  Control totals sheet shows it with a yellow "Team: agreed to / explanation" column.
* Input reports (user's answers, 18 Dec): POS rows are Standard POS (0 to 90 DPD, not
  written off), as the fee grid; Average = (Opening + Closing) / 2; a quarter adds its
  three months; `workbook.tolerable_deviation_pct` defaults to 0 (any variance is marked).

### Changes of 29 Dec 2026

* API (5c): `POST /api/pick-files {initial}` -> `{files: [{path, name, size}]}` (the PC's own
  file dialog; 501 where there is none) and `POST /api/e/<e>/load-paths {paths, tape, report?,
  sheet?, header_row?, force?, from_month?}` (`from_month` also on `/upload` and `/load-folder`): the engine reads the chosen files from disk. The app window
  sends a file's bytes (`/upload`) only for dropped files, as it cannot read very large ones.
* Loads in the background: `/upload?background=1`, `/load-paths` and `/load-folder` with
  `background: true` return a task at once (`state` queued | running | done | failed,
  `percent`, `stage`, `seconds`, `files`, `current`; `result` = the outcomes). Loads run one
  after another (the last 40% of the percentage is the fee tables, made one by one; skipped while
  headings wait for confirmation, as confirming rebuilds them); `GET /api/e/<e>/load-tasks` lists the engagement's loads since the app
  started. Closing the window during a load finishes it, then stops the engine.
* `ingest_file(on_progress=fn(fraction, stage))`; stages in `bcfee.intake.progress`.
* Large files with irregular rows are streamed row by row (`readers._row_stream`), not held
  in memory; the load warns how many rows do not match the header's number of values.
