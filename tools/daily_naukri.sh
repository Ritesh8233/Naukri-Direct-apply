#!/bin/bash
# Daily Naukri run on the owner's PC (Windows Task Scheduler, 10:00 IST). Opens Naukri pages in the owner's
# own Chrome (Default profile, logged in) at a human pace; the Chrome extension reads Naukri's own ticks.
# Stops at the first sign of a CAPTCHA / login wall. Never bypasses anything. Target: 50 jobs on the dashboard.
LOG_DIR="/c/Ritesh8233/job-hunt-logs"; mkdir -p "$LOG_DIR"; LOG="$LOG_DIR/naukri-$(date +%Y-%m-%d).log"
exec >> "$LOG" 2>&1
echo "=== $(date) daily Naukri run ==="
SRV='cd /opt/job-hunt/code && sudo -u jobhunt env JOBHUNT_HOME=/opt/job-hunt PYTHONPATH=/opt/job-hunt/code python3'
chrome() { powershell.exe -NoProfile -Command "Start-Process chrome -ArgumentList '--profile-directory=Default','$1'" >/dev/null 2>&1; }

# 1. Tunnel to the dashboard (the extension saves through http://127.0.0.1:9401)
if ! curl -s -o /dev/null --max-time 5 http://127.0.0.1:9401/login; then
  ( while true; do ssh -o BatchMode=yes -o ExitOnForwardFailure=yes -o ServerAliveInterval=15 -o ServerAliveCountMax=3 \
        -N -L 9401:127.0.0.1:9401 hostinger; sleep 3; done ) &
  TUNNEL=$!; sleep 8
fi
curl -s -o /dev/null --max-time 5 http://127.0.0.1:9401/login || { echo "STOP: dashboard not reachable"; exit 1; }

# 2. Searches: your 5 roles, one at a time; Experience 3 yrs; Freshness 3 then 7 days;
#    Foreign MNC (213), Indian MNC (217), then no company filter; result pages 1-5.
ROLES="ai-engineer|AI%20Engineer data-scientist|Data%20Scientist machine-learning-engineer|Machine%20Learning%20Engineer agentic-ai-engineer|Agentic%20AI%20Engineer generative-ai-engineer|Generative%20AI%20Engineer"
for age in 3 7; do
  for t in "&qbusinessSize=213" "&qbusinessSize=217" ""; do
    for k in $ROLES; do
      s=${k%%|*}; q=${k##*|}
      for pg in 1 2 3 4 5; do
        [ "$age" = 3 ] && [ $pg -gt 2 ] && continue      # 3-day lists are short; 7-day pass goes deeper
        p=""; [ $pg -gt 1 ] && p="-$pg"
        u="https://www.naukri.com/${s}-jobs${p}?k=${q}&experience=3&jobAge=${age}${t}"
        awk -v u="$u" '$2=="search" && $3==u {f=1} END {exit !f}' "$LOG" && continue   # exact address already searched today: never repeat
        chrome "$u"; echo "$(date +%T) search $u"; sleep $((6 + RANDOM % 5))
      done
    done
  done
done

# 3. Check each saved job on its own Naukri page (the right-hand suggestions are saved there too)
N=0; MISS=0; UNREAD=0; LAST=0; MAX=300
while [ $N -lt $MAX ]; do
  J=$(ssh -o BatchMode=yes -o ConnectTimeout=20 hostinger "$SRV tools/jh_next.py $LAST" 2>/dev/null)
  if [ -z "$J" ]; then echo "$(date +%T) server not reachable, retry in 30s"; sleep 30; continue; fi
  TOTAL=$(echo "$J" | sed -E 's/.*"total": ([0-9]+).*/\1/'); TARGET=$(echo "$J" | sed -E 's/.*"target": ([0-9]+).*/\1/')
  if [ "$TOTAL" -ge "$TARGET" ]; then echo "DONE: $TOTAL jobs on the dashboard (target $TARGET)"; break; fi
  if echo "$J" | grep -q '"job": null'; then echo "QUEUE_EMPTY: $TOTAL of $TARGET jobs (Naukri had no more matches)"; break; fi
  ID=$(echo "$J" | sed -E 's/.*"job": \{"id": ([0-9]+),.*/\1/')
  URL=$(echo "$J" | sed -E 's/.*"url": "([^"]+)".*/\1/')
  CO=$(echo "$J" | sed -E 's/.*"company": "?([^",]*)"?,.*/\1/'); TI=$(echo "$J" | sed -E 's/.*"title": "([^"]*)".*/\1/')
  N=$((N+1))
  chrome "${URL}#cm-auto"; sleep $((8 + RANDOM % 5))
  S=$(ssh -o BatchMode=yes -o ConnectTimeout=20 hostinger "$SRV tools/jh_state.py $ID" 2>/dev/null)
  VS=$(echo "$S" | sed -E 's/.*"verify_state": "?([a-z]*)"?.*/\1/'); ST=$(echo "$S" | sed -E 's/.*"status": "([^"]*)".*/\1/')
  KS=$(echo "$S" | sed -E 's/.*"nk_keyskills": ([0-9a-z]+).*/\1/'); EX=$(echo "$S" | sed -E 's/.*"nk_experience": ([0-9a-z]+).*/\1/')
  if [ "$ST" = "Expired" ]; then R="expired"; UNREAD=0; MISS=0
  elif [ "$VS" = "verified" ]; then R="KS=$KS EXP=$EX"; UNREAD=0; MISS=0
  elif [ "$VS" = "unreadable" ]; then R="unreadable"; UNREAD=$((UNREAD+1)); MISS=0
  else R="NOT READ"; MISS=$((MISS+1)); fi
  echo "$(date +%T) #$N $CO | $TI -> $R  (dashboard $TOTAL/$TARGET)"
  if [ $MISS -ge 2 ]; then echo "STOP: two pages in a row not read (CAPTCHA, login page, or Chrome/extension not running)"; break; fi
  if [ $UNREAD -ge 3 ]; then echo "STOP: three unreadable pages in a row (possible CAPTCHA / login wall)"; break; fi
  LAST=$ID
done
echo "=== END $(date +%T) after $N job pages ==="
[ -n "$TUNNEL" ] && kill $TUNNEL 2>/dev/null
exit 0
