// Runs only on Naukri job pages that YOU open. Reads what the page already shows you
// (JD, apply type, Naukri's "Job match score" ticks) and sends it to your dashboard.
(() => {
  const LABELS = ["Early Applicant", "Keyskills", "Key Skills", "Location", "Work Experience"];
  let lastUrl = "";

  const norm = s => (s || "").replace(/\s+/g, " ").trim();
  const LABEL_RE = /^(early applicant|keyskills|key skills|location|work experience)$/i;
  const canonLabel = t => /key ?skills/i.test(t) ? "Keyskills" : t.replace(/\b\w/g, c => c.toUpperCase()).replace("Early applicant", "Early Applicant");

  // Smallest element holding all four labels of Naukri's "Job match score" (built from the label texts,
  // so it does not depend on Naukri's class names or on icon-font characters inside the text).
  function findScoreBox() {
    const leaves = [...document.querySelectorAll("body *")].filter(e =>
      !e.closest("#cm-banner") && /^(keyskills|key skills)$/i.test(norm(e.textContent)) &&
      ![...e.children].some(c => /^(keyskills|key skills)$/i.test(norm(c.textContent))));
    for (const leaf of leaves) {
      let el = leaf;
      for (let i = 0; i < 8 && el.parentElement; i++) {
        el = el.parentElement;
        const t = el.textContent || "";
        if (/work experience/i.test(t) && /early applicant/i.test(t) && /location/i.test(t)) {
          return t.length < 1500 ? el : null;
        }
      }
    }
    return null;
  }

  const isLabel = e => LABEL_RE.test(norm(e.textContent)) && ![...e.children].some(c => LABEL_RE.test(norm(c.textContent)));

  function readTicks(box) {
    const T = {};
    if (!box) return T;
    const items = [];
    [...box.querySelectorAll("*")].filter(isLabel).forEach(lab => {
      const name = canonLabel(norm(lab.textContent));
      if (items.some(i => i.name === name)) return;
      // the item = biggest ancestor (inside the box) that holds only this one label
      let item = lab;
      while (item.parentElement && item.parentElement !== box &&
             [...item.parentElement.querySelectorAll("*")].filter(isLabel).length === 1) item = item.parentElement;
      const parts = [item, ...item.querySelectorAll("*")].filter(e => e !== lab && !lab.contains(e));
      const icons = parts.filter(e => e !== item && (/^(svg|img|i|path|use|circle)$/i.test(e.tagName) || !norm(e.textContent)));
      const cls = parts.map(e => [e.getAttribute("class"), e.getAttribute("src"), e.getAttribute("href"),
                                  e.getAttribute("xlink:href"), e.getAttribute("aria-label"), e.getAttribute("alt")]
                                  .filter(Boolean).join(" ")).join(" ");
      const colors = [];
      (icons.length ? icons : parts).forEach(e => {
        const cs = getComputedStyle(e), bf = getComputedStyle(e, "::before"), af = getComputedStyle(e, "::after");
        colors.push(cs.color, cs.fill, cs.stroke, cs.backgroundColor, cs.borderTopColor, bf.color, bf.backgroundColor, af.color,
                    e.getAttribute("fill"), e.getAttribute("stroke"));
      });
      items.push({ name, cls: cls.replace(/\s+/g, " ").slice(0, 400), colors: colors.filter(Boolean), hasIcon: icons.length > 0,
                   html: item.outerHTML.slice(0, 600) });
    });
    const v = self.CMTicks.decide(items);
    items.forEach(i => { T[i.name] = { v: v[i.name], cls: i.cls, colors: [...new Set(i.colors)].slice(0, 12), html: i.html }; });
    return T;
  }

  // Naukri replaces the Apply button with a green "Applied" once you (or Naukri's Neo agent) applied.
  // Look only in the job's own header box (the one holding the title and "Posted:"), not the sidebar.
  function appliedOnPage(h1) {
    let scope = h1;
    for (let i = 0; i < 10 && scope && scope.parentElement; i++) {
      scope = scope.parentElement;
      if (/Posted:/i.test(scope.innerText || "")) break;
    }
    if (!scope) return false;
    return [...scope.querySelectorAll("button,a,span,div")].some(e =>
      e.children.length <= 1 && /^\s*(already\s+)?applied\s*$/i.test(e.innerText || ""));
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
  const btn = (txt, href, primary) => `<a href="${esc(href)}"${primary ? " data-cm-next" : ""} style="padding:6px 12px;border-radius:8px;text-decoration:none;font-weight:700;${primary ? "background:#2f6fed;color:#fff" : "background:#fff;color:#14213d;border:1px solid #cfd6e3"}">${esc(txt)}</a>`;

  // Jobs opened in this tab, oldest first – lets "Previous job" go back even after Next jumped around.
  function trail() {
    const here = location.href.split("#")[0];
    let t = [];
    try { t = JSON.parse(sessionStorage.getItem("cmTrail") || "[]"); } catch (e) { t = []; }
    const i = t.indexOf(here);
    if (i >= 0) t = t.slice(0, i + 1); else t.push(here);
    t = t.slice(-50);
    try { sessionStorage.setItem("cmTrail", JSON.stringify(t)); } catch (e) { /* storage full: no Previous */ }
    return t.length > 1 ? t[t.length - 2] : null;
  }

  document.addEventListener("click", e => {
    const a = e.target.closest && e.target.closest("a[data-cm-next]");
    if (a) try { sessionStorage.setItem("cmPending", a.getAttribute("href")); } catch (err) { /* ignore */ }
  }, true);

  const nextBar = (msg, res, tone) => banner(msg + `<span style="margin-left:auto"></span>` +
    (res.next_url ? btn(`Next job → (${res.remaining} left)`, res.next_url, true) : "<b>All jobs verified ✓</b>") +
    `<span data-close style="cursor:pointer;font-weight:700;padding:0 6px">✕</span>`, tone);

  // Naukri sends an expired job to '<role>-jobs?expJD=true' ("Job you are looking for is expired").
  let expiredDone = "";
  function checkExpired() {
    if (expiredDone === location.href) return true;
    const exp = /[?&]expJD=true/i.test(location.search) ||
      /job you are looking for is expired/i.test((document.body && document.body.innerText || "").slice(0, 5000));
    if (!exp) return false;
    expiredDone = location.href;
    let pending = "";
    try { pending = sessionStorage.getItem("cmPending") || ""; sessionStorage.removeItem("cmPending"); } catch (e) { /* ignore */ }
    chrome.runtime.sendMessage({ type: "expired", data: { job_url: pending, page_url: location.href } }, res => {
      autoClose();
      if (!res || res.paused) return;
      if (res.error) { banner(`<b>Career Manager:</b> ${esc(res.error)}`, "warn"); return; }
      nextBar(`<b>Career Manager</b> <b style="color:#a86400">This job has expired on Naukri</b>` +
        (res.expired ? ` – <i>${esc(res.expired)}</i> removed from your lists.` : "."), res, "warn");
    });
    return true;
  }

  // Your Naukri "Applied jobs" page: record every job listed there as Applied (only jobs already in the dashboard).
  let appliedKey = "";
  function checkAppliedPage() {
    const links = [...new Set([...document.querySelectorAll("a[href*='job-listings-']")].map(a => a.href.split(/[?#]/)[0]))];
    const text = (document.body && document.body.innerText || "");
    const key = links.length + "|" + text.length;
    if (key === appliedKey || text.length < 200) return;
    appliedKey = key;
    chrome.runtime.sendMessage({ type: "applied_list", data: { page_url: location.href, links, text: text.slice(0, 200000) } }, res => {
      if (!res || res.paused) return;
      if (res.error) { banner(`<b>Career Manager:</b> ${esc(res.error)}`, "warn"); return; }
      nextBar(`<b>Career Manager</b> Applied-jobs page read: <b>${res.recorded}</b> job(s) in your dashboard recorded as Applied ` +
        `(never shown or checked again). Scroll down to load more and they are read too.`, res, "info");
    });
  }

  // A job page stays covered until Naukri's ticks are read: you only ever SEE a job with ✓ Keyskills AND
  // ✓ Work Experience. Anything else is covered and only the Next job bar is visible.
  let coverTimer = null;
  function cover(html) {
    let c = document.getElementById("cm-cover");
    if (!c) {
      c = document.createElement("div");
      c.id = "cm-cover";
      c.style.cssText = "position:fixed;inset:0;z-index:2147483646;background:#f4f6fb;display:flex;align-items:center;" +
        "justify-content:center;font:20px/1.5 system-ui,Segoe UI,Arial;color:#14213d;text-align:center;padding:40px";
      document.documentElement.appendChild(c);
    }
    c.innerHTML = html;
    const s = c.querySelector("[data-show]");
    if (s) s.onclick = uncover;
  }
  function uncover() {
    clearTimeout(coverTimer);
    const c = document.getElementById("cm-cover");
    if (c) c.remove();
  }

  function show(res) {
    if (res.paused) { uncover(); return; }
    if (res.error) { uncover(); banner(`<b>Career Manager:</b> ${esc(res.error)} <span data-close style="margin-left:auto;cursor:pointer;font-weight:700">✕</span>`, "warn"); return; }
    const n = res.naukri || {};
    const V = {
      already_applied: ["<b>Already applied</b> – removed from all lists, will not be applied again", "info"],
      match: ["<b style='color:#13a35a'>✓ Job verified – MATCHES your requirements</b> (Naukri: Keyskills ✓, Work Experience ✓)", "ok"],
      no_match: ["<b style='color:#d64545'>Job verified – does NOT match</b> (Naukri shows ✗)", "bad"],
      not_verified: ["<b style='color:#a86400'>Unable to read Naukri's match score – NOT VERIFIED</b> (not counted as a mismatch; will be retried later)", "warn"],
    };
    const [verdict, tone] = res.outcome === "rejected_before" ? ["<b>You rejected this job earlier</b>", "info"]
      : (V[res.verdict] || [res.eligible ? V.match[0] : V.not_verified[0], res.eligible ? "ok" : "warn"]);
    if (res.verdict === "match" || (!res.verdict && res.eligible && res.outcome !== "rejected_before")) uncover();
    else cover(`<div><div style="font-size:28px;font-weight:700;margin-bottom:8px">` +
      (res.verdict === "already_applied" ? "Already applied – hidden" : res.outcome === "rejected_before" ? "Rejected earlier – hidden"
        : res.verdict === "not_verified" ? "Naukri's match score could not be read – hidden"
        : "Does not match – hidden") + `</div>` +
      `<div style="opacity:.75">Naukri does not show ✓ Keyskills AND ✓ Work Experience for this job, so it is not shown.<br>` +
      `Use <b>Next job →</b> in the bar above.</div>` +
      `<div style="margin-top:18px;font-size:13px"><a href="#" data-show style="color:#6b7280">show the page anyway</a></div></div>`);
    const method = res.app_method === "company" ? "Company website" : res.app_method === "direct" ? "Naukri Direct Apply" : "";
    const prev = trail() || res.prev_url || null;
    const meta = [res.company_category, res.target_group ? "in today's " + res.target_group + " list" : "", method].filter(Boolean).join(" · ");
    banner(
      `<b>Career Manager</b> ${verdict} ` +
      chip("Keyskills", n["Keyskills"]) + chip("Work Experience", n["Work Experience"]) + chip("Location", n["Location"]) +
      chip("Early Applicant", n["Early Applicant"]) +
      (meta ? `<span style="opacity:.75">${esc(meta)}</span>` : "") +
      `<span style="margin-left:auto"></span>` +
      (prev ? btn("← Previous job", prev, false) : "") +
      btn("Open in dashboard", res.job_url, false) +
      (res.next_url ? btn(`Next job → (${res.remaining} left)`, res.next_url, true) : `<b>All jobs verified ✓</b>`) +
      `<span data-close style="cursor:pointer;font-weight:700;padding:0 6px">✕</span>`, tone);
  }

  // If the score box is not recognised, send the area around "Job match score" so the reader can be fixed.
  function diagHtml() {
    const h = [...document.querySelectorAll("body *")].find(e => /^job match score$/i.test(norm(e.textContent)));
    let el = h;
    for (let i = 0; i < 3 && el && el.parentElement; i++) el = el.parentElement;
    return el ? el.outerHTML.slice(0, 6000) : "no Job match score heading found";
  }

  // Auto-check (owner's request, 27 Dec): a job page opened by the dashboard's checker carries #cm-auto.
  // After its ticks are saved, the tab closes itself so tabs do not pile up. Pages you open yourself never close.
  try { if (/cm-auto/.test(location.hash)) sessionStorage.setItem("cmAuto", "1"); } catch (e) { /* ignore */ }
  function autoClose() {
    let on = false;
    try { on = sessionStorage.getItem("cmAuto") === "1"; } catch (e) { /* ignore */ }
    if (on) setTimeout(() => chrome.runtime.sendMessage({ type: "close_me" }), 4000);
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
        apply_href: applyHref(),
        applied: h1 ? appliedOnPage(h1) : false,
        diag: box ? "" : diagHtml()
      }
    }, res => { show(res); saveSuggestions(); autoClose(); maybeAutoApply(); });
  }

  // ---------- auto-apply (owner's request, 27 Dec 2026) ----------
  // Only on a job opened from the dashboard's "Start applying" (#cm-apply) AND only when the dashboard says
  // you approved this job for automatic applying. Clicks Naukri's own Apply button, answers Naukri's questions
  // with answers the dashboard approves (else stops), and reports Applied only when Naukri shows it.
  try { if (/cm-apply/.test(location.hash)) sessionStorage.setItem("cmApply", location.href.split("#")[0]); } catch (e) { /* ignore */ }
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const rnd = (a, b) => a + Math.random() * (b - a);
  const ask = (type, data) => new Promise(res => chrome.runtime.sendMessage({ type, data }, r => res(r || { error: "No answer from the dashboard" })));
  const visible = e => !!(e && e.getClientRects().length && getComputedStyle(e).visibility !== "hidden");
  const cls = e => (e.getAttribute && e.getAttribute("class")) || "";
  let applying = false;

  function maybeAutoApply() {
    let want = "";
    try { want = sessionStorage.getItem("cmApply") || ""; } catch (e) { /* ignore */ }
    if (want && want === location.href.split("#")[0]) autoApply();
  }

  function blockedReason() {
    if (document.querySelector("iframe[src*='recaptcha'], iframe[src*='captcha'], iframe[title*='captcha' i]")) return "Naukri shows a CAPTCHA";
    const t = (document.body && document.body.innerText || "").slice(0, 20000);
    if (/verify (that )?you are (a )?human|are you a robot/i.test(t)) return "Naukri asks to verify you are human";
    if (/nlogin|\/login/i.test(location.pathname) || [...document.querySelectorAll("input[type=password]")].some(visible))
      return "Naukri asks you to log in";
    return "";
  }

  function headerScope(h1) {
    let scope = h1;
    for (let i = 0; i < 10 && scope && scope.parentElement; i++) {
      scope = scope.parentElement;
      if (/Posted:/i.test(scope.innerText || "")) break;
    }
    return scope || document.body;
  }

  function applyButton(h1) {
    const byId = document.getElementById("apply-button");
    if (byId && visible(byId) && /^\s*apply\s*$/i.test(byId.innerText || "")) return byId;
    return [...headerScope(h1).querySelectorAll("button, a")].find(e => visible(e) && /^\s*apply\s*$/i.test(e.innerText || "")) || null;
  }

  const SUCCESS = /(you have )?successfully applied[^\n]{0,120}|application (has been )?(sent|submitted)( successfully)?[^\n]{0,80}/i;
  function successText(h1, before) {
    const m = (document.body.innerText || "").match(SUCCESS);
    if (m && !before.includes(m[0])) return norm(m[0]);
    if (h1 && appliedOnPage(h1)) return "Naukri shows Applied on the job page";
    return "";
  }

  // Naukri's question panel ("chatbot" drawer). Found by class names containing "chatbot" and by what it holds.
  function drawer() {
    const c = [...document.querySelectorAll("[class*='chatbot' i]")].filter(visible);
    const top = c.filter(x => !c.some(o => o !== x && o.contains(x)));
    return top.sort((a, b) => b.querySelectorAll("*").length - a.querySelectorAll("*").length)[0] || null;
  }

  function pendingQuestion() {
    const d = drawer();
    if (!d) return null;
    const bots = [...d.querySelectorAll("[class*='botMsg' i], [class*='botItem' i]")].filter(visible);
    const users = [...d.querySelectorAll("[class*='userMsg' i], [class*='userItem' i]")].filter(visible);
    let qEl = bots[bots.length - 1];
    if (!qEl) qEl = [...d.querySelectorAll("*")].filter(e => visible(e) && !e.children.length && /\?\s*$/.test(norm(e.textContent))).pop();
    if (!qEl) return null;
    const lastUser = users[users.length - 1];
    if (lastUser && (qEl.compareDocumentPosition(lastUser) & Node.DOCUMENT_POSITION_FOLLOWING)) return null; // already answered
    const text = norm(qEl.innerText || qEl.textContent);
    const inputs = [...d.querySelectorAll("input[type=radio], input[type=checkbox]")].filter(i => !i.disabled);
    let options = inputs.map(i => {
      const lab = (i.id && d.querySelector(`label[for="${CSS.escape(i.id)}"]`)) || i.closest("label") || i.parentElement;
      return { el: lab || i, input: i, label: norm(lab ? lab.innerText || lab.textContent : i.value) };
    }).filter(o => o.label);
    let kind = options.length ? (inputs[0].type === "checkbox" ? "checkbox" : "radio") : "";
    if (!options.length) {
      options = [...d.querySelectorAll("[class*='chip' i]")].filter(e => visible(e) && ![...e.children].some(ch => /chip/i.test(cls(ch))))
        .map(e => ({ el: e, label: norm(e.innerText) })).filter(o => o.label && o.label.length <= 80);
      if (options.length) kind = "chip";
    }
    const box = [...d.querySelectorAll("[contenteditable='true'], textarea, input[type=text], input[type=number], input:not([type])")].find(visible);
    if (!options.length && !box) return null;
    return { text, options, kind: kind || "text", box, drawer: d };
  }

  function typeInto(el, text) {
    el.focus();
    if (el.isContentEditable) {
      document.execCommand("selectAll", false);
      document.execCommand("insertText", false, text);
      return norm(el.innerText).includes(norm(text));
    }
    const setter = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), "value").set;
    setter.call(el, text);
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
    return el.value === text;
  }

  function saveButton(d) {
    return [...d.querySelectorAll("button, [role=button], [class*='sendMsg' i], [class*='send' i]")].find(e =>
      visible(e) && (/^\s*(save|submit|send|next|continue|done)\s*$/i.test(e.innerText || "") || /sendMsg/i.test(cls(e)))) || null;
  }

  async function autoApply() {
    if (applying) return;
    applying = true;
    const url = location.href.split("#")[0];
    try { sessionStorage.removeItem("cmApply"); } catch (e) { /* ignore */ }
    const bar = (m, tone) => banner(`<b>Career Manager – auto-apply</b> ${m} <span style="margin-left:auto"></span>` +
      `<span data-close style="cursor:pointer;font-weight:700;padding:0 6px">✕</span>`, tone);
    const st = await ask("apply_start", { url });
    if (!st.ok) {
      if (st.next_url && !st.error) {
        const wait = Math.round(rnd(20, 30));
        bar(`Not applied: ${esc(st.reason)} Next job in ${wait} s (${st.remaining} left)…`, "warn");
        await sleep(wait * 1000);
        location.href = st.next_url;
      } else bar("Not applied: " + esc(st.error || st.reason), "warn");
      return;
    }
    uncover();
    bar(`Applying to <b>${esc(st.title)}</b> – ${esc(st.company)}… (please leave this tab open)`, "info");

    const finish = async (outcome, detail, diag) => {
      const r = await ask("apply_result", { url, outcome, detail, diag: diag || "" });
      const tone = r.outcome === "applied" ? "ok" : r.outcome === "stopped" ? "bad" : "warn";
      if (r.next_url) {
        const wait = Math.round(rnd(30, 45));
        bar(`${esc(r.message || detail)} Next job in ${wait} s (${r.remaining} left)…`, tone);
        await sleep(wait * 1000);
        location.href = r.next_url;
      } else {
        bar(`${esc(r.message || r.error || detail)} ` + (r.outcome === "stopped" ? "" : "<b>No more jobs waiting.</b>"), tone);
      }
    };
    const h1 = document.querySelector("h1");
    if (h1 && appliedOnPage(h1)) return finish("already_applied", "Naukri already shows Applied");
    await sleep(rnd(3000, 6000)); // read the page like a person
    let why = blockedReason();
    if (why) return finish("stopped", why + " – stopped, nothing bypassed");
    const b = applyButton(h1);
    if (!b) {
      if (applyHref() || [...document.querySelectorAll("a,button")].some(e => /apply on company site/i.test(e.innerText || "")))
        return finish("company_site", "Naukri shows Apply on company site");
      return finish("stopped", "Naukri's Apply button was not found", (headerScope(h1) || document.body).outerHTML.slice(0, 15000));
    }
    const before = document.body.innerText || "";
    b.click();
    const seen = {};
    const t0 = Date.now();
    while (Date.now() - t0 < 180000) {
      await sleep(1500);
      const ok = successText(h1, before);
      if (ok) return finish("applied", ok);
      why = blockedReason();
      if (why) return finish("stopped", why + " – stopped, nothing bypassed");
      const q = pendingQuestion();
      if (!q) continue;
      const k = q.text + "|" + q.options.map(o => o.label).join("|");
      seen[k] = (seen[k] || 0) + 1;
      if (seen[k] > 3) return finish("stopped", "Naukri kept asking: " + q.text, q.drawer.outerHTML.slice(0, 20000));
      if (seen[k] > 1) continue; // answered already, waiting for Naukri's next step
      bar(`Naukri asks: <i>${esc(q.text)}</i>`, "info");
      const a = await ask("apply_answer", { url, question: q.text, options: q.options.map(o => o.label), kind: q.kind });
      if (a.stop) return finish("needs_input", q.text);
      if (a.error) return finish("stopped", a.error);
      await sleep(rnd(1500, 3000));
      let filled;
      if (q.options.length) {
        const o = q.options[a.option];
        if (!o) return finish("stopped", "Could not pick an answer for: " + q.text, q.drawer.outerHTML.slice(0, 20000));
        o.el.click();
        if (o.input && !o.input.checked) o.input.click();
        filled = !o.input || o.input.checked;
      } else {
        filled = typeInto(q.box, String(a.answer));
      }
      if (!filled) return finish("stopped", "Could not fill the answer for: " + q.text, q.drawer.outerHTML.slice(0, 20000));
      await sleep(rnd(800, 1600));
      const s = saveButton(q.drawer);
      if (s) s.click();
      else if (q.kind !== "chip") return finish("stopped", "Naukri's Save button was not found", q.drawer.outerHTML.slice(0, 20000));
      await sleep(2500);
    }
    const d = drawer();
    finish("stopped", "No confirmation from Naukri within 3 minutes – NOT recorded as applied",
      (d || headerScope(h1) || document.body).outerHTML.slice(0, 20000));
  }

  // "Jobs you might be interested in" on the right of a job page: saved as leads (same checks as search results).
  function saveSuggestions() {
    const here = jobIdOf(location.href);
    const cards = readCards().filter(c => jobIdOf(c.url) !== here);
    if (!cards.length) return;
    chrome.runtime.sendMessage({ type: "capture_list", data: { page_url: location.href, cards, company_types: [], suggestions: true } }, () => {});
  }

  // ---------- search-results pages (e.g. Freshness: Last 3 days) ----------
  const JOB_HREF = /naukri\.com\/job-listings-[^?#]*?(\d{9,})(?:[?#]|$)/;
  const jobIdOf = href => (href.match(JOB_HREF) || [])[1];

  function cardOf(a) {
    // Biggest ancestor that still holds only this one job: that's its card.
    let el = a;
    while (el.parentElement && el.parentElement !== document.body) {
      const ids = new Set([...el.parentElement.querySelectorAll("a[href*='job-listings-']")].map(x => jobIdOf(x.href)).filter(Boolean));
      if (ids.size > 1) break;
      el = el.parentElement;
    }
    return el;
  }

  function readCards() {
    const seen = new Map();
    document.querySelectorAll("a[href*='job-listings-']").forEach(a => {
      const id = jobIdOf(a.href);
      if (!id || seen.has(id) || a.closest("#cm-banner")) return;
      const title = (a.innerText || "").trim();
      if (!title || title.length > 200) return;
      const card = cardOf(a);
      seen.set(id, { url: a.href.split(/[?#]/)[0], title, text: (card.innerText || "").slice(0, 3000) });
    });
    return [...seen.values()];
  }

  let lastListKey = "";
  // Naukri's left-hand "Company type" filter: which boxes did you tick? (read from the page, not guessed)
  function companyTypesTicked() {
    const NAMES = /^(foreign mnc|indian mnc|startup|corporate|others?)\b/i;
    const out = new Set();
    document.querySelectorAll("input[type=checkbox], [role=checkbox], label, [class*=chkLbl], [class*=checkbox]").forEach(e => {
      const holder = e.closest("label, li, div") || e;
      const txt = norm(holder.textContent).replace(/\s*\(?\d[\d,]*\)?\s*$/, "");
      const m = txt.match(NAMES);
      if (!m) return;
      const input = holder.querySelector("input[type=checkbox]") || (e.matches("input") ? e : null);
      const on = (input && input.checked) || holder.getAttribute("aria-checked") === "true" ||
                 holder.querySelector("[aria-checked=true]") || /\b(checked|selected|active)\b/i.test(holder.className || "");
      if (on) out.add(m[1].replace(/\b\w/g, c => c.toUpperCase()).replace("Mnc", "MNC"));
    });
    return [...out];
  }

  function checkSearch() {
    const cards = readCards();
    const types = companyTypesTicked();
    const key = location.href + "|" + cards.length + "|" + types.join(",");
    if (!cards.length || key === lastListKey) return;
    lastListKey = key;
    chrome.runtime.sendMessage({ type: "capture_list", data: { page_url: location.href, cards, company_types: types } }, res => {
      if (!res || res.paused) return;
      if (res.error) { banner(`<b>Career Manager:</b> ${esc(res.error)} <span data-close style="margin-left:auto;cursor:pointer;font-weight:700">✕</span>`, "warn"); return; }
      const t = res.classified_as ? `Companies recorded as <b>${esc(res.classified_as)}</b> (Naukri filter ticked). `
        : (types.length > 1 ? "Several Company types ticked – companies NOT classified (tick only one). "
        : "No Company type filter ticked – companies not classified. ");
      const fresh = res.freshness_filter_days ? `Freshness ${res.freshness_filter_days} day(s). ` : "Freshness filter not set. ";
      banner(`<b>Career Manager</b> saved ${cards.length} cards: <b>${res.new} new</b>, ${res.known} known, ` +
        `${res.already_applied} already applied (skipped), ${res.below_3_years + res.exp_mismatch} experience not 3+ yrs` +
        (res.too_old ? `, ${res.too_old} older than 7 days` : "") + `. ${t}${fresh}` +
        `<span style="opacity:.75">Dashboard: ${res.allocation ? res.allocation.total.companies + " companies / " + res.allocation.total.jobs + " ✓✓ jobs" : "?"}.</span><span style="margin-left:auto"></span>` +
        (res.next_url ? btn(`Verify jobs on Naukri → (${res.remaining})`, res.next_url, true) : "<b>All jobs verified ✓</b>") +
        `<span data-close style="cursor:pointer;font-weight:700;padding:0 6px">✕</span>`, "info");
    });
  }

  function check() {
    if (/naukri\.com\/myapply/i.test(location.href)) { checkAppliedPage(); return; }
    if (checkExpired()) return;
    if (/naukri\.com\/job-listings-/.test(location.href)) {
      try { sessionStorage.removeItem("cmPending"); } catch (e) { /* ignore */ }
      if (location.href === lastUrl) return;
      lastUrl = location.href;
      cover(`<div style="opacity:.8">Checking Naukri's job match score…<br><span style="font-size:14px">` +
        `The job is shown only if Naukri shows ✓ Keyskills AND ✓ Work Experience.</span></div>`);
      clearTimeout(coverTimer);
      coverTimer = setTimeout(() => cover(`<div>No answer from your dashboard yet (is the SSH tunnel running?)<br>` +
        `<a href="#" data-show style="font-size:14px;color:#6b7280">show the page anyway</a></div>`), 25000);
      capture(0);
    } else if (/naukri\.com\/([^/?#]*-jobs|mnjuser\/recommendedjobs)/.test(location.href)) {
      checkSearch();
    }
  }
  check();
  setInterval(check, 1000); // Naukri can switch jobs without a full page load
})();
