// Decides ✓ / ✗ / not-verified for each item of Naukri's "Job match score" box.
// Pure functions (no DOM) so they can be tested with node: node tests/ticks_test.js
//   1  = MATCH       (icon class says check/tick, or the icon is green)
//   0  = NOT MATCH   (icon class says cross/close, or the icon is not green while another item's icon IS green)
//   null = NOT VERIFIED (no reliable evidence – never reported as a mismatch)
(function (root) {
  const NEG = /cross|close|cancel|wrong|unmatch|not-?match|mismatch|remove|error|fail/i;
  const POS = /check|tick|success|green|matched|done|valid/i;

  function isGreen(c) {
    const m = String(c || "").match(/rgba?\((\d+),\s*(\d+),\s*(\d+)(?:,\s*([\d.]+))?/);
    if (!m) return false;
    const [r, g, b] = m.slice(1, 4).map(Number);
    const a = m[4] === undefined ? 1 : Number(m[4]);
    return a > 0.2 && g > 110 && g > r + 40 && g > b + 15;
  }

  // items: [{ name, cls, colors: [...], hasIcon }]
  function decide(items) {
    const out = {};
    const green = items.map(i => (i.colors || []).some(isGreen));
    const anyGreen = green.some(Boolean);
    items.forEach((i, k) => {
      const cls = i.cls || "";
      let v = null;
      if (NEG.test(cls)) v = 0;
      else if (POS.test(cls)) v = 1;
      else if (green[k]) v = 1;
      else if (anyGreen && i.hasIcon) v = 0; // a grey/red icon next to green ones = a cross
      out[i.name] = v;
    });
    return out;
  }

  root.CMTicks = { isGreen, decide, NEG, POS };
  if (typeof module !== "undefined" && module.exports) module.exports = root.CMTicks;
})(typeof self !== "undefined" ? self : this);
