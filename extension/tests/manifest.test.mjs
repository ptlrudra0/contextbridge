import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync, existsSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";

const here = path.dirname(fileURLToPath(import.meta.url));
const ext = path.join(here, "..");
const manifest = JSON.parse(readFileSync(path.join(ext, "manifest.json"), "utf8"));

test("manifest is a valid MV3 extension with referenced files present", () => {
  assert.equal(manifest.manifest_version, 3);
  assert.ok(manifest.name && manifest.version && manifest.description);
  assert.equal(manifest.background.service_worker, "background.js");
  assert.ok(existsSync(path.join(ext, manifest.background.service_worker)));
  assert.ok(existsSync(path.join(ext, manifest.action.default_popup)));
  assert.ok(existsSync(path.join(ext, manifest.options_page)));
  for (const script of manifest.content_scripts.flatMap((entry) => entry.js)) {
    assert.ok(existsSync(path.join(ext, script)), `missing content script ${script}`);
  }
  for (const icon of Object.values(manifest.icons)) {
    assert.ok(existsSync(path.join(ext, icon)), `missing icon ${icon}`);
  }
});

test("manifest requests only permissions the extension uses", () => {
  const perms = new Set(manifest.permissions);
  for (const required of ["storage", "alarms", "activeTab", "contextMenus"]) {
    assert.ok(perms.has(required), `missing permission ${required}`);
  }
  assert.ok(!perms.has("tabs"), "tabs permission is not needed (host permissions cover url/title)");
  assert.ok(!perms.has("webRequest") && !perms.has("cookies"), "no network interception or cookie permissions");
  assert.ok(!perms.has("history"), "no browsing history permission");
  for (const pattern of manifest.host_permissions) {
    assert.ok(["http://*/*", "https://*/*"].includes(pattern), `unexpected host permission ${pattern}`);
  }
});

test("popup and options pages load only local scripts and no inline handlers", () => {
  for (const file of ["popup.html", "options.html"]) {
    const html = readFileSync(path.join(ext, file), "utf8");
    assert.ok(!/<script[^>]+src=["']https?:/i.test(html), `${file} must not load remote scripts`);
    assert.ok(!/onclick=|onload=|onerror=/i.test(html), `${file} should not use inline event handlers`);
    for (const match of html.matchAll(/<script[^>]+src=["']([^"']+)["']/g)) {
      assert.ok(existsSync(path.join(ext, match[1])), `${file} references missing script ${match[1]}`);
    }
    for (const match of html.matchAll(/<link[^>]+href=["']([^"']+)["']/g)) {
      assert.ok(existsSync(path.join(ext, match[1])), `${file} references missing stylesheet ${match[1]}`);
    }
  }
});

test("all extension scripts parse as classic scripts (no modules/eval)", async () => {
  const vm = await import("node:vm");
  for (const file of ["lib.js", "background.js", "adapters.js", "content.js", "popup.js", "options.js"]) {
    const source = readFileSync(path.join(ext, file), "utf8");
    assert.ok(!/\beval\s*\(/.test(source), `${file} must not call eval`);
    assert.ok(!/new Function\s*\(/.test(source), `${file} must not use new Function`);
    // Compile only; browser APIs are not executed here.
    new vm.Script(source, { filename: file });
  }
});
