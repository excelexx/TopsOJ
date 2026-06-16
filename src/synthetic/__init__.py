"""Synthetic-data generation for TopsOJ load testing & benchmarking.

Modules:
    config    -- all tunable parameters (cohorts, distributions, targets)
    schema    -- DDL bootstrap (matches INSTALL.sh) + admin seed
    scoring   -- vendored dynamic-scoring curve (mirrors services.scoring)
    generate  -- the generator pipeline (build/top-up a database)
    validate  -- read-only integrity / authenticity / coherence report
    selftest  -- fast, DB-free invariant check of the generator logic
    run       -- CLI entrypoint

Quick start (from the ``src`` directory):
    python -m synthetic.selftest    # cheap logic smoke test (no database)
    python -m synthetic.run         # build/top-up database.db to the targets
"""

__all__ = ["config", "schema", "scoring", "generate", "validate", "selftest"]
