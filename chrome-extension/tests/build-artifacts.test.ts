import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import test from "node:test";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, "..");
const PUBLIC_MANIFEST = path.join(ROOT, "public", "manifest.json");
const UNPACKED_DIR = path.join(ROOT, "dist", "unpacked");
const CWS_ZIP = path.join(ROOT, "dist", "moodle-tg-extension-cws.zip");
const FIREFOX_DIR = path.join(ROOT, "dist", "firefox");
const FIREFOX_ZIP = path.join(ROOT, "dist", "moodle-tg-extension-firefox.zip");

function readZipEntries(zipBuffer: Buffer): string[] {
  const names: string[] = [];
  let offset = 0;
  while (offset + 30 <= zipBuffer.length) {
    const sig = zipBuffer.readUInt32BE(offset);
    if (sig !== 0x504b0304) {
      break;
    }
    const compSize = zipBuffer.readUInt32LE(offset + 18);
    const nameLen = zipBuffer.readUInt16LE(offset + 26);
    const extraLen = zipBuffer.readUInt16LE(offset + 28);
    const name = zipBuffer.subarray(offset + 30, offset + 30 + nameLen).toString("utf8");
    names.push(name);
    offset += 30 + nameLen + extraLen + compSize;
  }
  return names;
}

test("manifest.json grants access ONLY to Moodle domain and moodle-api.b3mug1.dev", () => {
  const manifest = JSON.parse(fs.readFileSync(PUBLIC_MANIFEST, "utf8"));

  assert.equal(manifest.manifest_version, 3);
  assert.deepEqual(manifest.permissions.slice().sort(), ["alarms", "cookies", "storage"]);
  assert.deepEqual(manifest.host_permissions.slice().sort(), [
    "https://lms.astanait.edu.kz/*",
    "https://moodle-api.b3mug1.dev/*",
  ]);
  assert.equal(manifest.content_scripts, undefined);
});

test("unpacked build and Chrome Web Store ZIP contain all required artifacts", () => {
  assert.equal(fs.existsSync(path.join(UNPACKED_DIR, "manifest.json")), true);
  assert.equal(fs.existsSync(path.join(UNPACKED_DIR, "background.js")), true);
  assert.equal(fs.existsSync(path.join(UNPACKED_DIR, "popup.js")), true);
  assert.equal(fs.existsSync(path.join(UNPACKED_DIR, "popup.html")), true);
  assert.equal(fs.existsSync(path.join(UNPACKED_DIR, "popup.css")), true);

  assert.equal(fs.existsSync(CWS_ZIP), true);
  const zipBuf = fs.readFileSync(CWS_ZIP);
  const entries = readZipEntries(zipBuf);

  for (const required of [
    "manifest.json",
    "background.js",
    "popup.js",
    "popup.html",
    "popup.css",
    "icons/icon-16.png",
    "icons/icon-32.png",
    "icons/icon-48.png",
    "icons/icon-128.png",
  ]) {
    assert.ok(entries.includes(required), `Missing ${required} in CWS ZIP`);
  }
});

test("Firefox package uses event background and requests Moodle-data consent", () => {
  const manifest = JSON.parse(
    fs.readFileSync(path.join(FIREFOX_DIR, "manifest.json"), "utf8"),
  );
  assert.equal(manifest.manifest_version, 3);
  assert.deepEqual(manifest.background, { scripts: ["background.js"] });
  assert.equal(manifest.browser_specific_settings.gecko.strict_min_version, "140.0");
  assert.deepEqual(
    manifest.browser_specific_settings.gecko.data_collection_permissions,
    { required: ["none"], optional: ["websiteContent"] },
  );
  assert.equal(fs.existsSync(path.join(FIREFOX_DIR, "background.js")), true);
  assert.equal(fs.existsSync(FIREFOX_ZIP), true);
  assert.ok(readZipEntries(fs.readFileSync(FIREFOX_ZIP)).includes("manifest.json"));
});
