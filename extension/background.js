// Talks to YOUR dashboard only (localhost through the SSH tunnel). Nothing is sent anywhere else.
const DEFAULT_BASE = "http://localhost:9401";
try { importScripts("config.js"); } catch (e) { /* no preset: use the Options page */ }
const PRESET = self.PRESET || {};
const ENDPOINT = { capture: "/api/capture", capture_list: "/api/capture_list" };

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

chrome.action.onClicked.addListener(() => chrome.runtime.openOptionsPage());
