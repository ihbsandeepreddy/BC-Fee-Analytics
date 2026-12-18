"""``python -m bcfee ...``: the same commands as the ``bcfee`` executable.

Use this where the ``bcfee.exe`` launcher is blocked (for example Windows Smart App
Control): ``python -m bcfee desktop --window`` opens the app.
"""

import sys

from bcfee.cli import main

if __name__ == "__main__":
    sys.exit(main())
