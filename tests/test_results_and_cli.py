from datetime import date

import pyarrow as pa

from bcfee.cli import main
from bcfee.schemas import CHECK_RUNS_SCHEMA, EXCEPTIONS_SCHEMA, LINEAGE_COLUMNS, Severity, ddl
from bcfee.storage import Engagement, open_catalog

from .conftest import write_csv


def test_results_schemas_create_in_duckdb(con):
    con.execute(ddl("exceptions", EXCEPTIONS_SCHEMA))
    con.execute(ddl("check_runs", CHECK_RUNS_SCHEMA))
    cols = [r[0] for r in con.execute("DESCRIBE exceptions").fetchall()]
    assert cols[:4] == ["run_id", "check_ref", "entity_type", "entity_id"]
    assert {"amount_at_risk", "details", "as_on_date", "status"} <= set(cols)


def test_catalog_exposes_results_files(engagement, con):
    run = engagement.results_dir("r1")
    run.mkdir(parents=True)
    t = pa.Table.from_pylist(
        [
            {
                "run_id": "r1",
                "check_ref": "DCI-03",
                "entity_type": "lan",
                "entity_id": "L1",
                "severity": Severity.HIGH.value,
                "as_on_date": date(2026, 12, 31),
            }
        ],
        schema=EXCEPTIONS_SCHEMA,
    )
    import pyarrow.parquet as pq

    pq.write_table(t, run / "exceptions.parquet")
    c = open_catalog(engagement)
    assert c.execute("SELECT check_ref, entity_id FROM exceptions").fetchall() == [("DCI-03", "L1")]
    c.close()


def test_lineage_columns_order():
    assert list(LINEAGE_COLUMNS)[0] == "_load_id"
    assert "_row_no" in LINEAGE_COLUMNS


def test_cli_init_ingest_status(tmp_path, capsys):
    eng = tmp_path / "eng"
    assert main(["init", str(eng)]) == 0
    f = write_csv(tmp_path / "Disbursement register.csv", ["LAN,Loan Amount", "L1,100"])
    assert main(["ingest", str(eng), f, "--as-on-date", "2027-03-31"]) == 0
    assert main(["status", str(eng)]) == 0
    out = capsys.readouterr().out
    assert "disbursements" in out and "silver=1" in out
    assert "1 reports received, 12 not received" in out
    assert main(["dictionary", "show", "portfolio"]) == 0
    assert Engagement(eng.resolve()).manifest_path.exists()
