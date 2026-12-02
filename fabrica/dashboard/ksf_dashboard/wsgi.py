import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE.parent.parent / "src"))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "ksf_dashboard.settings")

from django.core.wsgi import get_wsgi_application  # noqa: E402

application = get_wsgi_application()
