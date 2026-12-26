"""Loads the verified candidate profile and answers 'does the candidate really have X?'."""
import json
import re

from . import config


def load():
    return json.loads(config.PROFILE_PATH.read_text(encoding="utf-8"))


def save(p):
    config.PROFILE_PATH.write_text(json.dumps(p, ensure_ascii=False, indent=2), encoding="utf-8")


def verified(p):
    return set(p.get("verified_skills", [])) | set(p.get("extra_verified_skills", []))


def _months(start, end):
    y1, m1 = map(int, start.split("-"))
    y2, m2 = map(int, end.split("-"))
    return (y2 - y1) * 12 + (m2 - m1) + 1


def skill_evidence(p, skill):
    """Professional months in roles whose description uses the skill, plus project mentions."""
    months, roles = 0, []
    for e in p["experience"]:
        if skill in e.get("skills", []):
            months += _months(e["start"], e["end"])
            roles.append(f'{e["title"]} ({e["dates"]})')
    projects = [pr["title"].split(" –")[0] for pr in p.get("projects", []) if skill in pr.get("skills", [])]
    return {"months": months, "years": round(months / 12, 1), "roles": roles, "projects": projects}


def professional_months(p):
    return sum(_months(e["start"], e["end"]) for e in p["experience"])


def plain_text(p):
    """Whole resume as plain text (for keyword-overlap scoring)."""
    parts = [" ".join(p["headline"]), p["summary"]]
    for g in p["skills"]:
        parts.append(g["label"] + ": " + ", ".join(g["items"]))
    for e in p["experience"]:
        parts += [e["title"], e["org"]] + e["bullets"]
    for pr in p.get("projects", []):
        parts += [pr["title"], pr["stack"]] + pr["bullets"]
    parts += [p["education"], p["certifications"]]
    return re.sub(r"\*\*", "", "\n".join(parts))
