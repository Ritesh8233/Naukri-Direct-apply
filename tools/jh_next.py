"""Server side of the daily Naukri checker: prints the next job whose Naukri page must be read, plus the
dashboard counts. Run on the VPS as user jobhunt:  PYTHONPATH=/opt/job-hunt/code python3 tools/jh_next.py [skip_id]"""
import json
import sys

from app import allocate, db, web

con = db.connect()
skip = int(sys.argv[1]) if len(sys.argv) > 1 else 0
allocate.allocate(con)
con.commit()
r = con.execute(f"SELECT id,url,title,company,target_group FROM jobs WHERE {web.CHECK_QUEUE} AND id!=? "
                f"ORDER BY {web.CHECK_ORDER} LIMIT 1", (web._retry_cutoff(), skip)).fetchone()
left = con.execute(f"SELECT COUNT(*) FROM jobs WHERE {web.CHECK_QUEUE}", (web._retry_cutoff(),)).fetchone()[0]
shown = {g: allocate.section_summary(con, g)["companies"] for g in allocate.TARGETS}
if r:
    db.set_setting(con, "check:last_next", r["id"])
    con.commit()
print(json.dumps({"job": dict(r) if r else None, "left": left, "shown": shown, "total": sum(shown.values()),
                  "target": allocate.DAILY_TOTAL}))
