import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { build } from "esbuild";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, "..");
const PUBLIC_DIR = path.join(ROOT, "public");
const DIST_DIR = path.join(ROOT, "dist");
const CHROME_DIR = path.join(DIST_DIR, "unpacked");
const FIREFOX_DIR = path.join(DIST_DIR, "firefox");

const EXPECTED_HOST_PERMISSIONS = [
  "https://lms.astanait.edu.kz/*",
  "https://moodle-api.b3mug1.dev/*",
];

function copyRecursive(srcDir, destDir) {
  fs.mkdirSync(destDir, { recursive: true });
  for (const entry of fs.readdirSync(srcDir, { withFileTypes: true })) {
    const srcPath = path.join(srcDir, entry.name);
    const destPath = path.join(destDir, entry.name);
    if (entry.isDirectory()) {
      copyRecursive(srcPath, destPath);
    } else {
      fs.copyFileSync(srcPath, destPath);
    }
  }
}

export function validateUnpackedBundle(unpackedDir, { browserTarget = "chrome" } = {}) {
  const manifestPath = path.join(unpackedDir, "manifest.json");
  if (!fs.existsSync(manifestPath)) {
    throw new Error("Missing manifest.json in unpacked output");
  }
  const manifest = JSON.parse(fs.readFileSync(manifestPath, "utf8"));
  if (manifest.manifest_version !== 3) {
    throw new Error(`Expected manifest_version 3, got ${manifest.manifest_version}`);
  }
  if (manifest.content_scripts && manifest.content_scripts.length > 0) {
    throw new Error("Unexpected content_scripts in manifest.json");
  }

  const hosts = Array.isArray(manifest.host_permissions) ? manifest.host_permissions : [];
  const sortedActual = [...hosts].sort();
  const sortedExpected = [...EXPECTED_HOST_PERMISSIONS].sort();
  if (JSON.stringify(sortedActual) !== JSON.stringify(sortedExpected)) {
    throw new Error(`Unexpected host_permissions: ${JSON.stringify(hosts)}`);
  }

  const backgroundFile = browserTarget === "firefox"
    ? manifest.background?.scripts?.[0]
    : manifest.background?.service_worker;
  const requiredFiles = [
    backgroundFile,
    manifest.action?.default_popup,
    ...Object.values(manifest.icons ?? {}),
    ...Object.values(manifest.action?.default_icon ?? {}),
  ].filter(Boolean);

  for (const rel of requiredFiles) {
    const target = path.join(unpackedDir, rel);
    if (!fs.existsSync(target)) {
      throw new Error(`Manifest references missing file: ${rel}`);
    }
  }
}

export async function buildExtension(browserTarget = "chrome") {
  if (!["chrome", "firefox"].includes(browserTarget)) {
    throw new Error(`Unsupported browser target: ${browserTarget}`);
  }
  const tscBin = path.join(ROOT, "node_modules", "typescript", "bin", "tsc");
  execFileSync(process.execPath, [tscBin, "--noEmit"], {
    cwd: ROOT,
    stdio: "inherit",
  });

  const outputDir = browserTarget === "firefox" ? FIREFOX_DIR : CHROME_DIR;
  fs.rmSync(outputDir, { recursive: true, force: true });
  copyRecursive(PUBLIC_DIR, outputDir);

  const manifestPath = path.join(outputDir, "manifest.json");
  const manifest = JSON.parse(fs.readFileSync(manifestPath, "utf8"));
  if (browserTarget === "firefox") {
    manifest.background = { scripts: ["background.js"] };
    manifest.browser_specific_settings = {
      gecko: {
        id: "moodle-tg-session-sync@b3mug1.dev",
        strict_min_version: "140.0",
        data_collection_permissions: {
          required: ["none"],
          optional: ["websiteContent"],
        },
      },
    };
    fs.writeFileSync(manifestPath, `${JSON.stringify(manifest, null, 2)}\n`);
  }

  await build({
    entryPoints: [
      path.join(ROOT, "src", "background.ts"),
      path.join(ROOT, "src", "popup.ts"),
    ],
    outdir: outputDir,
    bundle: true,
    format: browserTarget === "firefox" ? "iife" : "esm",
    platform: "browser",
    target: browserTarget === "firefox" ? ["firefox140"] : ["chrome114"],
    sourcemap: false,
    minify: false,
    legalComments: "none",
  });

  validateUnpackedBundle(outputDir, { browserTarget });
  console.log(`Built ${browserTarget} extension at`, outputDir);
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  await buildExtension(process.argv[2] ?? "chrome");
}
