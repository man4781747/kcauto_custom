"""Thin launcher for the kcauto_custom web UI server (the real code is in the ``web`` package next to this file).

From source (project root):  python kcauto/kcauto_web.py [options]
"""

from web.__main__ import main

if __name__ == "__main__":
    raise SystemExit(main())
