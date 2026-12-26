"""Job-specific resume = the verified Primary Resume, re-ordered for the JD. Nothing is added:
the same skills, roles, dates, bullets and wording; only the ORDER inside the headline, inside each
skill line and inside each role's bullets changes so the JD-relevant facts come first."""
import html
import re
import shutil
import subprocess
import tempfile
import pathlib

from . import config, lexicon

CSS = """
@page { size: A4; margin: 0; }
* { box-sizing: border-box; }
/* Sizes are ~1.2x the target because this wkhtmltopdf build (unpatched Qt) shrinks pages by ~0.83. */
body { font-family: 'Liberation Sans', Arial, Helvetica, sans-serif; font-size: 11.6pt; color: #000;
       margin: 0; line-height: 1.2; }
.name { text-align: center; color: #1f3864; font-size: 21.6pt; font-weight: bold; letter-spacing: .2pt; margin: 0 0 3pt; }
.headline { text-align: center; font-weight: bold; font-size: 12.7pt; margin: 0 0 2pt; }
.contact { text-align: center; font-size: 11.6pt; margin: 0 0 7pt; }
h2 { color: #1f3864; font-size: 10.9pt; font-weight: bold; margin: 8pt 0 4pt; padding-bottom: 1.5pt;
     border-bottom: 1.3pt solid #1f3864; text-transform: uppercase; }
p { margin: 0 0 2pt; }
.skill { margin: 0 0 1.5pt; }
.role { font-weight: bold; font-size: 12.2pt; margin: 4pt 0 0; }
.org { font-style: italic; margin: 0 0 1pt; }
.ptitle { font-weight: bold; margin: 2pt 0 0; }
.pstack { font-style: italic; margin: 0 0 1pt; }
ul { margin: 0 0 1pt; padding-left: 15pt; list-style: none; }
li { margin: 0 0 1.4pt; padding-left: 1pt; position: relative; }
li:before { content: "\2022"; position: absolute; left: -10pt; }
"""


def _md(text):
    t = html.escape(text)
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)


def _score(text, wanted):
    return sum(1 for s in lexicon.find_skills(re.sub(r"\*\*", "", text)) if s in wanted)


def _stable_sort(items, key):
    return [x for _, x in sorted(enumerate(items), key=lambda ix: (-key(ix[1]), ix[0]))]


def tailor(p, analysis):
    """Returns (tailored_profile_copy, changes list). The copy holds only original facts."""
    wanted = set(analysis["skills"]["matched"]) | set(analysis["skills"]["partial"])
    changes = []
    t = {**p}
    head = p["headline"]
    new_head = [head[0]] + _stable_sort(head[1:], lambda h: _score(h, wanted))
    if new_head != head:
        changes.append("Headline: JD-relevant items moved forward.")
    t["headline"] = new_head

    t["skills"] = []
    for g in p["skills"]:
        items = _stable_sort(g["items"], lambda it: 1 if (lexicon.canon_of(it) in wanted) else 0)
        if items != g["items"]:
            changes.append(f'Skills / {g["label"]}: JD-matched skills listed first.')
        t["skills"].append({**g, "items": items})

    t["experience"] = []
    for e in p["experience"]:
        b = _stable_sort(e["bullets"], lambda x: _score(x, wanted))
        if b != e["bullets"]:
            changes.append(f'{e["title"]}: most JD-relevant achievements listed first (same wording).')
        t["experience"].append({**e, "bullets": b})

    t["projects"] = []
    for pr in p.get("projects", []):
        b = _stable_sort(pr["bullets"], lambda x: _score(x, wanted))
        if b != pr["bullets"]:
            changes.append(f'Project: most JD-relevant points listed first.')
        t["projects"].append({**pr, "bullets": b})

    if not changes:
        changes.append("No re-ordering needed: the Primary Resume order already suits this JD.")
    changes.append("Summary, roles, dates, employers, education and certifications are unchanged.")
    return t, changes


def render_html(t):
    out = [f"<!DOCTYPE html><html><head><meta charset='utf-8'><style>{CSS}</style></head><body>",
           f"<div class='name'>{html.escape(t['name'])}</div>",
           f"<div class='headline'>{html.escape(' | '.join(t['headline']))}</div>",
           f"<div class='contact'>{html.escape(t['contact'])}</div>",
           "<h2>Professional Summary</h2>", f"<p>{_md(t['summary'])}</p>", "<h2>Skills</h2>"]
    for g in t["skills"]:
        out.append(f"<div class='skill'><b>{html.escape(g['label'])}:</b> {html.escape(', '.join(g['items']))}</div>")
    out.append("<h2>Professional Experience</h2>")
    for e in t["experience"]:
        out.append(f"<div class='role'>{html.escape(e['title'])} | {html.escape(e['dates'])}</div>")
        out.append(f"<div class='org'>{html.escape(e['org'])}</div><ul>")
        out += [f"<li>{_md(b)}</li>" for b in e["bullets"]]
        out.append("</ul>")
    if t.get("projects"):
        out.append("<h2>Projects</h2>")
        for pr in t["projects"]:
            out.append(f"<div class='ptitle'>{html.escape(pr['title'])}</div>")
            out.append(f"<div class='pstack'>{html.escape(pr['stack'])}</div><ul>")
            out += [f"<li>{_md(b)}</li>" for b in pr["bullets"]]
            out.append("</ul>")
    out.append("<h2>Education &amp; Certifications</h2>")
    out.append(f"<p>{_md(t['education'])}</p><p>{_md(t['certifications'])}</p></body></html>")
    return "\n".join(out)


def html_to_pdf(html_text, out_path):
    with tempfile.TemporaryDirectory() as d:
        src = pathlib.Path(d) / "r.html"
        src.write_text(html_text, encoding="utf-8")
        subprocess.run(["wkhtmltopdf", "--quiet", "--encoding", "utf-8", "-s", "A4",
                        "-T", "9mm", "-B", "9mm", "-L", "14mm", "-R", "14mm",
                        "--dpi", "96", str(src), str(out_path)],
                       check=True, timeout=120)


def safe(s):
    s = re.sub(r"[^A-Za-z0-9]+", "_", s or "").strip("_")
    return s[:40] or "Company"


def build(con, p, job, analysis, primary_version):
    """Creates Resume A (upload copy) and Resume B (download copy) with identical content."""
    from . import db
    date = db.ist_now().strftime("%d_%m_%Y")
    stem = p["file_stem"]
    same_company = con.execute(
        "SELECT COUNT(*) FROM jobs WHERE id!=? AND lower(company)=lower(?) AND company!=''",
        (job["id"], job["company"])).fetchone()[0]
    suffix = f"_{job['naukri_job_id'] or job['id']}" if same_company else ""
    t, changes = tailor(p, analysis)
    folder = config.GEN_DIR / str(job["id"])
    folder.mkdir(parents=True, exist_ok=True)
    a = folder / f"{stem}_{date}{suffix}.pdf"
    b = folder / f"{safe(job['company'])}_{stem}_{date}{suffix}.pdf"
    from . import resume_qa
    qa = resume_qa.check(p, t, (a.name, b.name))
    if qa["state"] != "pass":  # never write a resume whose facts differ from the Primary Resume
        db.log(con, "resume:qa_failed", job["id"], qa)
        raise ValueError("Resume QA failed: " + "; ".join(qa["problems"]))
    html_to_pdf(render_html(t), a)
    shutil.copyfile(a, b)  # byte-identical, so content is guaranteed identical
    import json
    cur = con.execute("INSERT INTO gen_resumes(job_id,file_a,file_b,primary_version,changes_json,created_at) "
                      "VALUES(?,?,?,?,?,?)", (job["id"], str(a), str(b), primary_version,
                                              json.dumps(changes, ensure_ascii=False), db.now()))
    ver = con.execute("SELECT COUNT(*) FROM resume_versions WHERE job_id=?", (job["id"],)).fetchone()[0] + 1
    con.execute("INSERT INTO resume_versions(job_id,gen_resume_id,version,file_a,file_b,primary_version,qa_state,"
                "qa_json,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (job["id"], cur.lastrowid, ver, str(a), str(b), primary_version, qa["state"],
                 json.dumps(qa, ensure_ascii=False), db.now()))
    db.log(con, "resume:generated", job["id"], {"a": a.name, "b": b.name, "version": ver, "qa": qa["state"]})
    return a, b, changes
