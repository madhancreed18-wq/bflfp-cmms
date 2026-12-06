"""Preview of the CMMS + PR app on http://localhost:8770 with its own test data.

The data lives in %TEMP%\\bflfp_pr_preview (seed logins: admin1 ... / 1234), never in the real
data folder, and the scheduled jobs are off. Started by .claude/launch.json ("pr-preview").
"""
import os
import sys

ROOT = r"C:\xampp\htdocs\xampp\bflfp-cmms"
os.environ["BFLFP_DATA"] = os.path.join(os.environ.get("TEMP", ROOT), "bflfp_pr_preview")
os.environ["PORT"] = "8770"
os.environ["CMMS_PM_SCHED"] = "0"
os.environ["CMMS_AUTO_DAILY"] = "0"
os.environ.pop("DATABASE_URL", None)          # SQLite in the preview folder, not PostgreSQL
os.makedirs(os.environ["BFLFP_DATA"], exist_ok=True)
os.chdir(ROOT)
sys.path.insert(0, ROOT)

import uvicorn  # noqa: E402

uvicorn.run("server.app:create_app", factory=True, host="127.0.0.1", port=8770)
