"""AI provider layer (Anthropic Claude, Messages API).

Off unless ALL of these hold:
  - secrets/config.env has ANTHROPIC_API_KEY,
  - the `anthropic` package is installed,
  - the setting ai:enabled is not false (Control center switch).
When off, every caller falls back to its rule-based result, so the app works the same without AI.

Privacy: only job text and approved resume facts are sent. redact() strips e-mail addresses, phone
numbers and URL query strings before anything leaves the server; names, CTC, contact details,
passwords, cookies and tokens are never put into a prompt.
Cost: identical requests are answered from the ai_cache table; a daily cap limits new calls.
"""
import hashlib
import json
import re

from . import config, db

MODEL = "claude-opus-5-5"
# Model choice by task complexity is done with effort (same model, one cache namespace).
EFFORT = {"jd_extract": "medium", "rephrase": "low", "interview_prep": "high", "resume_qa": "medium"}
DAILY_CAP_DEFAULT = 60

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")
_PHONE = re.compile(r"(?<!\d)(\+?\d[\d\s-]{8,}\d)(?!\d)")
_QUERY = re.compile(r"(https?://[^\s?#]+)\?[^\s]*")


def redact(text):
    text = _EMAIL.sub("[email removed]", text or "")
    text = _QUERY.sub(r"\1", text)
    return _PHONE.sub("[number removed]", text)


def _sdk():
    # The SDK lives in BASE/pylib (pip --target) so the Debian-managed system packages are never touched.
    import sys
    lib = str(config.BASE / "pylib")
    if lib not in sys.path and (config.BASE / "pylib").is_dir():
        sys.path.insert(0, lib)
    try:
        import anthropic  # imported lazily: the web worker does not pay for it unless AI is used
        return anthropic
    except ImportError:
        return None


def status(con):
    key = bool(config.secrets().get("ANTHROPIC_API_KEY"))
    sdk = _sdk() is not None
    switch = db.get_setting(con, "ai:enabled", True) is not False
    used = calls_today(con)
    cap = int(db.get_setting(con, "ai:daily_cap", DAILY_CAP_DEFAULT))
    if not key:
        reason = "Off: no ANTHROPIC_API_KEY in secrets/config.env."
    elif not sdk:
        reason = "Off: the anthropic package is not installed on the server (pip install anthropic)."
    elif not switch:
        reason = "Off: switched off in the Control center."
    elif used >= cap:
        reason = f"Paused for today: daily cap of {cap} new AI calls reached."
    else:
        reason = "On."
    return {"enabled": key and sdk and switch and used < cap, "reason": reason, "model": model(con),
            "calls_today": used, "daily_cap": cap, "key": key, "sdk": sdk, "switch": switch}


def model(con):
    return db.get_setting(con, "ai:model", MODEL) or MODEL


def calls_today(con):
    today = db.now()[:10]
    return con.execute("SELECT COUNT(*) FROM ai_cache WHERE substr(created_at,1,10)=?", (today,)).fetchone()[0]


def _cache_key(*parts):
    h = hashlib.sha256()
    for p in parts:
        h.update((p if isinstance(p, str) else json.dumps(p, sort_keys=True)).encode("utf-8"))
        h.update(b"\x00")
    return h.hexdigest()


def call_json(con, task, system, prompt, schema, max_tokens=8000):
    """One structured call. Returns the parsed dict, or None (AI off, refusal, error).
    `system` must be stable text (it is cached); everything that varies goes in `prompt`."""
    m = model(con)
    effort = EFFORT.get(task, "medium")
    prompt = redact(prompt)
    key = _cache_key(task, m, effort, system, prompt, schema)
    hit = con.execute("SELECT response_json FROM ai_cache WHERE key=?", (key,)).fetchone()
    if hit:
        return json.loads(hit["response_json"])
    st = status(con)
    if not st["enabled"]:
        return None
    anthropic = _sdk()
    client = anthropic.Anthropic(api_key=config.secrets()["ANTHROPIC_API_KEY"], timeout=180, max_retries=2)
    try:
        resp = client.beta.messages.create(
            model=m,
            max_tokens=max_tokens,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
            messages=[{"role": "user", "content": prompt}],
        )
    except anthropic.APIConnectionError as e:
        db.log(con, "ai:error", None, {"task": task, "error": "connection: " + str(e)[:200]})
        return None
    except anthropic.APIStatusError as e:
        db.log(con, "ai:error", None, {"task": task, "status": e.status_code, "error": str(e.message)[:300],
                                       "request_id": getattr(e, "request_id", None)})
        return None
    if resp.stop_reason in ("refusal", "max_tokens"):
        db.log(con, "ai:error", None, {"task": task, "stop_reason": resp.stop_reason, "request_id": resp._request_id})
        return None
    text = next((b.text for b in resp.content if b.type == "text"), "")
    try:
        data = json.loads(text)
    except ValueError:
        db.log(con, "ai:error", None, {"task": task, "error": "non-JSON reply", "request_id": resp._request_id})
        return None
    u = resp.usage
    con.execute("INSERT OR REPLACE INTO ai_cache(key,task,model,created_at,input_tokens,output_tokens,cache_read_tokens,"
                "response_json) VALUES(?,?,?,?,?,?,?,?)",
                (key, task, resp.model, db.now(), u.input_tokens, u.output_tokens,
                 getattr(u, "cache_read_input_tokens", 0) or 0, json.dumps(data, ensure_ascii=False)))
    return data
