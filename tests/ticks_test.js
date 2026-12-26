// node tests/ticks_test.js  – ✓ / ✗ / not-verified decisions for Naukri's Job match score
const assert = require("assert");
const T = require("../extension/ticks.js");
const G = "rgb(26, 160, 83)", GREY = "rgb(110, 110, 110)", BLACK = "rgb(18, 18, 18)";

// 14. green tick detected (by colour only, no helpful class names)
let r = T.decide([{ name: "Keyskills", cls: "styles_icon__x1", colors: [G], hasIcon: true },
                  { name: "Work Experience", cls: "styles_icon__x1", colors: [G], hasIcon: true }]);
assert.deepStrictEqual(r, { Keyskills: 1, "Work Experience": 1 });

// 15. cross detected: grey icon next to green ones (Rainclouds: ✓ Early, ✗ Keyskills, ✓ Location, ✓ Experience)
r = T.decide([{ name: "Early Applicant", cls: "a", colors: [G], hasIcon: true },
              { name: "Keyskills", cls: "a", colors: [GREY, BLACK], hasIcon: true },
              { name: "Location", cls: "a", colors: [G], hasIcon: true },
              { name: "Work Experience", cls: "a", colors: [G], hasIcon: true }]);
assert.strictEqual(r.Keyskills, 0);
assert.strictEqual(r["Work Experience"], 1);

// 15b. cross detected by class name
r = T.decide([{ name: "Keyskills", cls: "ni-icon-cross-circle", colors: [GREY], hasIcon: true }]);
assert.strictEqual(r.Keyskills, 0);
r = T.decide([{ name: "Keyskills", cls: "ni-icon-check_circle", colors: [GREY], hasIcon: true }]);
assert.strictEqual(r.Keyskills, 1);

// 16. no evidence at all -> NOT VERIFIED (null), never a mismatch
r = T.decide([{ name: "Keyskills", cls: "x", colors: [BLACK], hasIcon: true },
              { name: "Work Experience", cls: "x", colors: [BLACK], hasIcon: true }]);
assert.deepStrictEqual(r, { Keyskills: null, "Work Experience": null });
r = T.decide([{ name: "Keyskills", cls: "", colors: [], hasIcon: false }, { name: "Location", cls: "", colors: [G], hasIcon: true }]);
assert.strictEqual(r.Keyskills, null, "no icon found -> not verified even if others are green");

// real Naukri page (Movate, 26-12-2026): ni-icon-check_circle rgb(71, 183, 73) / ni-icon-crossMatchscore
r = T.decide(["Early Applicant", "Keyskills", "Location"].map(n => ({ name: n, cls: "styles_MS__details__iS7mj ni-icon-check_circle", colors: ["rgb(71, 183, 73)", "rgb(0, 0, 0)"], hasIcon: true }))
  .concat([{ name: "Work Experience", cls: "styles_MS__details__iS7mj ni-icon-crossMatchscore", colors: ["rgb(0, 0, 0)"], hasIcon: true }]));
assert.deepStrictEqual(r, { "Early Applicant": 1, Keyskills: 1, Location: 1, "Work Experience": 0 });

// transparent green does not count
assert.strictEqual(T.isGreen("rgba(26, 160, 83, 0)"), false);
assert.strictEqual(T.isGreen("rgb(26, 160, 83)"), true);
console.log("TICKS OK");

// the self-update reads version.json: it must always equal manifest.json's version
{
  const fs = require("fs"), path = require("path");
  const dir = path.join(__dirname, "..", "extension");
  const m = JSON.parse(fs.readFileSync(path.join(dir, "manifest.json"), "utf8")).version;
  const v = JSON.parse(fs.readFileSync(path.join(dir, "version.json"), "utf8")).version;
  if (m !== v) { console.error(`version.json ${v} != manifest ${m}`); process.exit(1); }
  console.log("VERSION OK", m);
}
