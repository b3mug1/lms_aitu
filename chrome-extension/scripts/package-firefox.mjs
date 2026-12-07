import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { buildExtension } from "./build.mjs";
import { buildZipBuffer } from "./package-cws.mjs";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, "..");
const FIREFOX_DIR = path.join(ROOT, "dist", "firefox");
const ZIP_PATH = path.join(ROOT, "dist", "moodle-tg-extension-firefox.zip");

function collectFiles(baseDir, prefix = "") {
  const files = [];
  const entries = fs.readdirSync(baseDir, { withFileTypes: true }).sort((a, b) => a.name.localeCompare(b.name));
  for (const entry of entries) {
    const fullPath = path.join(baseDir, entry.name);
    const relativePath = prefix ? `${prefix}/${entry.name}` : entry.name;
    if (entry.isDirectory()) {
      files.push(...collectFiles(fullPath, relativePath));
    } else {
      files.push({ fullPath, relPath: relativePath });
    }
  }
  return files;
}

await buildExtension("firefox");
const bundle = buildZipBuffer(collectFiles(FIREFOX_DIR));
fs.writeFileSync(ZIP_PATH, bundle);
console.log(`Packaged Firefox Add-on ( ${bundle.length} bytes) -> ${ZIP_PATH}`);
