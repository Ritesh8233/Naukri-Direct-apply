"""Server side of the daily Naukri checker: prints one job's check result (status, ticks)."""
import json
import sys

from app import db

con = db.connect()
r = con.execute("SELECT status,verify_state,nk_keyskills,nk_experience,last_attempt_at,verify_attempts FROM jobs WHERE id=?",
                (int(sys.argv[1]),)).fetchone()
print(json.dumps(dict(r) if r else None))
