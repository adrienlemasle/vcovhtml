// Runs the pure renderer functions from a generated report against synthetic
// points. Usage: node tests/js_harness.js <file containing the JS source>.
"use strict";
const fs = require("fs");
const assert = require("assert");

const src = fs.readFileSync(process.argv[2], "utf8");

// Cut one function out of the embedded script by brace matching. Comments and
// strings are skipped so braces inside them do not count.
function grab(name) {
  const start = src.indexOf("function " + name + "(");
  if (start < 0) throw new Error("missing function " + name);
  let depth = 0;
  let quote = null;
  let esc = false;
  let line = false;
  let block = false;
  for (let j = src.indexOf("{", start); j < src.length; j++) {
    const c = src[j];
    const n = src[j + 1];
    if (line) { if (c === "\n") line = false; continue; }
    if (block) { if (c === "*" && n === "/") { block = false; j++; } continue; }
    if (quote) {
      if (esc) esc = false;
      else if (c === "\\") esc = true;
      else if (c === quote) quote = null;
      continue;
    }
    if (c === "/" && n === "/") { line = true; j++; continue; }
    if (c === "/" && n === "*") { block = true; j++; continue; }
    if (c === '"' || c === "'" || c === "`") { quote = c; continue; }
    if (c === "{") depth++;
    else if (c === "}") { depth--; if (!depth) return src.slice(start, j + 1); }
  }
  throw new Error("unbalanced function " + name);
}

const names = [
  "togParts", "sigBase", "groupBits", "groupTog", "iterKey", "cmpIter",
  "iterOf", "groupExprTree", "fsmParts", "fsmLayered", "fsmRowPos",
  "fsmSignalGraphSvg",
];

const escSource = [
  "function esc(s) {",
  '  return (s == null ? "" : String(s))',
  '    .replace(/&/g, "&amp;")',
  '    .replace(/</g, "&lt;")',
  '    .replace(/>/g, "&gt;")',
  '    .replace(/"/g, "&quot;")',
  "    .replace(/'/g, \"&#39;\");",
  "}",
].join("\n");

const tests = `
(function () {
  assert.strictEqual(togParts("RAM[0][1]:1->0").dir, "1->0");
  assert.strictEqual(togParts("a.b:0->1").net, "a.b");
  assert.strictEqual(sigBase("RAM[0][1]"), "RAM");
  assert.strictEqual(sigBase("a.b"), "a.b");

  var g = groupTog([
    {file: "x.v", line: 5, h: "g[0]", comment: "s[0]:0->1", count: 1},
    {file: "x.v", line: 5, h: "g[0]", comment: "s[0]:1->0", count: 1},
    {file: "x.v", line: 5, h: "g[0]", comment: "s[1]:0->1", count: 0}
  ]);
  assert.strictEqual(g.length, 1);
  assert.strictEqual(g[0].base, "s");
  assert.strictEqual(g[0].totalBits, 2);
  assert.strictEqual(g[0].hitBits, 1);
  assert.strictEqual(g[0].totalDirs, 3);
  assert.strictEqual(g[0].hitDirs, 2);

  var e = groupExprTree([
    {file: "x.v", line: 7, h: "g[1]", comment: "(a==0 && b==1) => 1", count: 1, i: "g[1]"},
    {file: "x.v", line: 7, h: "g[1]", comment: "(a==1 && b==0) => 1", count: 0, i: "g[1]"}
  ]);
  assert.strictEqual(e.length, 1);
  assert.strictEqual(e[0].total, 2);
  assert.strictEqual(e[0].hit, 1);
  assert.strictEqual(e[0].iters.length, 1);
  assert.strictEqual(e[0].iters[0].exprs.length, 2);

  assert.strictEqual(iterOf({h: "g[0]"}), "[0]");
  assert.strictEqual(iterOf({h: "dut"}), "");

  assert.strictEqual(fsmParts("top.dut.s::IDLE").sig, "s");
  assert.strictEqual(fsmParts("top.dut.s::IDLE->RUN").detail, "IDLE->RUN");

  var svg = fsmSignalGraphSvg([
    {type: "fsm_state", comment: "top.s::IDLE", count: 3},
    {type: "fsm_state", comment: "top.s::RUN", count: 0},
    {type: "fsm_arc", comment: "top.s::IDLE->RUN", count: 1}
  ]);
  assert.ok(svg.indexOf("<svg") === 0);
  assert.ok(svg.indexOf("IDLE") >= 0 && svg.indexOf("RUN") >= 0);

  assert.strictEqual(esc("<b>&\\"'"), "&lt;b&gt;&amp;&quot;&#39;");
  console.log("js harness ok");
})();
`;

const code = escSource + "\n" + names.map(grab).join("\n") + "\n" + tests;
eval(code); // eslint-disable-line no-eval
