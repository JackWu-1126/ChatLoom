// Verifies the Playwright JSON report against e2e/expected.json. Usage: node e2e/check-results.mjs <report.json>
// Any doubt is a failure: missing/unreadable report, zero tests, a different set of tests, skipped/fixme/expected-fail,
// failed, flaky, or a test that did not run exactly once and pass.
import { readFileSync } from "node:fs";

const fail = (msg) => {
  console.error(`FAIL: smoke results check: ${msg}`);
  console.error("If you added, renamed or removed a smoke test on purpose, edit frontend/e2e/expected.json.");
  process.exit(1);
};

const file = process.argv[2];
if (!file) fail("no report path given");
let expected;
try {
  expected = JSON.parse(readFileSync(new URL("./expected.json", import.meta.url), "utf8")).tests;
} catch (e) {
  fail(`cannot read expected.json: ${e.message}`);
}
if (!Array.isArray(expected) || expected.length === 0 || new Set(expected).size !== expected.length) {
  fail("expected.json must list at least one test, without duplicates");
}

let report;
try {
  report = JSON.parse(readFileSync(file, "utf8"));
} catch (e) {
  fail(`report missing or not valid JSON (${file}): ${e.message}`);
}

const found = [];
const walk = (suite) => {
  for (const spec of suite.specs ?? []) {
    for (const t of spec.tests ?? []) {
      const results = t.results ?? [];
      const bad = [];
      if (t.status !== "expected") bad.push(`status ${t.status}`);
      if (t.expectedStatus !== "passed") bad.push(`expectedStatus ${t.expectedStatus} (skip/fixme/fail)`);
      if (results.length !== 1 || results[0].status !== "passed") bad.push(`results ${JSON.stringify(results.map((r) => r.status))}`);
      if ((t.annotations ?? []).length > 0) bad.push(`annotations ${JSON.stringify(t.annotations.map((a) => a.type))}`);
      found.push({ title: spec.title, bad });
    }
  }
  for (const s of suite.suites ?? []) walk(s);
};
for (const s of report.suites ?? []) walk(s);

const titles = found.map((f) => f.title);
const missing = expected.filter((t) => !titles.includes(t));
const extra = titles.filter((t) => !expected.includes(t));
const dup = titles.filter((t, i) => titles.indexOf(t) !== i);
if (missing.length) fail(`tests that did not run: ${JSON.stringify(missing)}`);
if (extra.length) fail(`tests not listed in expected.json: ${JSON.stringify(extra)}`);
if (dup.length) fail(`tests that ran more than once: ${JSON.stringify(dup)}`);
for (const f of found) if (f.bad.length) fail(`"${f.title}": ${f.bad.join("; ")}`);

const s = report.stats ?? {};
if (s.expected !== expected.length || s.skipped !== 0 || s.unexpected !== 0 || s.flaky !== 0) {
  fail(`stats do not match: ${JSON.stringify(s)}, wanted expected=${expected.length} and skipped/unexpected/flaky=0`);
}
console.log(`smoke results ok: ${expected.length} of ${expected.length} expected tests passed, 0 skipped`);
