# Working on Lekhāparīkṣā · BC Fee Analytics

- Python >= 3.11, DuckDB, PyArrow, Pydantic. Install with `pip install -e ".[dev]"`.
- Before pushing: `ruff check src tests && ruff format --check src tests && pytest`.
- Contracts between modules are in `docs/INTERFACES.md`. Change them only on purpose and
  update that file in the same PR.
- `src/bcfee/dictionary/data/dictionary.yaml` is generated. Never edit it by hand; rebuild
  with `bcfee dictionary build --workbook <A4A xlsx> --fraud <A4B xlsx>`, then
  `bcfee catalog build` with the same files to refresh `checks/*/*.yaml`.
- `src/bcfee/feegrid/fee_grid.yaml` is the BC fee grid (F1 to F9); agree it to the signed BC
  agreement before changing a rate.
- Money is `DECIMAL(18,2)`, never float. Rates are percent (12.5 = 12.5%).
- Layer files are immutable; write new versions, never overwrite.
- Never commit client data, `.parquet`, `.duckdb` or `.xlsx` files. Tests use synthetic data.
- DuckDB 2.x: finish every `con.execute(...)` that returns rows with `fetchall()` before the
  next statement, and use `lambda x: ...` or list comprehensions instead of `x -> ...`.
- The UI is the React desktop app in `desktop/` (as in Loans Analytics), served by
  `bcfee.api` (`python -m bcfee desktop`, port 8512). Build it with `npm ci && npm run build`
  in `desktop/`; never commit `desktop/dist` or `node_modules`. Keep API changes in
  `docs/INTERFACES.md` section 5c.
