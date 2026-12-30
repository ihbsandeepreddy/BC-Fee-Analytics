"""Planted cases for the synthetic data set (see :mod:`bcfee.synthetic`).

Each plant changes the simulated reports in one way an A4A / A4B test should catch and
records ``(check_ref, entity_id)`` in the truth file. Plants keep the rest of the book
consistent where they can (a new loan gets its register, portfolio and fee rows), and
record knock-on entities with ``book.touch``. The fee ledger is booked after planting, so
the recomputation agrees with it except for the ledger plants below.
"""

from __future__ import annotations

import random
from datetime import date, timedelta
from decimal import Decimal

from bcfee.synthetic import MONTHS, Book, add_months, d2, month_end, weekday

GHOST_LAN = "L8888888"
EVERGREEN_LAN = "L7777777"
GHOST_BORROWER_LAN = "L6666666"
NO_REGISTER_LAN = "L5555555"
SHARED_ACCOUNT = "XXXXXXXXSHARED01"
HOUSEHOLD = "H999999"


def _pf(book: Book, lan: str) -> list[dict]:
    return sorted(
        (r for r in book.rows["portfolio"] if r["lan"] == lan), key=lambda r: r["report_month"]
    )


def _receipts(book: Book, lan: str) -> list[dict]:
    return [r for r in book.rows["collections"] if r["lan"] == lan]


def _next_id(book: Book, slug: str, key: str, prefix: str) -> str:
    n = len(book.rows.get(slug, [])) + 900001
    return f"{prefix}{n}"


def _live_at_end(book: Book, lan: str) -> bool:
    rows = _pf(book, lan)
    return bool(rows) and rows[-1]["report_month"] == MONTHS[-1] and rows[-1]["dpd"] == 0


class Planter:
    def __init__(self, rng: random.Random, book: Book) -> None:
        self.rng = rng
        self.b = book
        self.used: set[str] = set()
        self.loans = {ln["lan"]: ln for ln in book.loans}  # type: ignore[attr-defined]

    # ---------------------------------------------------------------- helpers

    def pick_loan(self, *preds) -> dict:
        """A random unused loan meeting the first predicate that any loan meets."""
        for pred in preds:
            cands = [ln for ln in self.b.loans if ln["lan"] not in self.used and pred(ln)]  # type: ignore[attr-defined]
            if cands:
                ln = cands[self.rng.randrange(len(cands))]
                self.used.add(ln["lan"])
                return ln
        raise ValueError("the synthetic book is too small for its plants; use 1,000+ loans")

    def pick_receipt(self, *preds) -> dict:
        """A random receipt on an unused loan meeting the first predicate any receipt meets."""
        for pred in preds:
            cands = [r for r in self.b.rows["collections"] if r["lan"] not in self.used and pred(r)]
            if cands:
                r = cands[self.rng.randrange(len(cands))]
                self.used.add(r["lan"])
                return r
        raise ValueError("the synthetic book is too small for its plants; use 1,000+ loans")

    def receipt(self, lan: str, d: date, amount: Decimal, **kw) -> dict:
        ln = self.loans.get(lan)
        row = {
            "receipt_id": _next_id(self.b, "collections", "receipt_id", "R"),
            "lan": lan,
            "branch_code": ln["branch_code"] if ln else "BR001",
            "receipt_date": d,
            "collection_amount": amount,
            "principal_collected": amount,
            "interest_collected": d2(0),
            "dpd_month_start": 0,
            "dpd_bucket": "0-60",
            "write_off_flag": False,
            "collection_mode": "CASH",
            "collected_by": "BFIL",
            "reversal_flag": False,
        }
        row.update(kw)
        return self.b.add("collections", row)

    def complaint(self, src: str, d: date, lan: str | None, desc: str, **kw) -> dict:
        ln = self.loans.get(lan or "")
        n = len(self.b.rows["complaints"]) + 1
        row = {
            "register_source": src,
            "complaint_id": f"{src[:2]}P{n:05d}",
            "complaint_date": d,
            "customer_id": ln["customer"]["customer_id"] if ln else None,
            "lan": lan,
            "branch_code": ln["branch_code"] if ln else None,
            "complaint_type": "SERVICE",
            "complaint_description": desc,
            "employee_id": "E120",
            "employee_name": "EMPLOYEE E120",
            "complaint_closure_date": d + timedelta(days=12),
            "upheld_flag": False,
        }
        row.update(kw)
        return self.b.add("complaints", row)

    def new_loan(
        self,
        lan: str,
        cust: dict,
        branch: str,
        product: str,
        dd: date,
        amt: Decimal,
        mode: str = "BANK_TRANSFER",
        old_lan: str | None = None,
        paying: bool = False,
    ) -> None:
        """A loan added by a plant: register, portfolio rows to the period end and its fee."""
        self.b.add(
            "disbursements",
            {
                "lan": lan,
                "customer_id": cust["customer_id"],
                "branch_code": branch,
                "product_type": product,
                "disbursement_date": dd,
                "disbursement_amount": amt,
                "disbursement_mode": mode,
                "old_lan": old_lan,
            },
        )
        self.b.add(
            "charges",
            {
                "lan": lan,
                "charge_type": "PROCESSING_FEE",
                "charge_date": dd,
                "charge_amount": d2(amt / 100),
                "gst_amount": d2(amt / 100 * Decimal("0.18")),
                "waiver_amount": d2(0),
                "refund_amount": d2(0),
            },
        )
        first_due = add_months(dd, 1)
        for m in MONTHS:
            if m < month_end(dd):
                continue
            dpd = 0 if paying or m < first_due else (m - first_due).days
            self.b.add(
                "portfolio",
                {
                    "report_month": m,
                    "lan": lan,
                    "customer_id": cust["customer_id"],
                    "branch_code": branch,
                    "branch_name": f"BRANCH {branch[2:]}",
                    "state": _state(branch),
                    "product_type": product,
                    "disbursement_date": dd,
                    "disbursement_amount": amt,
                    "closing_pos": amt,
                    "dpd": dpd,
                    "asset_class": "NPA" if dpd > 90 else "STANDARD",
                    "write_off_flag": False,
                },
            )
        self.loans[lan] = {"lan": lan, "customer": cust, "branch_code": branch}
        self.used.add(lan)

    # ---------------------------------------------------------------- plants

    def run(self) -> None:  # noqa: C901, PLR0915 - one block per plant
        b = self.b
        custs = b.custs  # type: ignore[attr-defined]

        # DCI-02 exact duplicate receipt, and a near duplicate under a new ID.
        r = self.pick_receipt(
            lambda r: r["dpd_month_start"] == 0 and r["receipt_date"] >= date(2026, 6, 1)
        )
        b.add("collections", dict(r))
        b.plant("DCI-02", f"collections|{r['receipt_id']}", "same receipt twice")
        r2 = self.pick_receipt(
            lambda r: r["dpd_month_start"] == 0 and r["receipt_date"] >= date(2026, 6, 1)
        )
        dup = self.receipt(
            r2["lan"],
            r2["receipt_date"],
            r2["collection_amount"],
            principal_collected=r2["principal_collected"],
            interest_collected=r2["interest_collected"],
            branch_code=r2["branch_code"],
        )
        b.plant("DCI-02", r2["lan"], "near-duplicate receipt under a new ID")
        b.touch(
            f"MFI|{month_end(r['receipt_date'])}",
            f"BMS|{month_end(r['receipt_date'])}",
            f"BSS|{month_end(r['receipt_date'])}",
            f"OTHER|{month_end(r['receipt_date'])}",
            dup["receipt_id"],
        )

        # DCI-03 product code not on the allowed list.
        ln = self.pick_loan(lambda x: x["product_type"] == "MFI" and len(_pf(b, x["lan"])) > 4)
        rows = _pf(b, ln["lan"])
        rows[-1]["product_type"] = "XYZ"
        b.plant("DCI-03", "portfolio.product_type|value not allowed", ln["lan"])
        # the roll-forward follows the loan's latest product, so its last two months move
        b.touch(*(f"MFI|{r['report_month']}" for r in rows[-2:]))
        b.touch(ln["lan"])

        # CRC-01 receipt on a loan that is not in the portfolio.
        self.receipt("L9999999", date(2026, 8, 12), d2(2500))
        b.plant("CRC-01", "collections|L9999999", "receipt with no loan")

        # CRC-02 disbursed loan with no processing fee row.
        ln = self.pick_loan(
            lambda x: date(2026, 5, 1) <= x["disbursement_date"] <= date(2026, 12, 31)
        )
        b.rows["charges"] = [c for c in b.rows["charges"] if c["lan"] != ln["lan"]]
        b.plant("CRC-02", ln["lan"], "no processing fee row")

        # Complaints in Q2 (Jul-Sep 2026): raise the quarter's complaints % (ATC-11).
        q2 = date(2026, 7, 1)
        ln = self.pick_loan(
            lambda x: x["disbursement_date"] < date(2026, 6, 1) and x["behaviour"] == "good"
        )
        c = self.complaint(
            "BANK",
            date(2026, 8, 10),
            ln["lan"],
            "Loan not taken by me, someone else took it in my name",
            complaint_type="QUERY",
            employee_id="E130",
            employee_name="EMPLOYEE E130",
        )
        e = f"BANK|{c['complaint_id']}"
        for ref in ("CRC-03", "FSB-11", "DBR-04", "FSB-02"):
            b.plant(ref, e, "bank-only complaint of a loan not taken")

        # FBF-12 / FEF-09 / FEF-10: one employee closing complaints in a day as not upheld.
        for i in range(5):
            ln = self.pick_loan(lambda x: x["disbursement_date"] < q2)
            d = weekday(q2 + timedelta(days=10 + 9 * i))
            self.complaint(
                "BFIL",
                d,
                ln["lan"],
                "Delay in getting loan statement",
                employee_id="E999",
                employee_name="EMPLOYEE E999",
                complaint_closure_date=d,
                upheld_flag=False,
            )
        for ref in ("FBF-12", "FEF-09", "FEF-10"):
            b.plant(ref, "E999", "quick closures")

        # FEF-01 / FEF-07 / DBR-04: written-off customers who say they paid.
        wo = [e["lan"] for e in b.rows["loan_events"] if e["event_type"] == "WRITE_OFF"]
        picked = 0
        for lan in wo:
            if picked == 2 or lan in self.used:
                continue
            d = date(2026, 9, 15) if picked == 0 else date(2026, 9, 22)
            if any(d - timedelta(days=30) <= r["receipt_date"] <= d for r in _receipts(b, lan)):
                continue
            self.used.add(lan)
            c = self.complaint(
                "BFIL",
                d,
                lan,
                "Paid cash to collection staff but not credited",
                complaint_type="COLLECTION",
                employee_id="E777",
                employee_name="EMPLOYEE E777",
            )
            for ref in ("FEF-01", "FEF-07", "DBR-04"):
                b.plant(ref, f"BFIL|{c['complaint_id']}", "paid but not credited")
            picked += 1
        b.plant("FEF-01", "E777", "employee named twice")
        b.plant("FEF-10", "E777", "employee in FEF-01 and FEF-07")
        b.touch("E777")

        # DTL-01 receipt before the loan was disbursed.
        ln = self.pick_loan(
            lambda x: x["disbursement_date"] >= date(2026, 6, 1) and _receipts(b, x["lan"])
        )
        r = min(_receipts(b, ln["lan"]), key=lambda r: r["receipt_date"])
        r["receipt_date"] = weekday(ln["disbursement_date"] - timedelta(days=5))
        b.plant("DTL-01", r["receipt_id"], "receipt before disbursement")
        b.touch(*(f"{p}|{month_end(r['receipt_date'])}" for p in ("MFI", "BMS", "BSS", "OTHER")))

        # DTL-02 / FEF-05: one agent's withdrawals at night.
        accts = [
            a
            for a in b.rows["accounts_opened"]
            if a["agent_id"] == "AG030" and a["account_type"] == "SA"
        ]
        for i in range(12 if accts else 0):  # enough to stand out in a small book too
            self._txn(
                accts[i % len(accts)],
                weekday(date(2026, 10, 5) + timedelta(days=3 * i)),
                "WITHDRAWAL",
                d2(1000),
                "23:40:00",
            )
        b.plant("DTL-02", "AG030", "night withdrawals")
        b.plant("FEF-05", "AG030", "night withdrawals")

        # ATC-04 / FSB-08 charge type the contract does not name.
        ln = self.pick_loan(lambda x: x["disbursement_date"] >= date(2026, 5, 1))
        b.add(
            "charges",
            {
                "lan": ln["lan"],
                "charge_type": "MISC_INCOME",
                "charge_date": date(2026, 9, 14),
                "charge_amount": d2(750),
                "gst_amount": d2(135),
                "waiver_amount": d2(0),
                "refund_amount": d2(0),
            },
        )
        b.plant("ATC-04", ln["lan"], "unknown charge type")
        b.plant("FSB-08", f"{ln['lan']}|MISC_INCOME|2026-09-14", "unknown charge type")

        # ATC-05 / FBF-08 account closed 10 days after opening, no transaction.
        c0 = custs[5]
        b.add(
            "accounts_opened",
            {
                "account_number_masked": "XXXXXX599999",
                "customer_id": c0["customer_id"],
                "branch_code": c0["branch_code"],
                "account_type": "SA",
                "account_opening_date": date(2026, 8, 3),
                "opening_amount": d2(500),
                "account_closure_date": date(2026, 8, 13),
                "renewal_flag": False,
                "agent_id": "AG031",
            },
        )
        b.plant("ATC-05", "XXXXXX599999", "closed in 10 days")
        b.plant("FBF-08", "XXXXXX599999", "closed in 10 days, no transaction")

        # ATC-07 one account, five withdrawals in a day.
        a = next(
            a
            for a in b.rows["accounts_opened"]
            if a["account_type"] == "SA" and a["agent_id"] == "AG012"
        )
        ids = [
            self._txn(a, date(2026, 11, 17), "WITHDRAWAL", d2(400), "11:05:00")["transaction_id"]
            for _ in range(5)
        ]
        b.plant(
            "ATC-07", f"{a['account_number_masked']}|2026-11-17|WITHDRAWAL", "split withdrawals"
        )
        b.plant(
            "DCI-02", f"cash_transactions (near duplicate)|{','.join(ids)}", "split withdrawals"
        )

        # ATC-08 policy with no linked loan.
        b.add(
            "insurance",
            {
                "policy_number": "P9999999",
                "lan": None,
                "customer_id": custs[7]["customer_id"],
                "insurance_type": "HOSPICASH",
                "insurance_date": date(2026, 10, 9),
                "policy_cancellation_date": None,
            },
        )
        b.plant("ATC-08", "P9999999", "no linked loan")

        # ATC-09 OTHER product disbursed before the new-product launch date.
        ln = self.pick_loan(
            lambda x: x["product_type"] == "OTHER" and x["disbursement_date"] < date(2026, 3, 1)
        )
        old = date(2025, 11, 10)
        for row in _pf(b, ln["lan"]):
            row["disbursement_date"] = old
        for row in b.rows["disbursements"]:
            if row["lan"] == ln["lan"]:
                row["disbursement_date"] = old
        b.plant("ATC-09", ln["lan"], "old product at the new rate")
        # the roll-forward no longer sees its disbursement in the month it came in
        b.touch(f"{ln['product_type']}|{month_end(ln['disbursement_date'])}")

        # RFR-01 loans appear without a disbursement (portfolio only).
        c1 = custs[11]
        for m in MONTHS:
            if m >= date(2026, 10, 31):
                b.add(
                    "portfolio",
                    {
                        "report_month": m,
                        "lan": GHOST_LAN,
                        "customer_id": c1["customer_id"],
                        "branch_code": c1["branch_code"],
                        "branch_name": f"BRANCH {c1['branch_code'][2:]}",
                        "state": _state(c1["branch_code"]),
                        "product_type": "MFI",
                        "disbursement_date": date(2024, 1, 15),
                        "disbursement_amount": d2(95000),
                        "closing_pos": d2(90000),
                        "dpd": 0,
                        "asset_class": "STANDARD",
                        "write_off_flag": False,
                    },
                )
        b.plant("RFR-01", "MFI|2026-10-31", "loan appears with no disbursement")
        b.touch(c1["customer_id"])  # its 2024 disbursement date predates the customer
        b.touch(GHOST_LAN)

        # RFR-03 / FSB-06 transfer of a small paying loan that stays in the book.
        ln = self.pick_loan(
            lambda x: (
                x["behaviour"] == "good"
                and x["product_type"] == "MFI"
                and any(
                    r["report_month"] == date(2026, 8, 31) and r["closing_pos"] < 25000
                    for r in _pf(b, x["lan"])
                )
                and len(_pf(b, x["lan"])) > 8
            )
        )
        pos = next(
            r["closing_pos"] for r in _pf(b, ln["lan"]) if r["report_month"] == date(2026, 8, 31)
        )
        b.add(
            "loan_events",
            {
                "lan": ln["lan"],
                "event_type": "TRANSFER",
                "event_date": date(2026, 8, 20),
                "event_amount": pos,
                "dpd_before_event": 0,
                "approver_id": "E905",
            },
        )
        b.plant("RFR-03", ln["lan"], "transferred loan still in Standard AUM")
        b.plant("FSB-06", ln["lan"], "transferred loan reappears")
        b.touch("MFI|2026-08-31", "E905")

        # RFR-04 customers in the master with no loan at a quarter end.
        for i in range(40):
            b.add(
                "customer_master",
                {
                    "report_month": date(2026, 12, 31),
                    "customer_id": f"CX{i:05d}",
                    "customer_name": f"EXTRA {i}",
                    "kyc_type": "AADHAAR",
                    "kyc_number_masked": f"XXXX-XXXX-9{i:07d}",
                    "mobile_number_masked": f"XXXXXX9{i:05d}",
                    "bank_account_number_masked": f"XXXXXXXX9{i:06d}",
                    "branch_code": "BR001",
                    "customer_creation_date": date(2026, 12, 1),
                    "customer_status": "ACTIVE",
                    "household_id": f"HX{i:05d}",
                },
            )
        b.plant("RFR-04", "2026-12-31", "customers with no loan")

        # INT-01 split does not add up.
        r = self.pick_receipt(lambda r: r["dpd_month_start"] == 0 and r["interest_collected"] > 0)
        r["interest_collected"] = r["interest_collected"] + 100
        b.plant("INT-01", r["receipt_id"], "split does not add up")

        # NPA-01 loan above 90 DPD tagged STANDARD.
        ln = self.pick_loan(
            lambda x: any(r["dpd"] > 90 and not r["write_off_flag"] for r in _pf(b, x["lan"]))
        )
        row = next(r for r in _pf(b, ln["lan"]) if r["dpd"] > 90 and not r["write_off_flag"])
        row["asset_class"] = "STANDARD"
        b.plant("NPA-01", ln["lan"], "NPA tagged STANDARD")

        # NPA-02 / FSB-03 / FBF-04 quarter-end cure without cash.
        def qe_case(x):
            rows = {r["report_month"]: r for r in _pf(b, x["lan"])}
            n, d_, j = (
                rows.get(date(2026, 11, 30)),
                rows.get(date(2026, 12, 31)),
                rows.get(date(2027, 1, 31)),
            )
            return (
                n
                and d_
                and j
                and 30 < n["dpd"] < 150
                and j["dpd"] > n["dpd"]
                and not d_["write_off_flag"]
                and not any(
                    month_end(r["receipt_date"]) == date(2026, 12, 31)
                    for r in _receipts(b, x["lan"])
                )
            )

        ln = self.pick_loan(qe_case)
        row = next(r for r in _pf(b, ln["lan"]) if r["report_month"] == date(2026, 12, 31))
        row["dpd"], row["asset_class"] = 0, "STANDARD"
        b.plant("NPA-02", f"{ln['lan']}|2026-12-31", "cure without cash")
        b.plant("FSB-03", ln["lan"], "quarter-end window dressing")
        b.plant("FBF-04", ln["lan"], "DPD jumps after the quarter end")

        # NPA-03 / FSB-01 / FBF-03 evergreening through a new loan to the same customer.
        def ever(x):
            rows = {r["report_month"]: r for r in _pf(b, x["lan"])}
            o = rows.get(date(2026, 10, 31))
            return (
                x["behaviour"] == "default"
                and o
                and 90 < o["dpd"] <= 180
                and not o["write_off_flag"]
            )

        ln = self.pick_loan(ever)
        oct_row = next(r for r in _pf(b, ln["lan"]) if r["report_month"] == date(2026, 10, 31))
        pos = oct_row["closing_pos"]
        new_amt = d2(pos * Decimal("1.1"))
        self.new_loan(
            EVERGREEN_LAN,
            ln["customer"],
            ln["branch_code"],
            ln["product_type"],
            date(2026, 11, 5),
            new_amt,
            paying=True,
        )
        rc = self.receipt(
            ln["lan"],
            date(2026, 11, 7),
            pos,
            dpd_month_start=oct_row["dpd"],
            dpd_bucket="91-180",
            branch_code=ln["branch_code"],
        )
        b.rows["portfolio"] = [
            r
            for r in b.rows["portfolio"]
            if not (r["lan"] == ln["lan"] and r["report_month"] >= date(2026, 11, 30))
        ]
        b.rows["loan_events"] = [e for e in b.rows["loan_events"] if e["lan"] != ln["lan"]]
        b.rows["collections"] = [
            r
            for r in b.rows["collections"]
            if not (r["lan"] == ln["lan"] and r["receipt_date"] > date(2026, 11, 7))
        ]
        b.plant("NPA-03", ln["lan"], "repaid from a new loan")
        b.plant("FSB-01", ln["lan"], "repaid from a new loan")
        b.plant("FBF-03", rc["receipt_id"], "collection from a new loan")
        b.touch(EVERGREEN_LAN)

        # COL-01 / FBF-04 receipt put in a higher DPD bucket than the portfolio supports.
        r = self.pick_receipt(
            lambda r: 61 <= r["dpd_month_start"] <= 90 and not r["write_off_flag"],
            lambda r: 31 <= r["dpd_month_start"] <= 90 and not r["write_off_flag"],
        )
        r["dpd_month_start"], r["dpd_bucket"] = 200, "181-360"
        b.plant("COL-01", r["receipt_id"], "bucket above the portfolio")
        b.plant("FBF-04", r["receipt_id"], "aged past 180")

        # COL-03 / FSB-04 / FEF-06 quarter-end receipt reversed and not reposted.
        cands = [
            r
            for r in b.rows["collections"]
            if 60 < r["dpd_month_start"] <= 90
            and r["lan"] not in self.used
            and not r["write_off_flag"]
        ]
        r = cands[0] if cands else self.pick_receipt(lambda r: r["dpd_month_start"] == 0)
        self.used.add(r["lan"])
        moved_from = month_end(r["receipt_date"])
        r["receipt_date"], r["reversal_flag"] = date(2026, 9, 29), True
        if r["dpd_month_start"] <= 60:
            r["dpd_month_start"], r["dpd_bucket"] = 75, "61-90"
        b.plant("COL-03", r["receipt_id"], "month-end receipt reversed")
        b.plant("FSB-04", r["receipt_id"], "quarter-end receipt reversed")
        b.plant("FEF-06", r["receipt_id"], "not reposted")
        b.touch(
            r["lan"],
            *(
                f"{p}|{m}"
                for p in ("MFI", "BMS", "BSS", "OTHER")
                for m in ("2026-09-30", moved_from)
            ),
        )

        # COL-04 recovery 10 days after write-off.
        ev = next(
            e
            for e in b.rows["loan_events"]
            if e["event_type"] == "WRITE_OFF"
            and e["lan"] not in self.used
            and e["event_date"] < date(2027, 2, 1)
        )
        self.used.add(ev["lan"])
        rc = self.receipt(
            ev["lan"],
            weekday(ev["event_date"] + timedelta(days=10)),
            d2(1500),
            write_off_flag=True,
            dpd_month_start=200,
            dpd_bucket="181-360",
        )
        b.plant("COL-04", ev["lan"], "recovery soon after write-off")
        b.touch(*(f"{p}|{month_end(rc['receipt_date'])}" for p in ("MFI", "BMS", "BSS", "OTHER")))

        # DBR-01 / FEF-03 three unrelated customers share one bank account.
        trio = []
        seen = set()
        for c in custs[40:300]:
            if c["household_id"] not in seen:
                trio.append(c)
                seen.add(c["household_id"])
            if len(trio) == 3:
                break
        for c in trio:
            c["bank_account_number_masked"] = SHARED_ACCOUNT
        for row in b.rows["customer_master"]:
            if row["customer_id"] in {c["customer_id"] for c in trio}:
                row["bank_account_number_masked"] = SHARED_ACCOUNT
        b.plant("DBR-01", f"bank_account|{SHARED_ACCOUNT}", "shared account")
        b.plant("FEF-03", f"bank_account|{SHARED_ACCOUNT}", "shared account")
        b.touch(*(c["customer_id"] for c in trio))

        # DBR-02 burst of disbursements at a month end, none paying.
        br4 = [c for c in custs if c["branch_code"] == "BR004"]
        for i in range(6):
            self.new_loan(
                f"L66000{i:02d}", br4[i], "BR004", "MFI", date(2026, 10, 29 + i % 3), d2(40000)
            )
            b.touch(f"L66000{i:02d}")
        b.plant("DBR-02", "BR004|2026-10-31", "month-end burst")

        # DBR-03 / FBF-10 one branch cancels policies within days.
        n = 0
        for p in b.rows["insurance"]:
            ln = self.loans.get(p["lan"] or "")
            if ln and ln["branch_code"] == "BR007" and n < 6:
                p["policy_cancellation_date"] = p["insurance_date"] + timedelta(days=20)
                n += 1
        b.plant("DBR-03", "BR007", "early policy cancellations")
        b.plant("FBF-10", "BR007", "early policy cancellations")

        # FBF-01 / FSB-02 ghost borrower: created the day of a cash loan, never pays.
        ghost = {
            "customer_id": "CGHOST01",
            "customer_name": "GHOST ONE",
            "kyc_type": "VOTER_ID",
            "kyc_number_masked": "XXXX-XXXX-GHOST001",
            "mobile_number_masked": "XXXXXXGH01",
            "bank_account_number_masked": "XXXXXXXXGHOST01",
            "branch_code": "BR014",
            "household_id": "HGHOST01",
            "customer_creation_date": date(2026, 10, 15),
        }
        for m in MONTHS:
            if m >= date(2026, 10, 31):
                b.add("customer_master", {**ghost, "report_month": m, "customer_status": "ACTIVE"})
        self.new_loan(
            GHOST_BORROWER_LAN, ghost, "BR014", "MFI", date(2026, 10, 15), d2(50000), mode="CASH"
        )
        b.plant("FBF-01", GHOST_BORROWER_LAN, "ghost borrower")
        b.plant("FSB-02", GHOST_BORROWER_LAN, "no consent signs")

        # FBF-02 staff-funded one-instalment cash receipts in one branch on one day.
        m0, m1 = date(2026, 10, 31), date(2026, 11, 30)
        lans = []
        for ln in b.loans:  # type: ignore[attr-defined]
            rows = {r["report_month"]: r for r in _pf(b, ln["lan"])}
            if ln["lan"] in self.used or m0 not in rows or m1 not in rows:
                continue
            if (
                31 <= rows[m0]["dpd"] <= 90
                and rows[m1]["dpd"] > 30
                and not rows[m1]["write_off_flag"]
            ):
                lans.append((ln, rows[m0]["dpd"]))
            if len(lans) == 10:
                break
        for ln, dpd in lans:
            self.used.add(ln["lan"])
            emi = d2(ln["disbursement_amount"] / 24)
            self.receipt(
                ln["lan"],
                date(2026, 11, 27),
                emi,
                principal_collected=d2(0),
                interest_collected=emi,
                dpd_month_start=dpd,
                dpd_bucket="0-60" if dpd <= 60 else "61-90",
                branch_code="BR013",
            )
        if len(lans) == 10:
            b.plant("FBF-02", "BR013|2026-11-27", "staff-funded instalments")

        # FBF-05 receipts moved from the Bank's agency to BFIL.
        # A receipt over 90 DPD collected by the Bank's agency is split, and the second half
        # (two days later) is booked as collected by BFIL; totals are unchanged.
        r = self.pick_receipt(
            lambda r: (
                r["collected_by"] == "BANK_AGENCY"
                and r["dpd_month_start"] > 90
                and not r["reversal_flag"]
                and r["receipt_date"].day <= 20
            )
        )
        ln = self.loans[r["lan"]]
        half_p, half_i = d2(r["principal_collected"] / 2), d2(r["interest_collected"] / 2)
        rest = {
            k: r[k] for k in ("dpd_month_start", "dpd_bucket", "write_off_flag", "collection_mode")
        }
        self.receipt(
            r["lan"],
            weekday(r["receipt_date"] + timedelta(days=2)),
            half_p + half_i,
            principal_collected=half_p,
            interest_collected=half_i,
            collected_by="BFIL",
            branch_code=r["branch_code"],
            **rest,
        )
        r["principal_collected"] -= half_p
        r["interest_collected"] -= half_i
        r["collection_amount"] = r["principal_collected"] + r["interest_collected"]
        b.plant("FBF-05", ln["lan"], "agency relabelled")

        # FBF-06 register date moved across a month end.
        ln = self.pick_loan(
            lambda x: x["disbursement_date"].day <= 8 and x["disbursement_date"] >= date(2026, 4, 1)
        )
        for row in b.rows["disbursements"]:
            if row["lan"] == ln["lan"]:
                row["disbursement_date"] = ln["disbursement_date"] - timedelta(days=10)
        b.plant("FBF-06", ln["lan"], "date moved across month end")
        # when that is another month, the roll-forward misses its disbursement
        b.touch(f"{ln['product_type']}|{month_end(ln['disbursement_date'])}")

        # FBF-07 MFI loan relabelled BSS from October.
        ln = self.pick_loan(
            lambda x: x["product_type"] == "MFI" and len(_pf(b, x["lan"])) == len(MONTHS)
        )
        for row in _pf(b, ln["lan"]):
            if row["report_month"] >= date(2026, 10, 31):
                row["product_type"] = "BSS"
        b.plant("FBF-07", ln["lan"], "relabelled to BSS")
        b.touch("MFI|2026-10-31", "BSS|2026-10-31")

        # FBF-09 round trips by one agent.
        a = next(
            a
            for a in b.rows["accounts_opened"]
            if a["agent_id"] == "AG040" and a["account_type"] == "SA"
        )
        for i in range(10):
            d = weekday(date(2026, 11, 2) + timedelta(days=2 * i))
            amt = d2(2000 + 100 * i)
            self._txn(a, d, "DEPOSIT", amt, "10:00:00")
            self._txn(a, d, "WITHDRAWAL", amt, "16:00:00")
        b.plant("FBF-09", "AG040|2026-11-30", "round trips")

        # FBF-11 / FSB-08 / CRC-01 a second processing fee, and a charge with no loan.
        ln = self.pick_loan(
            lambda x: (
                x["disbursement_date"] >= date(2026, 5, 1)
                and any(c["lan"] == x["lan"] for c in b.rows["charges"])
            )
        )
        c = next(c for c in b.rows["charges"] if c["lan"] == ln["lan"])
        b.add("charges", {**c, "charge_date": c["charge_date"] + timedelta(days=1)})
        b.plant("FBF-11", ln["lan"], "two processing fees")
        b.add(
            "charges",
            {
                "lan": NO_REGISTER_LAN,
                "charge_type": "PROCESSING_FEE",
                "charge_date": date(2026, 11, 3),
                "charge_amount": d2(600),
                "gst_amount": d2(108),
                "waiver_amount": d2(0),
                "refund_amount": d2(0),
            },
        )
        b.plant("FBF-11", NO_REGISTER_LAN, "charge with no disbursement")
        b.plant(
            "FSB-08", f"{NO_REGISTER_LAN}|PROCESSING_FEE|2026-11-03", "charge with no disbursement"
        )
        b.plant("CRC-01", f"charges|{NO_REGISTER_LAN}", "charge with no loan")

        # FSB-05 / RFR-03 reschedule resets DPD to 0.
        def resched(x):
            rows = {r["report_month"]: r for r in _pf(b, x["lan"])}
            o = rows.get(date(2026, 9, 30))
            return x["behaviour"] == "late" and not x["cure"] and o and 60 < o["dpd"] < 150

        ln = self.pick_loan(resched)
        dpd = next(r["dpd"] for r in _pf(b, ln["lan"]) if r["report_month"] == date(2026, 9, 30))
        pos = next(
            r["closing_pos"] for r in _pf(b, ln["lan"]) if r["report_month"] == date(2026, 9, 30)
        )
        b.add(
            "loan_events",
            {
                "lan": ln["lan"],
                "event_type": "RESCHEDULE",
                "event_date": date(2026, 10, 12),
                "event_amount": pos,
                "dpd_before_event": dpd,
                "approver_id": "E906",
            },
        )
        for row in _pf(b, ln["lan"]):
            if row["report_month"] >= date(2026, 10, 31):
                row["dpd"], row["asset_class"] = 0, "STANDARD"
        b.plant("FSB-05", ln["lan"], "reschedule reset DPD")
        b.plant("RFR-03", ln["lan"], "reschedule reset DPD")
        b.touch(f"{ln['lan']}|2026-10-31")

        # FSB-06 write-off at 120 DPD.
        def early_wo(x):
            rows = {r["report_month"]: r for r in _pf(b, x["lan"])}
            o = rows.get(date(2026, 11, 30))
            return (
                x["behaviour"] == "default"
                and o
                and 91 <= o["dpd"] < 150
                and not o["write_off_flag"]
            )

        def late_wo(x):  # fallback for small books: any default loan past due in November
            rows = {r["report_month"]: r for r in _pf(b, x["lan"])}
            o = rows.get(date(2026, 11, 30))
            return (
                x["behaviour"] == "default"
                and o
                and 31 <= o["dpd"] < 150
                and not o["write_off_flag"]
            )

        ln = self.pick_loan(early_wo, late_wo)
        nov = next(r for r in _pf(b, ln["lan"]) if r["report_month"] == date(2026, 11, 30))
        b.rows["loan_events"] = [e for e in b.rows["loan_events"] if e["lan"] != ln["lan"]]
        b.add(
            "loan_events",
            {
                "lan": ln["lan"],
                "event_type": "WRITE_OFF",
                "event_date": date(2026, 12, 18),
                "event_amount": nov["closing_pos"],
                "dpd_before_event": nov["dpd"] + 18 if nov["dpd"] >= 91 else 120,
                "approver_id": "E907",
            },
        )
        for r in _pf(b, ln["lan"]):
            if r["report_month"] >= date(2026, 12, 31):
                r["write_off_flag"] = True
        b.plant("FSB-06", ln["lan"], "written off below 180 DPD")

        # FSB-07 / INT-01 interest-only receipt of mode OTHER on a written-off loan.
        ev = min(
            (
                e
                for e in b.rows["loan_events"]
                if e["event_type"] == "WRITE_OFF" and e["lan"] not in self.used
            ),
            key=lambda e: e["event_date"],
        )
        self.used.add(ev["lan"])
        rc = self.receipt(
            ev["lan"],
            weekday(min(ev["event_date"] + timedelta(days=70), date(2027, 3, 24))),
            d2(1500),
            principal_collected=d2(0),
            interest_collected=d2(1500),
            write_off_flag=True,
            collection_mode="OTHER",
            dpd_month_start=250,
            dpd_bucket="181-360",
        )
        b.plant("FSB-07", rc["receipt_id"], "interest without cash")
        b.plant("INT-01", rc["receipt_id"], "interest share on written-off loan")

        # FSB-09 quarter-end deposit withdrawn in the new quarter.
        a = next(
            a
            for a in b.rows["accounts_opened"]
            if a["account_type"] == "SA" and a["agent_id"] == "AG021"
        )
        self._txn(a, date(2026, 12, 29), "DEPOSIT", d2(50000), "12:00:00")
        self._txn(a, date(2027, 1, 4), "WITHDRAWAL", d2(48000), "12:00:00")
        b.plant("FSB-09", a["account_number_masked"], "window dressing")

        # FSB-10 one household with POS above the limit.
        latest = {
            r["customer_id"]: r
            for r in b.rows["portfolio"]
            if r["report_month"] == MONTHS[-1]
            and not r["write_off_flag"]
            and r["closing_pos"] > 30000
        }
        members = [c for c in custs if c["customer_id"] in latest][200:212]
        for c in members:
            c["household_id"] = HOUSEHOLD
        ids = {c["customer_id"] for c in members}
        for row in b.rows["customer_master"]:
            if row["customer_id"] in ids:
                row["household_id"] = HOUSEHOLD
        b.plant("FSB-10", HOUSEHOLD, "household above the limit")
        b.touch(*ids)

        # FEF-04 one branch paying out loans in cash.
        n = 0
        for row in b.rows["disbursements"]:
            ln = self.loans.get(row["lan"])
            if ln and row["branch_code"] == "BR016" and ln.get("behaviour") == "good" and n < 8:
                row["disbursement_mode"] = "CASH"
                n += 1
        b.plant("FEF-04", "BR016", "cash payouts")

        # FEF-08 refund complaint on a cancelled policy.
        p = next(
            p
            for p in b.rows["insurance"]
            if p["lan"]
            and self.loans[p["lan"]]["branch_code"] == "BR002"
            and p["policy_cancellation_date"] is None
        )
        p["policy_cancellation_date"] = p["insurance_date"] + timedelta(days=95)
        c = self.complaint(
            "BFIL",
            p["insurance_date"] + timedelta(days=125),
            p["lan"],
            "Insurance money not returned after cancelling the policy",
        )
        b.plant("FEF-08", f"BFIL|{c['complaint_id']}", "refund not received")
        b.touch(f"BFIL|{c['complaint_id']}")

        # CTT-03 receipt dated after the year end.
        r = self.receipt(
            self.pick_loan(lambda x: x["behaviour"] == "good")["lan"], date(2027, 4, 3), d2(2200)
        )
        b.plant("CTT-03", r["receipt_id"], "after the year end")
        self.client_column_plants()

    def client_column_plants(self) -> None:
        """Cases in the additional columns of the client's Portfolio file."""
        b = self.b

        def paying(x: dict) -> bool:
            return x["behaviour"] == "good" and x["disbursement_date"] < date(2026, 8, 1)

        def loan(ref: str, note: str, **values) -> dict:
            ln = self.pick_loan(paying)
            for row in _pf(b, ln["lan"]):
                row.update(values)
            b.plant(ref, ln["lan"], note)
            return ln

        next(r for r in b.rows["portfolio"] if r["branch_code"] == "BR007")["branch_name"] = "OTHER"
        b.plant("DCI-04", "branch_code|BR007|branch_name", "one branch code, two names")
        loan("DTL-03", "sanctioned after it was disbursed", sanctioned_date=date(2026, 9, 1))
        loan("DTL-04", "maturity a year later than the tenure", maturity_date=date(2030, 3, 31))
        loan("DTL-05", "matured with no days past due", maturity_date=date(2026, 9, 30))
        loan("ATC-12", "balance above disbursed less paid", principal_paid=d2(90000))
        loan("INT-03", "interest paid above what the loan can earn", interest_paid=d2(75000))
        loan("NPA-06", "bucket above 90, DPD zero", dpd_bucketing="[>90]")
        loan("NPA-07", "tagged NPA, counted as Standard", npa_tagging_date=date(2026, 9, 1))

        # ATC-13 a small loan sold to an ARC that is still in the file at DPD 0.
        row = next(
            r for r in b.rows["portfolio"]
            if r["report_month"] == MONTHS[-1] and r["dpd"] == 0 and r["lan"] not in self.used
            and r["product_type"] == "MFI" and 1000 < r["closing_pos"] < 15000
        )  # fmt: skip
        row["book_status"] = "SOLD"
        b.plant("ATC-13", f"{MONTHS[-1]}|SOLD|MFI", "sold loan at DPD 0")
        b.touch(row["lan"], row["customer_id"])

        # DBR-07 a loan given after the customer's first loan was tagged NPA.
        mine: dict[str, list[dict]] = {}
        for ln in b.loans:  # type: ignore[attr-defined]
            if ln["behaviour"] == "good" and ln["lan"] not in self.used:
                mine.setdefault(ln["customer"]["customer_id"], []).append(ln)
        for cust, lns in mine.items():
            lns.sort(key=lambda x: x["disbursement_date"])
            gap = (lns[-1]["disbursement_date"] - lns[0]["disbursement_date"]).days
            if len(lns) == 2 and gap > 150 and all(_live_at_end(b, x["lan"]) for x in lns):
                for row in _pf(b, lns[0]["lan"]):
                    row["npa_tagging_date"] = lns[1]["disbursement_date"] - timedelta(days=20)
                b.plant("DBR-07", lns[1]["lan"], "loan after the customer was tagged NPA")
                b.touch(lns[0]["lan"], cust)
                break

        # DTL-06 one branch dates its loans on Sundays.
        n = 0
        for ln in b.loans:  # type: ignore[attr-defined]
            dd = ln["disbursement_date"]
            sunday = dd + timedelta(days=6 - dd.weekday())
            if (
                n < 6 and ln["branch_code"] == "BR009" and dd >= date(2026, 5, 1)
                and sunday.month == dd.month and ln["lan"] not in self.used
            ):  # fmt: skip
                n += 1
                b.touch(ln["lan"], ln["customer"]["customer_id"])
                for slug in ("portfolio", "disbursements"):
                    for row in b.rows[slug]:
                        if row["lan"] == ln["lan"]:
                            row["disbursement_date"] = sunday
        b.plant("DTL-06", "BR009", "loans dated on Sundays")

    def _txn(self, a: dict, d: date, kind: str, amt: Decimal, t: str) -> dict:
        n = len(self.b.rows["cash_transactions"]) + 900001
        return self.b.add(
            "cash_transactions",
            {
                "transaction_id": f"T{n}",
                "account_number_masked": a["account_number_masked"],
                "transaction_date": d,
                "transaction_time": t,
                "transaction_type": kind,
                "transaction_amount": amt,
                "transaction_status": "SUCCESS",
                "agent_id": a["agent_id"],
            },
        )


def _state(branch: str) -> str:
    from bcfee.synthetic import BRANCH_STATE

    return BRANCH_STATE[branch]


def plant_all(rng: random.Random, book: Book) -> None:
    Planter(rng, book).run()


def plant_control_totals(book: Book) -> None:
    """DCI-01: the Bank's system shows 3 more receipts for August 2026 than the file."""
    for r in book.rows["control_totals"]:
        if r["report_no"] == "4" and r["report_month"] == date(2026, 8, 31):
            r["record_count"] += 3
    book.plant("DCI-01", "4|2026-08-31", "receipts missing from the file")


def ledger_plants(book: Book):
    """Ledger misstatements: ``(delta by (month, code), zeroed (month, code), extra rows,
    codes whose estimates are always high)``."""
    delta = {
        (date(2026, 9, 30), "F1"): d2(80000),
        (date(2026, 11, 30), "F2"): d2(30000),
        (date(2026, 12, 31), "F5"): d2(26000),
    }
    for ref in ("ATC-01", "RFR-02", "CTT-01", "FBF-13"):
        book.plant(ref, "2026-09-30|F1", "F1 over-billed")
    book.plant("ATC-02", "2026-09-30|F1 performance", "F1 over-billed")
    book.plant("CTT-02", "2026-07-01|F1", "F1 over-billed")
    book.plant("CTT-02", "2026-10-01|F1", "F1 over-billed (reverses)")
    for ref in ("ATC-03", "RFR-02", "CTT-01"):
        book.plant(ref, "2026-11-30|F2", "F2 over-billed")
    book.plant("CTT-02", "2026-10-01|F2", "F2 over-billed")
    book.plant("CTT-02", "2027-01-01|F2", "F2 over-billed (reverses)")
    for ref in ("ATC-05", "ATC-06", "RFR-02", "CTT-01", "FBF-13"):
        book.plant(ref, "2026-12-31|F5", "F5 over-billed")
    book.plant("CTT-02", "2026-10-01|F5", "F5 over-billed")
    book.plant("CTT-02", "2027-01-01|F5", "F5 over-billed (reverses)")
    book.touch("2027-01-31|F5", "2027-01-31|F2", "2026-10-31|F1", "2026-12-31|F2", "2026-10-31|F2")
    zero = {(date(2026, 10, 31), "F9")}
    book.plant("ATC-11", "2026-07-01|F9", "clawback not deducted")
    book.touch("2026-10-31|F9")
    extra = [
        {
            "entry_id": "GLA90001",
            "fee_month": date(2027, 2, 28),
            "fee_code": "F4",
            "entry_type": "ADJUSTMENT",
            "entry_date": date(2027, 2, 28),
            "fee_amount": d2(40000),
        },
        {
            "entry_id": "GLC90002",
            "fee_month": date(2027, 2, 28),
            "fee_code": "F4",
            "entry_type": "CREDIT_NOTE",
            "entry_date": date(2027, 4, 20),
            "fee_amount": d2(-40000),
        },
    ]
    book.plant("FBF-13", "GLC90002", "credit note after the year end")
    book.plant("CTT-04", "F1", "estimates always high")
    book.plant("CTT-04", "F3", "estimates always high")
    return delta, zero, extra, {"F1", "F3"}
