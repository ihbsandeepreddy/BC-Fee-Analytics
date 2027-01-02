# Lekhāparīkṣā · BC Fee Analytics

Local-first analytics for auditing the fees a bank pays its **business correspondent (BC)**.
Built for the statutory audit of Bharat Financial Inclusion Limited (IndusInd Bank's BC
subsidiary), FY 2026-27, on the engine of Lekhāparīkṣā loans analytics.

It loads the 11 reports of the data request, the fee ledger and the Bank's control totals,
recomputes the BC fee under the fee grid (F1 to F9), runs the **Basic Analytics program (119
tests)** and the **Fraud Risk Analytics program (36 tests)**, and writes working papers in the
programs' own columns. Everything stays on the auditor's computer.

| | |
|---|---|
| Data | 11 reports (portfolio, customer master, disbursements, collections, write-offs, charges, accounts, cash transactions, insurance, schemes, complaints) + fee ledger + control totals |
| Fee grid | F1 MFI & BMS AUM fee · F2 90+DPD collection fee · F3 BSS AUM fee · F4 share of LPF & charges · F5 liabilities · F6 insurance · F7 other loan products · F8 government schemes · F9 complaint clawback |
| Basic Analytics (119) | DCI data integrity · CRC cross-report · DTL dates · ATC amounts & terms · RFR roll-forward · INT interest · NPA · COL collections · DBR borrower red flags · CTT cut-off & trend |
| Fraud Risk Analytics (36) | FBF BC fee fraud (13) · FSB BC fraud to support the Bank (11) · FEF employee fraud (12) |
| Engine | DuckDB over Parquet (zstd), Landing → Bronze → Silver, files written once; every number traces to a client file and its SHA-256 |
| Outputs | The analytics workbook, as in Loans Analytics (How to use, Summary, MIS and Charts, Month on month, Basic Analytics / Fraud Risk Analytics in the 15-column format, Exception register, BC fee schedule, BC fee computation, Input reports, High-risk samples, High-risk customers, Control totals, Data profile, Review and sign-off, Configuration) with every exception list in full as CSV files beside it, and a PDF summary |

## Start

The app is the Lekhāparīkṣā desktop app (React + Electron screens over a local Python
engine), the same as Loans Analytics, with the BC fee programs.

**Windows package** (no Python or Node.js needed): extract `BCFee-<version>-windows-x64.zip`
(built by the *Desktop app and Windows package* workflow), run **Install BC Fee
Analytics.cmd**, then use the **BC Fee Analytics** icon. See `docs/USER_GUIDE.md`.

**From this repository** (Python 3.11 or later and Node.js LTS):

```sh
python -m venv .venv
.venv/bin/pip install -e ".[desktop,pdf]"   # Windows: .venv\Scripts\pip install -e ".[desktop,pdf]"
./start-bcfee-desktop.sh                     # Windows: double-click start-bcfee-desktop.bat
```

The launcher builds the screens the first time (`npm install && npm run build` in
`desktop/`) and opens the app on `http://127.0.0.1:8512` (Loans Analytics uses 8502, so both
can run at once). `python -m bcfee desktop --window` opens it in its own window;
`cd desktop && npm start` opens it in Electron. To see everything working without client
data, choose **Start → Create demo engagement**: it builds a made-up BC book with 99 planted
cases, loads it and runs all 155 tests.

### The workflow

The left menu runs the audit in order, with **Overview** showing which steps are done:

1. **Start** - create an engagement (or the synthetic demo). Enter the PII key (names are
   tokenised with it).
2. **Load data** - upload the files or point at a folder, with the as-on date. The report
   and header row are detected; headers are mapped to the standard names.
3. **Column mapping** - confirm any header the app could not map with certainty.
4. **Data readiness** - what was received, rejected rows, missing required columns.
5. **Find records** - any LAN, customer, agent or value across every report.
6. **Analytics settings** - client, FY, threshold, bank holidays, team and each test's
   parameters; export or import the configuration.
7. **Run tests** - confirm the files to use (one per month; two with the same data stop the run), then Basic Analytics and Fraud Risk Analytics, with a progress bar; click a test for its procedure.
8. **Exceptions** - filter by test, severity or status; record a disposition (explained,
   misstatement, control deficiency, follow up); open a LAN's months and receipts.
9. **MIS and Charts** - fee booked vs recomputed by stream and month, the fee computation
   by tranche (branch x disbursement month), Standard AUM,
   DPD mix, 90+ DPD %, F2 receipts by collector, complaint rate, exceptions by type.
10. **Review and sign-off** - preparer and reviewer sign-off, review notes, the BC fee
    schedule, summary by type and the audit trail.
11. **Outputs** - export the analytics workbook (Excel + CSV folder) and the PDF summary.

Tools: **SQL workbench** (read-only) and **System monitor**.

### Command line

```sh
bcfee init  <engagement>
bcfee ingest <engagement> <file>... --as-on-date 2027-03-31
bcfee status <engagement>
bcfee check run <engagement> [--sheet a4a|a4b] [--refs ATC-01,FBF-05]
bcfee export <engagement>        # analytics workbook (Excel + CSV folder)
bcfee summary <engagement>       # PDF summary
bcfee demo <engagement>          # synthetic book, all tests, both exports
```

## Large files

Files are read once into Parquet (zstd) and queried with DuckDB, so a year of monthly
portfolio files with millions of rows runs on a laptop. Excel tabs are capped (50,000 rows
by default) and say so; the full exception list is always in the run's Parquet. Client
files, Parquet and DuckDB files never go into git.

## How the fee is recomputed

`src/bcfee/feegrid/fee_grid.yaml` holds the fee grid (revised structure effective 1 January
2026) and the program's contract assumptions. The recompute (`v_fee_recomputed`) works per
stream and month. A tranche is one branch's loans disbursed in one month (`v_tranche`,
`v_fee_tranche`): base fee = average Standard AUM (previous and this month's Standard POS;
NPA and written-off excluded) x base rate x days / 365; performance fee at the Table I slab
for the tranche's 90+DPD % = (GNPA POS + written-off POS) / disbursement; 25 / 30 / 35% of receipts
over 90 DPD (10% where the Bank's agency collects); 50% of net charges; per-account,
per-transaction, per-policy and per-enrolment fees; and the quarterly complaint clawback.
`v_fee_compare` sets it against the booked ledger (estimates excluded). **Agree every rate
and assumption to the signed BC agreement before relying on a difference.**

## Changing the programs

The programs live in the Basic Analytics and Fraud Risk Analytics workbooks (sheets A4A and
A4B of the program files). After editing them:

```sh
bcfee dictionary build --workbook "BFIL BC Fee Analytics Program - A4A.xlsx" \
                       --fraud "BFIL BC Fee Fraud Analytics - A4B.xlsx"
bcfee catalog build    --workbook "BFIL BC Fee Analytics Program - A4A.xlsx" \
                       --fraud "BFIL BC Fee Fraud Analytics - A4B.xlsx"
```

Each test is a YAML spec (program fields, refreshed from the workbook) and a SQL file under
`checks/a4a/` or `checks/a4b/`. Thresholds and tolerances are `-- param` lines at the top of
the SQL, overridable per run.

## Development

```sh
pip install -e ".[dev,desktop,pdf]"
ruff check src tests && ruff format --check src tests && pytest
```

The golden test generates the planted and clean synthetic books and requires every planted
case to be found and the clean book to stay quiet. Module contracts are in
[docs/INTERFACES.md](docs/INTERFACES.md); working rules in [CLAUDE.md](CLAUDE.md).
