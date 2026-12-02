#!/usr/bin/env python
"""Local production dashboard (Phase 10 / V5).  Run:  python dashboard/manage.py runserver 127.0.0.1:8000"""

import os
import sys
from pathlib import Path

if __name__ == "__main__":
    here = Path(__file__).resolve().parent
    sys.path.insert(0, str(here))
    sys.path.insert(0, str(here.parent / "src"))
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "ksf_dashboard.settings")
    from django.core.management import execute_from_command_line

    execute_from_command_line(sys.argv)
