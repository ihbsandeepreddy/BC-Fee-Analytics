# Lekhāparīkṣā · BC Fee Analytics user guide (version 1.0)

BC Fee Analytics audits the fees a bank pays its business correspondent (BC). You load the
11 reports of the data request, the fee ledger and the Bank's control totals; it recomputes
the BC fee under the fee grid (F1 to F9), runs the Basic Analytics program (119 tests) and
the Fraud Risk Analytics program (36 tests), you review and dispose of the exceptions, and it writes the
Excel working papers and a PDF summary.

It is the same app as Lekhāparīkṣā Loans Analytics, with the BC fee programs. Everything
runs on your computer. No client data is sent anywhere.

## 1. Install (Windows)

1. Right-click `BCFee-1.0.0-windows-x64.zip`, choose **Properties**, tick **Unblock**, OK.
2. Extract the whole zip (right-click, **Extract All**).
3. Double-click **Install BC Fee Analytics.cmd**. It copies the app to
   `%LOCALAPPDATA%\Programs\BC Fee Analytics`, checks that Windows allows every part of it,
   and puts a **BC Fee Analytics** shortcut on your desktop and in the Start menu. No
   administrator rights are needed.

If it says *Windows is blocking part of the app*, wait a few minutes and run it again.
Smart App Control looks new files up online the first time and then allows them.

From a copy of the repository instead: install Python 3.11 or later and Node.js LTS, then
double-click `start-bcfee-desktop.bat`. It builds the screens the first time and opens the
app.

To update, close the app, extract the new zip and run the installer again. Your engagements
are not touched. To remove the app, delete `%LOCALAPPDATA%\Programs\BC Fee Analytics` and
the shortcut.

## 2. Start and stop

Click the **BC Fee Analytics** icon. The app opens in its own window (shown by Microsoft
Edge, with a profile of its own: none of your browsing). Close the window to stop the app;
the engine stops a few seconds later, and never while a task is still running.

- It runs beside Loans Analytics: BC Fee Analytics uses port 8512, Loans Analytics 8502.
- If nothing opens, run `Start BC Fee Analytics (troubleshoot).cmd` in the install folder:
  it shows the message. If another program uses port 8512, run it with `--port 8513`.

## 3. An audit, step by step

The left menu lists the steps in order; **Overview** shows which are done.

1. **Start.** Create an engagement: one per client per year. To try the app first, press
   **Create demo engagement**: it builds a synthetic BC book with 99 planted cases, loads
   it and runs all 155 tests (a few minutes).
2. **PII key.** Type the engagement's secret before loading reports with names, PAN, phone
   or account numbers. These values are replaced by keyed tokens; the key is never saved.
   Use the same key for every load of the engagement and keep it somewhere safe.
3. **Load data.** Upload files (CSV, TXT, TSV, XLSX) or pick a folder on this computer
   (subfolders too). Then choose **One month in the file** and give its month end, or **Several
   months in the file** and give the first and last month. Each row is used in the month of its own
   date, and the months found are shown after the load. The report and header row
   are detected; when they are not, pick the report and load again.
4. **Column mapping.** Reports with headers to review are listed first. Pick the standard
   column for each header (or ignore it) and save; the data is rebuilt
   in the background with a percentage. When an update teaches the engine more headings, the
   same screen offers a rebuild, so the file does not need loading again. **Map categories** opens a window
   listing every category in the files (business vertical, NPA category, transaction status ...)
   with the standard category to choose beside each; it applies at once, and the business
   vertical sets the fee rate. Every heading is listed with examples from the
   file: press **Confirm** on each one you have checked. Each month's file is confirmed on its
   own: press its month under the report's name, see which headings are new against the file before it, and
   press **Confirm the columns of this file**. Columns you chose in an
   earlier file are filled in for you to confirm; changing one month does not change a month you
   have already confirmed. **Rebuild** works for the file shown, at any time. Without the PII key names stay blank.
5. **Data readiness.** What was received, rejected rows, and missing required columns.
6. **Find records.** Look up a LAN, customer, agent or any value across every loaded report.
7. **Analytics settings.** The yellow cells of the Basic Analytics and Fraud Risk
    Analytics sheets: client, financial year,
   **threshold** (propose 50% of performance materiality; the partner approves it), bank
   holidays, the engagement team and every test's parameters. **Export configuration**
   saves these settings and your confirmed column mappings to a small `.json` file (never
   client data); **Import configuration** applies it to another engagement.
8. **Run tests.** First check **Files for this run**: each file with its month, rows, POS and
   whether it changed since the last run. Untick a file to leave it out; it stays loaded. Two
   files holding the same month or the same data stop the run until one is unticked. Then press
   **Confirm files and run tests**. Runs Basic Analytics and Fraud Risk Analytics with the saved
    settings (untick either to run only the
   other). A test whose report was not received shows *Not run, data not received*. Click a
   test for its analytical procedure and its exceptions.
9. **Exceptions.** Filter by test, severity or status, open a loan's months and receipts,
   and record a disposition with your initials and a comment. Dispositions are kept in an
   append-only log.
10. **MIS and Charts.** The fee recomputed from the grid against the fee booked, by
    stream and month; the Standard AUM behind F1, F3 and F7; the DPD mix and 90+ DPD % behind
    the performance slabs; receipts over 90 DPD (F2) by collector; the complaint rate and
    the F9 clawback; and exceptions by type of analytics. **Fee computation** shows the base
    and performance fee per tranche, where a tranche is one branch's loans disbursed in one
    month: average Standard AUM = (previous + this month's Standard POS) / 2 (NPA and
    written-off loans earn no fee), 90+ DPD % = (GNPA POS + written-off POS) / total loan
    amount, base fee = average Standard AUM x base rate x days / 365, and the performance fee
    at the Table I slab. Pick a month and filter by branch.
11. **Review and sign-off.** Sign each test off as preparer, then as reviewer (a different
    person). Reviewers raise **review notes**; the preparer responds and the reviewer clears
    them, and a test with an open note cannot be signed as reviewed. **BC fee schedule**
    shows each fee stream with its tests and the fee difference; **Summary by type** the
    results by type of analytics. **Audit trail** shows every run, export, settings change,
    disposition, sign-off and note; it is an append-only file in `<engagement>\review\`.
12. **Outputs.** Export the analytics workbook, laid out as in Loans Analytics: How to use,
    Summary, MIS and Charts, Month on month, Basic Analytics, Fraud Risk Analytics, Exception register,
    BC fee schedule, BC fee computation (per tranche, with formulas; every row
    counted, with a description, count and amount where rows are repeated exactly), BC fee -
    each loan once (the same without the extra copies), Input reports (your
    Master Reco layout by quarter), High-risk samples and High-risk customers (counts in
    Analytics settings), with LAN-wise exceptions as a CSV only. Every sheet is locked except
    the yellow cells, with the password in Analytics settings.
    Control totals (each report's records and main amount by month, agreed to the CT file),
    Data profile, and Review and sign-off. The exceptions are saved as CSV files in the
    `_csv` folder beside the workbook: `1 By report` (one file per client report, for the
    tests that read only that report, with every column of the record), `2 By test` (one
    file per other test), `3 Duplicates` (one file per report) and `4 Reconciliations`
    (one file per CRC-01 reconciliation). Each row starts with the account / LAN, the date
    that sets its period, customer name and ID, branch and product. The workbook's
    Exception files sheet links to each.
    The CT file (Bank control totals) is the team's own figures from the Bank's / BFIL's
    system, and the GL file is the fee ledger; both are loaded in Load data like any report
    (columns in Upload_formats_CT_and_GL.xlsx). Export the PDF summary too. Exports are kept in
    `<engagement>\exports\` and never overwritten.

Tools: **SQL workbench** (read-only queries over the loaded data and the fee views) and
**System monitor** (memory, processor and the engine's limits).

## 4. Large files

Click **Choose files** (or use the folder tab) for large files: the engine reads them from
disk, whatever their size. Files dropped on the box are limited to 200 MB. A bar shows the
percentage, stage and time taken. Loading goes on if you change screen, minimise or close
the window, and files added meanwhile wait in a queue.

## 5. Where your data is

| What | Where |
|---|---|
| Engagements (client files, loaded data, results, exports) | `C:\Users\<you>\Lekha\bc-fee-engagements` (you can choose another folder in the app) |
| The app | `%LOCALAPPDATA%\Programs\BC Fee Analytics` |

Keep the engagements folder off shared or synced locations you do not control, because it
holds client files. Back it up the way your firm backs up audit files.

## 6. Security notes

- The app listens only on `127.0.0.1` (this computer) and answers only requests that carry
  the key of the current run, so web sites you visit cannot use it.
- Other accounts on a shared computer cannot read your engagements folder or the run key.
- Excel exports never turn cell text into a formula.

## 7. Problems

| You see | Do this |
|---|---|
| *Windows is blocking part of the app* | Wait a few minutes, run the installer again |
| *Not connected to the running app* | Close the window and start the app from the icon |
| *Another program uses that port* | Run `"Start BC Fee Analytics.cmd" --port 8513` |
| The window does not open | Copy the full address (with `?t=...`) from the console into your browser |
| *File too large* | Load it from a folder instead of uploading |
| *cannot tell which report ... is* | Pick the report on **Load data** and load again |
| *.xls is not supported* | Open in Excel and save as `.xlsx` |
