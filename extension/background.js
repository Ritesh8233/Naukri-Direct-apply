// Talks to YOUR dashboard only (localhost through the SSH tunnel). Nothing is sent anywhere else.
const DEFAULT_BASE = "http://localhost:9401";
try { importScripts("config.js"); } catch (e) { /* no preset: use the Options page */ }
const PRESET = self.PRESET || {};
const ENDPOINT = { capture: "/api/capture", capture_list: "/api/capture_list", expired: "/api/expired", applied_list: "/api/applied_list",
                   apply_start: "/api/apply/start", apply_answer: "/api/apply/answer", apply_result: "/api/apply/result" };

chrome.runtime.onMessage.addListener((msg, _sender, reply) => {
  if (!ENDPOINT[msg.type]) return false;
  chrome.storage.local.get(["base", "key", "paused"], async (cfg) => {
    cfg.key = cfg.key || PRESET.key; cfg.base = cfg.base || PRESET.base;
    if (cfg.paused) { reply({ paused: true }); return; }
    if (!cfg.key) { reply({ error: "Setup needed: open the extension's Options and paste the capture key from the dashboard's Settings page." }); return; }
    try {
      const r = await fetch((cfg.base || DEFAULT_BASE) + ENDPOINT[msg.type], {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Capture-Key": cfg.key },
        body: JSON.stringify(msg.data)
      });
      const j = await r.json().catch(() => ({}));
      if (!r.ok && !j.error) j.error = "Dashboard answered HTTP " + r.status;
      reply(j);
    } catch (e) {
      reply({ error: "Dashboard not reachable at " + (cfg.base || DEFAULT_BASE) + ". Is the SSH tunnel running? (ssh -N -L 9401:127.0.0.1:9401 hostinger)" });
    }
  });
  return true; // async reply
});

// Auto-check: close the job tab the checker opened, once its ticks are saved (only that tab, by its id).
chrome.runtime.onMessage.addListener((msg, sender) => {
  if (msg && msg.type === "close_me" && sender.tab && sender.tab.id != null) chrome.tabs.remove(sender.tab.id);
  return false;
});

chrome.action.onClicked.addListener(() => chrome.runtime.openOptionsPage());

// Self-update: when the files in C:\Ritesh8233\Naukri-Direct-apply\extension change (new version in
// manifest.json), reload the extension automatically – no more clicking ↻ on chrome://extensions.
async function selfUpdate() {
  try {
    // version.json is an ordinary file, always read fresh from disk (manifest.json can be served from memory)
    const r = await fetch(chrome.runtime.getURL("version.json") + "?t=" + Date.now(), { cache: "no-store" });
    const disk = await r.json();
    if (!disk.version || disk.version === chrome.runtime.getManifest().version) return;
    const { lastReload = 0 } = await chrome.storage.local.get("lastReload");
    if (Date.now() - lastReload < 5 * 60 * 1000) return; // never loop if the two version numbers disagree
    await chrome.storage.local.set({ lastReload: Date.now() });
    chrome.runtime.reload();
  } catch (e) { /* keep running the current version */ }
}
chrome.runtime.onMessage.addListener((msg) => { if (msg && msg.type) setTimeout(selfUpdate, 1500); return false; });
chrome.runtime.onStartup.addListener(selfUpdate);
