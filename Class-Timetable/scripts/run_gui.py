"""便捷启动器：python scripts/run_gui.py"""

import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from scripts.sysu_course_gui.app import main  # noqa: E402

raise SystemExit(main())
