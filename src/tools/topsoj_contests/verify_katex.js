/*
 * Render every KaTeX span in the imported statements with the exact KaTeX build
 * the site ships, and report anything that fails.
 *
 *   node tools/topsoj_contests/verify_katex.js [problem-id ...]
 *
 * Run from src/. With no arguments it checks every problem listed in the
 * importer's manifests plus the ids the tex specs cover; the site renders these
 * client-side, so a formula KaTeX rejects would otherwise only be visible as
 * red error text on the live problem page.
 */

const fs = require("fs");
const path = require("path");
const vm = require("vm");

const SRC = path.resolve(__dirname, "..", "..");
const katexPath = path.join(SRC, "assets", "js", "katex.min.js");

// katex.min.js is a UMD bundle; give it a window-ish global to attach to.
const sandbox = {
  window: {},
  document: undefined,
  module: undefined,
  exports: undefined,
};
sandbox.self = sandbox.window;
sandbox.globalThis = sandbox;
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(katexPath, "utf8"), sandbox);
const katex = sandbox.katex || sandbox.window.katex;
if (!katex) {
  console.error("could not load katex from " + katexPath);
  process.exit(2);
}

const METADATA = path.join(SRC, "metadata", "problems");
const MANIFEST_DIR = path.join(__dirname, "manifests");

function manifestIds() {
  const ids = [];
  if (!fs.existsSync(MANIFEST_DIR)) return ids;
  for (const name of fs.readdirSync(MANIFEST_DIR)) {
    if (!name.endsWith(".json")) continue;
    const data = JSON.parse(
      fs.readFileSync(path.join(MANIFEST_DIR, name), "utf8"),
    );
    ids.push(...Object.keys(data.problems || {}));
  }
  return ids;
}

// The prefixes the tex-sourced specs write, so a check with no arguments covers
// the same set the importer produces.
const TEX_PREFIXES = ["christmas2_", "mockeuclid2025-"];

function texIds() {
  if (!fs.existsSync(METADATA)) return [];
  return fs
    .readdirSync(METADATA)
    .filter((id) => TEX_PREFIXES.some((prefix) => id.startsWith(prefix)));
}

// description.html stores math as <span class="katex--inline|display">TeX</span>
// with &amp;/&lt;/&gt; escaped; renderKatex.js reads textContent, so undo those.
const SPAN = /<span class="katex--(inline|display)">([\s\S]*?)<\/span>/g;

function decode(text) {
  return text
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&amp;/g, "&");
}

const ids =
  process.argv.length > 2
    ? process.argv.slice(2)
    : Array.from(new Set([...manifestIds(), ...texIds()])).sort();

let checked = 0;
let formulas = 0;
const failures = [];

for (const id of ids) {
  const file = path.join(METADATA, id, "description.html");
  if (!fs.existsSync(file)) {
    failures.push({ id, tex: "(no description.html)", error: "missing file" });
    continue;
  }
  checked += 1;
  const html = fs.readFileSync(file, "utf8");
  let match;
  while ((match = SPAN.exec(html)) !== null) {
    const tex = decode(match[2]);
    formulas += 1;
    try {
      katex.renderToString(tex, {
        displayMode: match[1] === "display",
        throwOnError: true,
        strict: false,
      });
    } catch (error) {
      failures.push({ id, tex, error: error.message });
    }
  }
}

console.log(`checked ${checked} problems, ${formulas} formulas`);
if (failures.length === 0) {
  console.log(
    "all formulas render under KaTeX " + (katex.version || "(bundled)"),
  );
  process.exit(0);
}
console.log(`${failures.length} failures:`);
for (const failure of failures.slice(0, 40)) {
  console.log(`  ${failure.id}: ${failure.error}`);
  console.log(`      ${failure.tex.slice(0, 160)}`);
}
process.exit(1);
