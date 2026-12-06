"""Convenience launcher so ``python app.py`` works from a checkout."""

from qmaildesk.app import main

if __name__ == "__main__":
    raise SystemExit(main())
