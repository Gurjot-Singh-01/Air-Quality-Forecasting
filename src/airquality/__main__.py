"""Allow ``python -m airquality <command>``."""

from airquality.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
