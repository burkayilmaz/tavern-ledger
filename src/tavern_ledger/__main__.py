"""Allow running with ``python -m tavern_ledger``."""

from tavern_ledger.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
