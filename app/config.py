"""Paths and secrets. Everything personal lives under data/ and secrets/, never in git."""
import os
import pathlib

BASE = pathlib.Path(os.environ.get("JOBHUNT_HOME", "/opt/job-hunt"))
DATA = BASE / "data"
DB_PATH = DATA / "jobhunt.db"
PROFILE_PATH = DATA / "profile.json"
PRIMARY_DIR = DATA / "resumes" / "primary"
GEN_DIR = DATA / "resumes" / "generated"
BACKUP_DIR = DATA / "backups"
LOG_DIR = DATA / "logs"
SECRETS_PATH = BASE / "secrets" / "config.env"

IST_OFFSET_MIN = 330  # UTC+05:30


def ensure_dirs():
    for p in (DATA, PRIMARY_DIR, GEN_DIR, BACKUP_DIR, LOG_DIR):
        p.mkdir(parents=True, exist_ok=True)


def secrets():
    """KEY=VALUE file, chmod 600. Missing keys simply mean the feature is off."""
    out = {}
    if SECRETS_PATH.exists():
        for line in SECRETS_PATH.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip().strip('"').strip("'")
    return out
