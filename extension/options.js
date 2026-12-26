const $ = id => document.getElementById(id);
chrome.storage.local.get(["base", "key", "paused"], c => {
  $("base").value = c.base || "http://localhost:9401";
  $("key").value = c.key || "";
  $("paused").checked = !!c.paused;
});
$("save").onclick = () => {
  const base = $("base").value.trim().replace(/\/+$/, "") || "http://localhost:9401";
  chrome.storage.local.set({ base, key: $("key").value.trim(), paused: $("paused").checked }, () => {
    $("msg").textContent = "Saved. Open any Naukri job page to test.";
  });
};

// Show which version is running and reload the extension from disk with one click.
document.getElementById("running").textContent = chrome.runtime.getManifest().version;
fetch(chrome.runtime.getURL("version.json") + "?t=" + Date.now(), { cache: "no-store" })
  .then(r => r.json()).then(v => { document.getElementById("disk").textContent = v.version; }).catch(() => {});
document.getElementById("reload").onclick = () => chrome.runtime.reload();
