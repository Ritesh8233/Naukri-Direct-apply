"""Resume QA: a customised resume may only RE-ORDER the Primary Resume's content.
Every check compares the tailored copy with the primary profile; any difference in facts fails QA
and the resume is not created."""
import re
from collections import Counter

NAME_RX = r"^(?:[A-Za-z0-9_]+_)?{stem}_\d{{2}}_\d{{2}}_\d{{4}}(?:_[A-Za-z0-9]+)?\.pdf$"


def check(p, t, file_names=()):
    problems, passed = [], []

    def same(label, a, b):
        (passed if a == b else problems).append(label + (" unchanged" if a == b else " CHANGED"))

    same("Name", p["name"], t["name"])
    same("Contact", p["contact"], t["contact"])
    same("Summary", p["summary"], t["summary"])
    same("Education", p["education"], t["education"])
    same("Certifications", p["certifications"], t["certifications"])
    same("Headline items", Counter(p["headline"]), Counter(t["headline"]))

    if len(p["experience"]) != len(t["experience"]):
        problems.append("Number of roles CHANGED")
    for e, f in zip(p["experience"], t["experience"]):
        for k in ("title", "org", "dates", "start", "end"):
            same(f"{e['title']}: {k}", e.get(k), f.get(k))
        same(f"{e['title']}: bullet wording", Counter(e["bullets"]), Counter(f["bullets"]))

    for g, h in zip(p["skills"], t.get("skills", [])):
        same(f"Skills/{g['label']}", Counter(g["items"]), Counter(h["items"]))
    if len(p["skills"]) != len(t.get("skills", [])):
        problems.append("Skill groups CHANGED")

    for a, b in zip(p.get("projects", []), t.get("projects", [])):
        same(f"Project {a['title'][:30]}: title/stack", (a["title"], a["stack"]), (b["title"], b["stack"]))
        same(f"Project {a['title'][:30]}: bullet wording", Counter(a["bullets"]), Counter(b["bullets"]))

    rx = re.compile(NAME_RX.format(stem=re.escape(p["file_stem"])))
    for n in file_names:
        (passed if rx.match(n) else problems).append(f"File name {n} " + ("follows" if rx.match(n) else "BREAKS")
                                                     + " the naming rule")
    return {"state": "fail" if problems else "pass", "problems": problems, "checked": len(passed) + len(problems)}
