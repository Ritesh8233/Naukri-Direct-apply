// Runs only on Naukri job pages that YOU open. Reads what the page already shows you
// (JD, apply type, Naukri's "Job match score" ticks) and sends it to your dashboard.
(() => {
  const LABELS = ["Early Applicant", "Keyskills", "Key Skills", "Location", "Work Experience"];
  let lastUrl = "";

  function findScoreBox() {
    const all = [...document.querySelectorAll("div,section")].filter(e => {
      const t = e.innerText || "";
      return /^\s*Job match score/i.test(t) && /Work Experience/i.test(t) && t.length < 500;
    });
    return all.pop() || null; // innermost
  }

  function readTicks(box) {
    const T = {};
    if (!box) return T;
    box.querySelectorAll("*").forEach(e => {
      const t = (e.innerText || "").trim();
      if (!LABELS.includes(t) || T[t]) return;
      const p = e.parentElement;
      const icon = [...p.querySelectorAll("*")].find(x => x !== e && !x.contains(e) && !e.contains(x)) || p;
      const cs = getComputedStyle(icon);
      T[t] = { cls: (icon.getAttribute("class") || "") + " " + (p.getAttribute("class") || ""),
               color: cs.color, fill: cs.fill, bg: cs.backgroundColor, html: p.outerHTML.slice(0, 400) };
    });
    return T;
  }

  function applyHref() {
    const b = [...document.querySelectorAll("a,button")].find(e => /^\s*apply on company site\s*$/i.test(e.innerText || ""));
    return b ? ((b.closest("a") || {}).href || b.getAttribute("data-href") || "") : "";
  }

  function banner(html, tone) {
    let el = document.getElementById("cm-banner");
    if (!el) {
      el = document.createElement("div");
      el.id = "cm-banner";
      el.style.cssText = "position:fixed;top:0;left:0;right:0;z-index:2147483647;font:14px/1.4 system-ui,Segoe UI,Arial;" +
        "padding:10px 16px;display:flex;gap:10px;align-items:center;flex-wrap:wrap;box-shadow:0 2px 10px rgba(0,0,0,.25)";
      document.documentElement.appendChild(el);
    }
    const bg = { ok: "#e5f6ec", bad: "#fdeaea", info: "#eaf1ff", warn: "#fdf3e1" }[tone] || "#eaf1ff";
    el.style.background = bg; el.style.color = "#14213d";
    el.innerHTML = html;
    const x = el.querySelector("[data-close]");
    if (x) x.onclick = () => el.remove();
  }

  const esc = s => String(s == null ? "" : s).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const chip = (label, v) => `<span style="padding:2px 8px;border-radius:6px;font-weight:600;background:${v === 1 ? "#13a35a" : v === 0 ? "#d64545" : "#8a93a3"};color:#fff">${v === 1 ? "✓" : v === 0 ? "✗" : "?"} ${esc(label)}</span>`;
  const btn = (txt, href, primary) => `<a href="${esc(href)}" style="padding:6px 12px;border-radius:8px;text-decoration:none;font-weight:700;${primary ? "background:#2f6fed;color:#fff" : "background:#fff;color:#14213d;border:1px solid #cfd6e3"}">${esc(txt)}</a>`;

  function show(res) {
    if (res.paused) return;
    if (res.error) { banner(`<b>Career Manager:</b> ${esc(res.error)} <span data-close style="margin-left:auto;cursor:pointer;font-weight:700">✕</span>`, "warn"); return; }
    const n = res.naukri || {};
    const verdict = res.outcome === "already_applied" ? "<b>Already applied</b> – will not be applied again"
      : res.outcome === "rejected_before" ? "<b>You rejected this job earlier</b>"
      : res.eligible ? "<b style='color:#13a35a'>ELIGIBLE</b> – added to Today's eligible"
      : "<b style='color:#d64545'>Not eligible</b>";
    const method = res.app_method === "company" ? "Company website" : res.app_method === "direct" ? "Naukri Direct Apply" : "";
    banner(
      `<b>Career Manager</b> ${verdict} ` +
      chip("Keyskills", n["Keyskills"]) + chip("Work Experience", n["Work Experience"]) + chip("Location", n["Location"]) +
      chip("Early Applicant", n["Early Applicant"]) +
      (method ? `<span style="opacity:.75">${method}</span>` : "") +
      `<span style="margin-left:auto"></span>` +
      btn("Open in dashboard", res.job_url, false) +
      (res.next_url ? btn(`Next job → (${res.remaining} left)`, res.next_url, true) : `<b>All recent jobs checked ✓</b>`) +
      `<span data-close style="cursor:pointer;font-weight:700;padding:0 6px">✕</span>`,
      res.eligible ? "ok" : (res.outcome === "already_applied" ? "info" : "bad"));
  }

  function capture(tries) {
    const box = findScoreBox();
    const h1 = document.querySelector("h1");
    if ((!box || !h1) && tries < 30) { setTimeout(() => capture(tries + 1), 500); return; } // page still rendering
    banner("<b>Career Manager:</b> reading this job…", "info");
    chrome.runtime.sendMessage({
      type: "capture",
      data: {
        url: location.href.split("#")[0],
        h1: h1 ? h1.innerText : document.title,
        text: document.body.innerText.slice(0, 60000),
        score: box ? box.outerHTML.slice(0, 8000) : "",
        ticks: JSON.stringify(readTicks(box)),
        apply_href: applyHref()
      }
    }, show);
  }

  function check() {
    if (location.href === lastUrl) return;
    if (!/naukri\.com\/job-listings-/.test(location.href)) return;
    lastUrl = location.href;
    capture(0);
  }
  check();
  setInterval(check, 1000); // Naukri can switch jobs without a full page load
})();
