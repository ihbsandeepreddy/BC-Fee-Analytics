"""Check engine: catalog parsing, placeholders, readiness, statuses and the Results layer."""

from __future__ import annotations

import json
import textwrap
from datetime import date

import pyarrow.parquet as pq
import pytest

from bcfee.checks import load_catalog, load_implementation, plan, run_checks
from bcfee.checks import sql as sqlkit
from bcfee.checks.catalog import parse_sql
from bcfee.intake import ingest_file
from bcfee.schemas import CheckStatus
from bcfee.storage import Engagement

from .conftest import PII_KEY, write_csv


def _spec(
    root, ref, kind="sql", builds_on=(), params=None, reports=("Disbursement register",), **extra
):
    slug = ref.lower().replace("-", "_")
    ext = "sql" if kind == "sql" else "py"
    d = {
        "ref": ref,
        "source_sheet": "A4A",
        "group": "T. Test",
        "title": f"Test {ref}",
        "entity": "lan",
        "amount_at_risk": None,
        "reports": [{"name": r} for r in reports],
        "builds_on": list(builds_on),
        "params": params or {},
        "severity": {},
        "judgment": {"automation": "full"},
        "impl": {"kind": kind, "file": f"checks/a4a/{slug}.{ext}", "status": "implemented"},
        **extra,
    }
    (root / "a4a").mkdir(parents=True, exist_ok=True)
    import yaml

    (root / "a4a" / f"{slug}.yaml").write_text(yaml.safe_dump(d), encoding="utf-8")
    return root / "a4a" / f"{slug}.{ext}"


@pytest.fixture
def loaded(tmp_path):
    e = Engagement.create(tmp_path / "eng")
    f = write_csv(
        tmp_path / "Disbursement register.csv",
        ["Loan Account No,Loan Amount,Disb Date", "L1,100,01-07-2026", "L2,250,02-07-2026"],
    )
    rec = ingest_file(e, f, date(2026, 12, 31), pii_key=PII_KEY)
    assert rec.status == "silver"
    return e


@pytest.fixture
def catalog(tmp_path):
    root = tmp_path / "checks"
    _spec(root, "T-01", params={"limit": {"default": None}}).write_text(
        textwrap.dedent(
            """\
            -- T-01 loans above a limit
            -- requires: disbursements
            -- param limit = 50
            -- severity High = actual > 200
            SELECT lan AS entity_id, disbursement_amount AS actual,
                   disbursement_amount AS amount_at_risk,
                   'above limit' AS reason
            FROM silver_disbursements WHERE disbursement_amount > {{limit}}
            """
        )
    )
    _spec(root, "T-02", kind="python").write_text(
        "from bcfee.checks.raw import DataNotAvailable\n\n"
        "def run(ctx):\n    raise DataNotAvailable('no such column')\n"
    )
    _spec(root, "T-03", reports=("Complaints registers",)).write_text(
        "SELECT lan AS entity_id FROM silver_complaints\n"
    )
    _spec(root, "T-04", builds_on=["T-01"]).write_text(
        "-- requires: disbursements\nSELECT lan AS entity_id FROM no_such_table\n"
    )
    _spec(root, "T-05")  # no implementation file
    return root


def test_sql_directives_and_placeholders(tmp_path):
    p = tmp_path / "x.sql"
    p.write_text(
        "-- requires: disbursements, complaints\n-- param tol = 1.5\n-- param m = {'A': 1}\n"
        "-- severity high = difference > 10\nSELECT 1\n"
    )
    impl = parse_sql(p)
    assert impl.requires == ["disbursements", "complaints"]
    assert impl.params == {"tol": 1.5, "m": {"A": 1}}
    assert impl.severity == {"high": "difference > 10"}
    assert sqlkit.render("x > {{tol}} AND d = {{d}}", {"tol": 1.5, "d": date(2026, 1, 2)}) == (
        "x > 1.5 AND d = DATE '2026-01-02'"
    )
    assert sqlkit.literal(["a", "b"]) == "['a', 'b']"
    assert sqlkit.literal(None) == "NULL"
    with pytest.raises(KeyError):
        sqlkit.render("{{missing}}", {})


def test_plan_orders_by_builds_on(catalog):
    specs = load_catalog(catalog, ("a4a",))
    order = plan(specs)
    assert order.index("T-01") < order.index("T-04")


def test_run_statuses_and_results(loaded, catalog):
    s = run_checks(loaded, sheets=("a4a",), catalog_root=catalog)
    st = {ref: r.status for ref, r in s.results.items()}
    assert st == {
        "T-01": CheckStatus.EXCEPTIONS,
        "T-02": CheckStatus.NOT_RUN,
        "T-03": CheckStatus.NOT_RUN,
        "T-04": CheckStatus.FAILED,
        "T-05": CheckStatus.NOT_STARTED,
    }
    assert "complaints" in s.results["T-03"].message
    assert s.flagged("T-01") == {"L1", "L2"}
    exc = pq.read_table(s.results_dir / "exceptions.parquet").to_pylist()
    sev = {x["entity_id"]: x["severity"] for x in exc}
    assert sev == {"L1": "Medium", "L2": "High"}
    assert json.loads(exc[0]["details"])["reason"] == "above limit"
    runs = {
        r["check_ref"]: r for r in pq.read_table(s.results_dir / "check_runs.parquet").to_pylist()
    }
    assert runs["T-01"]["population_count"] == 2
    assert json.loads(runs["T-01"]["parameters"])["limit"] == 50


def test_param_override_and_period(loaded, catalog):
    s = run_checks(
        loaded,
        ["T-01"],
        sheets=("a4a",),
        catalog_root=catalog,
        params={"T-01": {"limit": 150}},
        write=False,
    )
    assert s.flagged("T-01") == {"L2"}
    with pytest.raises(KeyError):
        run_checks(loaded, ["NOPE"], sheets=("a4a",), catalog_root=catalog, write=False)


def test_real_catalog_is_fully_implemented():
    specs = load_catalog(sheets=("a4a", "a4b"))
    assert len(specs) == 155
    assert sum(s.sheet == "A4A" for s in specs.values()) == 119
    for spec in specs.values():
        assert spec.impl_status == "implemented", spec.ref
        impl = load_implementation(spec)
        assert impl is not None, spec.ref
        assert impl.kind == spec.impl_kind, spec.ref


def test_cli_check_list_and_run(loaded, capsys):
    from bcfee.cli import main

    assert main(["check", "list", "--sheet", "a4a"]) == 0
    out = capsys.readouterr().out
    assert "DCI-03" in out and "implemented" in out
    assert (
        main(["check", "run", str(loaded.root), "--refs", "DCI-03,ATC-08", "--sheet", "a4a"]) == 0
    )
    out = capsys.readouterr().out
    assert "ATC-08" in out and "Not run, data not received" in out and "results:" in out
