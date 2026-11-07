"""``python -m bloonsim.ui`` entry point.  [WS6]"""

from __future__ import annotations

import sys

if __name__ == "__main__":
    from bloonsim.ui.app import main

    sys.exit(main())
