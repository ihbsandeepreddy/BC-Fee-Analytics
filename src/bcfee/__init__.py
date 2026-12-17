"""Lekhāparīkṣā · BC Fee Analytics: local-first analytics for auditing the fees a bank pays
its business correspondent (BC), built on the Lekhāparīkṣā loans analytics engine.

Packages:

* :mod:`bcfee.types`       business types and their physical DuckDB/Arrow types.
* :mod:`bcfee.dictionary`  The BC fee report list and standard column names as typed models.
* :mod:`bcfee.storage`     Engagement folder, Parquet layers, manifest and DuckDB catalog.
* :mod:`bcfee.schemas`     Fixed contracts shared between modules (check results).
* :mod:`bcfee.intake`      Load client reports, detect the report, map headers, type to Silver.
* :mod:`bcfee.feegrid`     The BC fee grid (F1 to F9) as data and SQL macros.
* :mod:`bcfee.checks`      The A4A analytics and A4B fraud programs as SQL, run by one engine.
* :mod:`bcfee.reporting`   Run read-back, dashboards' queries, Excel working papers, PDF.
* :mod:`bcfee.synthetic`   A synthetic BC book with planted cases, for demos and tests.
"""

__version__ = "1.0.0"
