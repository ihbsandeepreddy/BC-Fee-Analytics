"""A synthetic BC fee data set: the 11 reports, the fee ledger and control totals.

Made-up data only (no client data), for the demo engagement and the tests. It simulates a
BFIL-like loan book from March 2026 to March 2027 with liability, insurance, scheme and
complaint activity, then books the fee ledger from our own recomputation. With
``plant=True`` it plants one or more cases for many A4A / A4B tests and writes them to
``truth/anomalies.csv`` (``check_ref, entity_id, note``), so a run can be scored with
:mod:`bcfee.checks.golden`.

``python -m bcfee.synthetic <out_dir> [--loans 2000] [--seed 2027] [--clean]``
"""

from __future__ import annotations

import argparse
import csv
import random
from calendar import monthrange
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

FY_START = date(2026, 4, 1)
MONTHS = [date(2026, 3, 31)] + [
    date(y, m, monthrange(y, m)[1])
    for y, m in [(2026, m) for m in range(4, 13)] + [(2027, m) for m in range(1, 4)]
]
STATES = {
    "KARNATAKA": ["BR001", "BR002", "BR003", "BR004", "BR005"],
    "ODISHA": ["BR006", "BR007", "BR008", "BR009", "BR010"],
    "BIHAR": ["BR011", "BR012", "BR013", "BR014", "BR015"],
    "MAHARASHTRA": ["BR016", "BR017", "BR018", "BR019", "BR020"],
}
BRANCH_STATE = {b: s for s, bs in STATES.items() for b in bs}
BRANCHES = sorted(BRANCH_STATE)
PRODUCTS = [("MFI", 0.6), ("BMS", 0.15), ("BSS", 0.15), ("OTHER", 0.10)]
RATE = {"MFI": 24, "BMS": 22, "BSS": 20, "OTHER": 18}

# File name in client_files/ -> report slug, all loaded with the period end below.
FILES = {
    "01_Portfolio_file.csv": "portfolio",
    "02_Customer_Master.csv": "customer_master",
    "03_Disbursement_register.csv": "disbursements",
    "04_Collections_file.csv": "collections",
    "05_Write_off_restructure_transfer.csv": "loan_events",
    "06_LPF_and_other_charges.csv": "charges",
    "07_Accounts_opened.csv": "accounts_opened",
    "08_Cash_transactions.csv": "cash_transactions",
    "09_Insurance_policies.csv": "insurance",
    "10_Scheme_enrolments.csv": "scheme_enrolments",
    "11_Complaints_registers.csv": "complaints",
    "GL_Fee_ledger.csv": "fee_ledger",
    "CT_Bank_control_totals.csv": "control_totals",
}
PERIOD_END = MONTHS[-1]


def d2(x) -> Decimal:
    return Decimal(str(x)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def fmt(v) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "Y" if v else "N"
    if isinstance(v, date):
        return v.strftime("%d-%m-%Y")
    return str(v)


def weekday(d: date) -> date:
    """Move a Sunday to the Saturday before, or to the Monday after when the Saturday falls in
    the previous month (the synthetic book has no Sunday activity)."""
    if d.weekday() != 6:
        return d
    return d - timedelta(days=1) if d.day > 1 else d + timedelta(days=1)


def month_end(d: date) -> date:
    return date(d.year, d.month, monthrange(d.year, d.month)[1])


def add_months(d: date, n: int) -> date:
    y, m = divmod(d.month - 1 + n, 12)
    y, m = d.year + y, m + 1
    return date(y, m, min(d.day, monthrange(y, m)[1]))


MIN_PLANTED_LOANS = 1000


@dataclass
class Config:
    n_loans: int = 2000
    seed: int = 2027
    plant: bool = True


@dataclass
class Book:
    rows: dict[str, list[dict]] = field(default_factory=dict)
    truth: list[tuple[str, str, str]] = field(default_factory=list)
    touched: list[str] = field(default_factory=list)

    def add(self, report: str, row: dict) -> dict:
        self.rows.setdefault(report, []).append(row)
        return row

    def plant(self, ref: str, entity: str, note: str) -> None:
        self.truth.append((ref, str(entity), note))

    def touch(self, *entities: str) -> None:
        """Entities a plant changes as a knock-on (flags on them are not unexplained)."""
        self.touched.extend(str(e) for e in entities)


# --------------------------------------------------------------------------- simulation


def _customers(rng: random.Random, n: int) -> list[dict]:
    custs = []
    hh = 0
    for i in range(n):
        if i == 0 or rng.random() > 0.15:
            hh += 1  # 15% share a household with the previous customer
        br = rng.choice(BRANCHES)
        custs.append(
            {
                "customer_id": f"C{100000 + i}",
                "customer_name": f"CUSTOMER {i:05d}",
                "kyc_type": rng.choice(["AADHAAR", "VOTER_ID"]),
                "kyc_number_masked": f"XXXX-XXXX-{rng.randrange(10**8):08d}",
                "mobile_number_masked": f"XXXX{(i * 7919) % 10**6:06d}",
                "bank_account_number_masked": f"XXXXXXXX{100000 + i}",
                "branch_code": br,
                "household_id": f"H{hh:06d}",
                "customer_creation_date": None,
            }
        )
    return custs


def simulate(cfg: Config) -> Book:
    rng = random.Random(cfg.seed)
    book = Book()
    n_cust = max(50, int(cfg.n_loans * 0.85))
    custs = _customers(rng, n_cust)
    loans = []
    for i in range(cfg.n_loans):
        c = custs[i % n_cust] if i < n_cust else rng.choice(custs)
        prod = rng.choices([p for p, _ in PRODUCTS], [w for _, w in PRODUCTS])[0]
        start = date(2025, 4, 1) if prod != "OTHER" else date(2026, 1, 1)
        dd = weekday(start + timedelta(days=rng.randrange((date(2027, 3, 20) - start).days)))
        amt = d2(rng.randrange(30, 101) * 1000)
        r = rng.random()
        behaviour = "good" if r < 0.86 else "late" if r < 0.95 else "default"
        loans.append(
            {
                "lan": f"L{2000000 + i}",
                "customer": c,
                "branch_code": c["branch_code"],
                "product_type": prod,
                "disbursement_date": dd,
                "disbursement_amount": amt,
                "tenure": 24,
                "behaviour": behaviour,
                "stop": rng.randrange(1, 10),
                "cure": rng.random() < 0.35,
                "cure_after": rng.randrange(2, 6),
                "wo_extra": rng.randrange(0, 90),
                "mode": "CASH" if behaviour == "good" and rng.random() < 0.01 else "BANK_TRANSFER",
                "agency": "BANK_AGENCY" if rng.random() < 0.3 else "BFIL",
            }
        )
        if c["customer_creation_date"] is None or c["customer_creation_date"] > dd:
            c["customer_creation_date"] = dd - timedelta(days=rng.randrange(1, 8))

    for ln in loans:
        _simulate_loan(rng, ln, book)
    _customer_master(custs, loans, book)
    _disbursements(loans, book)
    _charges(rng, loans, book)
    _liabilities(rng, custs, book)
    _insurance_and_schemes(rng, loans, custs, book)
    _complaints(rng, loans, book)
    book.loans = loans  # type: ignore[attr-defined]
    book.custs = custs  # type: ignore[attr-defined]
    return book


def _simulate_loan(rng: random.Random, ln: dict, book: Book) -> None:
    amt, n = ln["disbursement_amount"], ln["tenure"]
    prin_inst = d2(amt / n)
    rate = RATE[ln["product_type"]]
    pos = amt
    dues: list[date] = []  # unpaid due dates
    written_off = False
    wo_idx = 99
    dpd_prev = 0
    first_due = add_months(ln["disbursement_date"], 1)
    k = 0
    for m in MONTHS:
        if month_end(ln["disbursement_date"]) > m:
            continue
        # instalments due this month (only those after the first due date)
        while k < n and month_end(add_months(first_due, k)) <= m:
            dues.append(add_months(first_due, k))
            k += 1
        # history before the simulated window: every instalment due was paid
        if m == MONTHS[0]:
            dues = []
            pos = d2(max(Decimal(0), amt - prin_inst * k))
        idx = MONTHS.index(m)
        pays = True
        if ln["behaviour"] != "good" and idx >= ln["stop"]:
            pays = False
            if ln["behaviour"] == "late" and ln["cure"] and idx >= ln["stop"] + ln["cure_after"]:
                pays = True
        if written_off:
            pays = False
        # A late loan over 90 DPD that has not cured yet pays part of its arrears (one
        # instalment) in some months: these are the recoveries that earn the F2 fee.
        partial = (
            not pays
            and not written_off
            and ln["behaviour"] == "late"
            and dpd_prev > 90
            and dues
            and pos > 0
            and rng.random() < 0.5
        )
        if partial:
            principal = min(pos, prin_inst)
            interest = d2(pos * Decimal(rate) / 1200)
            book.add("collections", {
                "receipt_id": f"R{len(book.rows.get('collections', [])) + 1:08d}",
                "lan": ln["lan"], "branch_code": ln["branch_code"],
                "receipt_date": weekday(m - timedelta(days=rng.randrange(3, 20))),
                "collection_amount": principal + interest, "principal_collected": principal,
                "interest_collected": interest, "dpd_month_start": dpd_prev,
                "dpd_bucket": _bucket(dpd_prev), "write_off_flag": False,
                "collection_mode": "CASH" if rng.random() < 0.7 else "DIGITAL",
                "collected_by": ln["agency"], "reversal_flag": False,
            })  # fmt: skip
            pos = d2(pos - principal)
            dues.pop(0)
        elif pays and dues and pos > 0 and m != MONTHS[0]:
            n_pay = len(dues)
            principal = min(pos, prin_inst * n_pay)
            interest = d2(pos * Decimal(rate) / 1200 * n_pay)
            rdate = weekday(
                min(m, max(dues[-1], m.replace(day=1)) + timedelta(days=rng.randrange(3)))
            )
            rid = len(book.rows.get("collections", [])) + 1
            book.add(
                "collections",
                {
                    "receipt_id": f"R{rid:08d}",
                    "lan": ln["lan"],
                    "branch_code": ln["branch_code"],
                    "receipt_date": rdate,
                    "collection_amount": principal + interest,
                    "principal_collected": principal,
                    "interest_collected": interest,
                    "dpd_month_start": dpd_prev,
                    "dpd_bucket": _bucket(dpd_prev),
                    "write_off_flag": False,
                    "collection_mode": "CASH" if rng.random() < 0.7 else "DIGITAL",
                    "collected_by": ln["agency"] if dpd_prev > 90 else "BFIL",
                    "reversal_flag": False,
                },
            )
            pos = d2(pos - principal)
            dues = []
        elif written_off and idx >= wo_idx + 2 and rng.random() < 0.08:
            rid = len(book.rows.get("collections", [])) + 1
            amt_r = d2(rng.randrange(500, 3000))
            book.add(
                "collections",
                {
                    "receipt_id": f"R{rid:08d}",
                    "lan": ln["lan"],
                    "branch_code": ln["branch_code"],
                    "receipt_date": weekday(m - timedelta(days=rng.randrange(5, 25))),
                    "collection_amount": amt_r,
                    "principal_collected": amt_r,
                    "interest_collected": d2(0),
                    "dpd_month_start": dpd_prev,
                    "dpd_bucket": _bucket(dpd_prev),
                    "write_off_flag": True,
                    "collection_mode": "CASH",
                    "collected_by": "BFIL",
                    "reversal_flag": False,
                },
            )
        dpd = (m - dues[0]).days if dues else 0
        if dpd < 0:
            dpd = 0
        if not written_off and dpd > 180 + ln["wo_extra"] and ln["behaviour"] == "default":
            written_off = True
            wo_idx = idx
            book.add(
                "loan_events",
                {
                    "lan": ln["lan"],
                    "event_type": "WRITE_OFF",
                    "event_date": weekday(m - timedelta(days=rng.randrange(2, 25))),
                    "event_amount": pos,
                    "dpd_before_event": dpd,
                    "approver_id": f"E{900 + BRANCHES.index(ln['branch_code']) % 5}",
                },
            )
        if pos <= 0:
            break
        book.add(
            "portfolio",
            {
                "report_month": m,
                "lan": ln["lan"],
                "customer_id": ln["customer"]["customer_id"],
                "branch_code": ln["branch_code"],
                "branch_name": f"BRANCH {ln['branch_code'][2:]}",
                "state": BRANCH_STATE[ln["branch_code"]],
                "product_type": ln["product_type"],
                "disbursement_date": ln["disbursement_date"],
                "disbursement_amount": ln["disbursement_amount"],
                "closing_pos": pos,
                "dpd": dpd,
                "asset_class": "NPA" if dpd > 90 else "STANDARD",
                "write_off_flag": written_off,
            },
        )
        dpd_prev = dpd


def _bucket(d: int) -> str:
    if d <= 60:
        return "0-60"
    if d <= 90:
        return "61-90"
    if d <= 180:
        return "91-180"
    if d <= 360:
        return "181-360"
    return ">360"


def _customer_master(custs, loans, book: Book) -> None:
    status: dict[str, str] = {}
    by_cust: dict[str, set] = {}
    for r in book.rows["portfolio"]:
        by_cust.setdefault(r["customer_id"], set()).add(r["report_month"])
        if r["write_off_flag"]:
            status[r["customer_id"]] = "WRITTEN_OFF"
    for m in MONTHS:
        for c in custs:
            if c["customer_creation_date"] is None or c["customer_creation_date"] > m:
                continue
            row = {k: v for k, v in c.items()}
            row["report_month"] = m
            months = by_cust.get(c["customer_id"], set())
            st = status.get(c["customer_id"], "ACTIVE")
            if months and max(months) < m and st != "WRITTEN_OFF":
                st = "CLOSED"
            row["customer_status"] = st
            book.add("customer_master", row)


def _disbursements(loans, book: Book) -> None:
    for ln in loans:
        book.add(
            "disbursements",
            {
                "lan": ln["lan"],
                "customer_id": ln["customer"]["customer_id"],
                "branch_code": ln["branch_code"],
                "product_type": ln["product_type"],
                "disbursement_date": ln["disbursement_date"],
                "disbursement_amount": ln["disbursement_amount"],
                "disbursement_mode": ln["mode"],
                "old_lan": None,
            },
        )


def _charges(rng, loans, book: Book) -> None:
    for ln in loans:
        if ln["disbursement_date"] < FY_START:
            continue
        fee = d2(ln["disbursement_amount"] / 100)
        book.add(
            "charges",
            {
                "lan": ln["lan"],
                "charge_type": "PROCESSING_FEE",
                "charge_date": ln["disbursement_date"],
                "charge_amount": fee,
                "gst_amount": d2(fee * Decimal("0.18")),
                "waiver_amount": d2(0),
                "refund_amount": d2(0),
            },
        )


def _liabilities(rng, custs, book: Book) -> None:
    accts = []
    for i, c in enumerate(custs[: len(custs) // 2]):
        t = rng.choices(["SA", "RD", "FD", "CA"], [0.7, 0.15, 0.1, 0.05])[0]
        od = weekday(FY_START + timedelta(days=rng.randrange(340)))
        amt = d2(rng.randrange(1, 50) * 1000 if t == "FD" else rng.randrange(100, 2000))
        a = book.add(
            "accounts_opened",
            {
                "account_number_masked": f"XXXXXX{500000 + i}",
                "customer_id": c["customer_id"],
                "branch_code": c["branch_code"],
                "account_type": t,
                "account_opening_date": od,
                "opening_amount": amt,
                "account_closure_date": None,
                "renewal_flag": False,
                "agent_id": f"AG{BRANCHES.index(c['branch_code']) * 3 + rng.randrange(3):03d}",
            },
        )
        accts.append(a)
    tid = 0
    for a in accts:
        if a["account_type"] not in ("SA", "CA"):
            continue
        for j in range(rng.randrange(1, 6)):
            tid += 1
            d = weekday(
                a["account_opening_date"] + timedelta(days=rng.randrange(1, 60 if j == 0 else 200))
            )
            if d > PERIOD_END:
                continue
            book.add(
                "cash_transactions",
                {
                    "transaction_id": f"T{tid:08d}",
                    "account_number_masked": a["account_number_masked"],
                    "transaction_date": d,
                    "transaction_time": f"{rng.randrange(9, 18):02d}:{rng.randrange(60):02d}:00",
                    "transaction_type": rng.choice(["WITHDRAWAL", "DEPOSIT"]),
                    "transaction_amount": d2(rng.randrange(5, 200) * 50),
                    "transaction_status": "SUCCESS" if rng.random() < 0.97 else "FAILED",
                    "agent_id": a["agent_id"],
                },
            )


def _insurance_and_schemes(rng, loans, custs, book: Book) -> None:
    pid = 0
    for ln in loans:
        if ln["disbursement_date"] < FY_START or rng.random() > 0.6:
            continue
        pid += 1
        book.add(
            "insurance",
            {
                "policy_number": f"P{pid:07d}",
                "lan": ln["lan"],
                "customer_id": ln["customer"]["customer_id"],
                "insurance_type": rng.choice(["CREDIT_SHIELD", "HOSPICASH"]),
                "insurance_date": ln["disbursement_date"],
                "policy_cancellation_date": None,
            },
        )
    eid = 0
    accts = book.rows.get("accounts_opened", [])
    for a in accts:
        if rng.random() > 0.4:
            continue
        eid += 1
        book.add(
            "scheme_enrolments",
            {
                "enrolment_id": f"EN{eid:07d}",
                "customer_id": a["customer_id"],
                "account_number_masked": a["account_number_masked"],
                "scheme_type": rng.choices(["PMSBY", "PMJJBY", "APY"], [0.5, 0.35, 0.15])[0],
                "scheme_date": min(
                    PERIOD_END, a["account_opening_date"] + timedelta(days=rng.randrange(0, 20))
                ),
                "renewal_flag": False,
                "reversal_flag": False,
            },
        )


COMPLAINT_TYPES = [
    ("SERVICE", "Delay in getting statement"),
    ("SERVICE", "Branch staff did not respond on time"),
    ("COLLECTION", "Asked to pay on a holiday"),
    ("PRODUCT", "Wants details of the insurance cover"),
]


def _complaints(rng, loans, book: Book) -> None:
    n = 0
    for q in range(4):
        q_start = add_months(FY_START, 3 * q)
        for _ in range(max(2, len(loans) // 400)):
            ln = rng.choice(loans)
            if ln["disbursement_date"] > q_start:
                continue
            n += 1
            d = q_start + timedelta(days=rng.randrange(5, 85))
            t, desc = rng.choice(COMPLAINT_TYPES)
            emp = f"E{rng.randrange(100, 250)}"
            for src in ("BFIL", "BANK") if rng.random() < 0.5 else ("BFIL",):
                book.add(
                    "complaints",
                    {
                        "register_source": src,
                        "complaint_id": f"{src[:2]}{n:06d}",
                        "complaint_date": d,
                        "customer_id": ln["customer"]["customer_id"],
                        "lan": ln["lan"],
                        "branch_code": ln["branch_code"],
                        "complaint_type": t,
                        "complaint_description": desc,
                        "employee_id": emp,
                        "employee_name": f"EMPLOYEE {emp}",
                        "complaint_closure_date": d + timedelta(days=rng.randrange(3, 20)),
                        "upheld_flag": rng.random() < 0.3,
                    },
                )


# --------------------------------------------------------------------------- planting


def plant(rng: random.Random, book: Book) -> None:
    """Plant cases for the tests. Each case is recorded in ``book.truth``."""
    from bcfee.synthetic_plants import plant_all

    plant_all(rng, book)


# --------------------------------------------------------------------------- output


def _columns(slug: str) -> list[str]:
    from bcfee.dictionary import load_dictionary

    return [c.name for c in load_dictionary().report(slug).columns]


def write_csv(path: Path, slug: str, rows: list[dict]) -> None:
    cols = _columns(slug)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow([c.upper() for c in cols])
        for r in rows:
            w.writerow([fmt(r.get(c)) for c in cols])


def control_totals(book: Book) -> list[dict]:
    """The Bank's system totals for each report and month (from the data before planting
    the DCI-01 difference)."""
    spec = {
        "1": ("portfolio", "report_month", "closing_pos"),
        "3": ("disbursements", "disbursement_date", "disbursement_amount"),
        "4": ("collections", "receipt_date", "collection_amount"),
        "6": ("charges", "charge_date", "charge_amount"),
        "7": ("accounts_opened", "account_opening_date", None),
        "8": ("cash_transactions", "transaction_date", "transaction_amount"),
        "9": ("insurance", "insurance_date", None),
        "10": ("scheme_enrolments", "scheme_date", None),
        "11": ("complaints", "complaint_date", None),
    }
    out = []
    for no, (slug, dcol, acol) in spec.items():
        agg: dict[date, list] = {}
        for r in book.rows.get(slug, []):
            if r.get(dcol) is None:
                continue
            m = month_end(r[dcol])
            if m < MONTHS[1]:
                continue
            a = agg.setdefault(m, [0, Decimal(0)])
            a[0] += 1
            if acol and r.get(acol) is not None:
                a[1] += Decimal(r[acol])
        for m, (cnt, tot) in sorted(agg.items()):
            out.append(
                {
                    "report_no": no,
                    "report_month": m,
                    "record_count": cnt,
                    "amount_total": d2(tot) if acol else None,
                }
            )
    return out


def client_columns(book: Book) -> None:
    """The additional columns of the client's Portfolio file (terms, parts of the balance, DPD
    bucket, NPA tag), consistent with the rest of the row; a plant's own value is kept."""
    top: dict[str, int] = {}
    paid: dict[str, tuple] = {}  # loan -> (last month, its balance, interest paid to date)
    tagged: dict[str, date] = {}
    for r in sorted(book.rows["portfolio"], key=lambda r: (r["lan"], r["report_month"])):
        dd, m, dpd = r["disbursement_date"], r["report_month"], r["dpd"]
        amt, pos = r["disbursement_amount"], r["closing_pos"]
        rate = RATE.get(r["product_type"], 18)
        top[r["lan"]] = max(top.get(r["lan"], 0), dpd)
        mob = (m.year - dd.year) * 12 + m.month - dd.month
        overdue = min(pos, d2(amt / 24) * (dpd // 30 + 1)) if dpd else d2(0)
        interest = d2(overdue * rate / 1200)
        written_off = r["write_off_flag"]
        bucket = "Current1" if not dpd else next(
            (f"[{lo} To {lo + 29}]" for lo in (1, 31, 61) if dpd < lo + 30), "[>90]"
        )  # fmt: skip
        since, before, interest_paid = paid.get(r["lan"], (dd, amt, d2(0)))
        interest_paid += d2((before + pos) / 2 * rate / 100 * (m - since).days / 365)
        paid[r["lan"]] = (m, pos, interest_paid)
        if dpd > 90:
            tagged.setdefault(r["lan"], m - timedelta(days=dpd - 91))
        else:
            tagged.pop(r["lan"], None)
        npa = None if written_off else "STANDARD" if dpd <= 90 else "SUB" if dpd <= 455 else "DB1"
        for k, v in {
            "sanctioned_date": dd - timedelta(days=1),
            "sanction_amount": amt,
            "maturity_date": add_months(dd, 24),
            "emi_frequency": "M",
            "original_tenure": 24,
            "balance_tenure": max(0, 24 - mob),
            "mob": mob,
            "product_id": f"P-{r['product_type']}",
            "product_name": f"{r['product_type']} LOAN",
            "accounting_irr": rate,
            "principal_paid": amt - pos,
            "interest_paid": interest_paid,
            "future_pos": pos - overdue,
            "drs_pos": overdue,
            "drs_int": interest,
            "gross_loans_and_advances": pos + interest,
            "ead": pos + interest,
            "loan_status": "Arrear" if dpd else "Normal",
            "dpd_bucketing": bucket,
            "stage": bucket,
            "max_dpd": top[r["lan"]],
            "npa_category": npa,
            "npa_tagging_date": tagged.get(r["lan"]),
            "product_category_new": "Written off Loans" if written_off else "Advances",
            "book_status": "WRITTEN_OFF" if written_off else "LIVE",
        }.items():
            r.setdefault(k, v)
    for i, r in enumerate(book.rows["disbursements"]):
        dd, amt = r["disbursement_date"], r["disbursement_amount"]
        staff = f"S-{r['branch_code']}"
        rate = RATE.get(r["product_type"], 18) / 1200
        for k, v in {
            "disbursement_month": f"{dd:%Y%m}",
            "village": f"Village {i % 40}",
            "center_creation_date": dd - timedelta(days=200),
            "submission_date": dd - timedelta(days=1),
            "submitted_by": staff,
            "disbursed_by": staff + "-2",
            "amount_applied": amt,
            "approved_amount": amt,
            "emi_amount": d2(float(amt) * rate / (1 - (1 + rate) ** -24)),
            "cli_premium": d2(float(amt) * 0.02),
            "hospicash_premium": d2(0),
            "old_total_outstanding": d2(0),
            "utr_number": f"UTR{i:09d}",
            "is_existing_client": "Existing",
            "processing_fee": d2(0) if amt <= 50000 else d2(float(amt) * 0.0177),
            "purpose": f"Purpose {i % 7}",
            "employee_approval": "YES",
            "application_number": f"APP{i:09d}",
            "state": f"State {r['branch_code']}",
        }.items():
            r.setdefault(k, v)


def generate(cfg: Config, out: str | Path) -> Path:
    """Write ``client_files/`` and ``truth/`` under ``out``. Returns ``out``. A planted book
    needs at least :data:`MIN_PLANTED_LOANS` loans (the plants pick distinct loans)."""
    if cfg.plant and cfg.n_loans < MIN_PLANTED_LOANS:
        raise ValueError(f"a planted book needs at least {MIN_PLANTED_LOANS:,} loans")
    out = Path(out)
    files = out / "client_files"
    truth = out / "truth"
    files.mkdir(parents=True, exist_ok=True)
    truth.mkdir(parents=True, exist_ok=True)
    rng = random.Random(cfg.seed + 1)
    book = simulate(cfg)
    if cfg.plant:
        plant(rng, book)
    client_columns(book)
    book.rows["control_totals"] = control_totals(book)
    if cfg.plant:
        from bcfee.synthetic_plants import plant_control_totals

        plant_control_totals(book)
    by_slug = {v: k for k, v in FILES.items()}
    for slug, rows in book.rows.items():
        if slug == "fee_ledger":
            continue
        write_csv(files / by_slug[slug], slug, rows)
    ledger = book_ledger(files, rng, book, cfg.plant)
    write_csv(files / by_slug["fee_ledger"], "fee_ledger", ledger)
    with (truth / "anomalies.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["check_ref", "entity_id", "note"])
        w.writerows(sorted(set(book.truth)))
    with (truth / "touched.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["entity_id"])
        w.writerows([[t] for t in sorted(set(book.touched))])
    return out


def book_ledger(files: Path, rng: random.Random, book: Book, planted: bool) -> list[dict]:
    """The fee ledger: our recomputation of the reports just written, as BFIL would book it,
    with an ESTIMATE line per stream-month and (when planting) over-billed months."""
    import tempfile

    from bcfee.checks import sql as sqlkit
    from bcfee.intake import ingest_file
    from bcfee.storage import Engagement, open_catalog

    with tempfile.TemporaryDirectory() as tmp:
        e = Engagement.create(Path(tmp) / "ledger")
        for name, slug in FILES.items():
            p = files / name
            if p.exists():
                ingest_file(e, p, PERIOD_END, report=slug, pii_key=b"ledger-build")
        con = open_catalog(e)
        try:
            sqlkit.install(con)
            fees = con.execute(
                "SELECT fee_month, fee_code, recomputed_fee FROM v_fee_recomputed "
                "WHERE fee_month BETWEEN DATE '2026-04-30' AND DATE '2027-03-31' "
                "OR (fee_month = DATE '2027-04-30' AND fee_code = 'F9') ORDER BY 1, 2"
            ).fetchall()
        finally:
            con.close()
    over: dict = {}
    zero: set = set()
    extra: list[dict] = []
    high_estimates: set = set()
    if planted:
        from bcfee.synthetic_plants import ledger_plants

        over, zero, extra, high_estimates = ledger_plants(book)
    rows = []
    n = 0
    for m, code, fee in fees:
        if fee is None:
            continue
        booked = d2(fee) + over.get((m, code), Decimal(0))
        if (m, code) in zero:
            booked = d2(0)
        if m > PERIOD_END:  # March quarter clawback: provided for at the year end
            n += 1
            rows.append(
                {
                    "entry_id": f"GLP{n:05d}",
                    "fee_month": m,
                    "fee_code": code,
                    "entry_type": "ADJUSTMENT",
                    "entry_date": PERIOD_END,
                    "fee_amount": booked,
                }
            )
            continue
        n += 1
        est = d2(booked * Decimal("1.02" if n % 4 == 1 else "0.98"))
        if code in high_estimates:
            est = d2(booked * Decimal("1.04"))  # CTT-04: estimates always too high
        rows.append(
            {
                "entry_id": f"GLE{n:05d}",
                "fee_month": m,
                "fee_code": code,
                "entry_type": "ESTIMATE",
                "entry_date": m,
                "fee_amount": est,
            }
        )
        n += 1
        rows.append(
            {
                "entry_id": f"GLI{n:05d}",
                "fee_month": m,
                "fee_code": code,
                "entry_type": "INVOICE",
                "entry_date": m + timedelta(days=5),
                "fee_amount": booked,
            }
        )
    return rows + extra


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m bcfee.synthetic")
    ap.add_argument("out")
    ap.add_argument("--loans", type=int, default=2000)
    ap.add_argument("--seed", type=int, default=2027)
    ap.add_argument("--clean", action="store_true", help="no planted cases")
    a = ap.parse_args(argv)
    out = generate(Config(a.loans, a.seed, not a.clean), a.out)
    print(f"synthetic BC fee data set: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
