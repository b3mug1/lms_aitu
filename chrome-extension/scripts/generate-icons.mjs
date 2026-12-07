import fs from "node:fs";
import path from "node:path";
import zlib from "node:zlib";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ICONS_DIR = path.resolve(__dirname, "../public/icons");

function crc32(buffer) {
  let crc = 0xffffffff;
  for (let i = 0; i < buffer.length; i += 1) {
    crc ^= buffer[i];
    for (let bit = 0; bit < 8; bit += 1) {
      crc = (crc & 1) !== 0 ? (crc >>> 1) ^ 0xedb88320 : crc >>> 1;
    }
  }
  return (crc ^ 0xffffffff) >>> 0;
}

function makeChunk(type, data) {
  const typeBuf = Buffer.from(type, "ascii");
  const lenBuf = Buffer.alloc(4);
  lenBuf.writeUInt32BE(data.length, 0);
  const crcBuf = Buffer.alloc(4);
  crcBuf.writeUInt32BE(crc32(Buffer.concat([typeBuf, data])), 0);
  return Buffer.concat([lenBuf, typeBuf, data, crcBuf]);
}

function encodePng(width, height, rgba) {
  const stride = width * 4 + 1;
  const raw = Buffer.alloc(stride * height);
  for (let y = 0; y < height; y += 1) {
    raw[y * stride] = 0; // filter type None
    rgba.copy(raw, y * stride + 1, y * width * 4, (y + 1) * width * 4);
  }
  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(width, 0);
  ihdr.writeUInt32BE(height, 4);
  ihdr[8] = 8; // bit depth
  ihdr[9] = 6; // RGBA
  ihdr[10] = 0;
  ihdr[11] = 0;
  ihdr[12] = 0;

  const compressed = zlib.deflateSync(raw, { level: 9 });
  return Buffer.concat([
    Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]),
    makeChunk("IHDR", ihdr),
    makeChunk("IDAT", compressed),
    makeChunk("IEND", Buffer.alloc(0)),
  ]);
}

function drawIcon(size) {
  const rgba = Buffer.alloc(size * size * 4);
  const radius = size * 0.22;

  function setPixel(x, y, r, g, b, a = 255) {
    if (x < 0 || y < 0 || x >= size || y >= size) return;
    const idx = (y * size + x) * 4;
    rgba[idx] = r;
    rgba[idx + 1] = g;
    rgba[idx + 2] = b;
    rgba[idx + 3] = a;
  }

  // Rounded cobalt square (#1D4ED8 -> #1E40AF subtle vertical gradient)
  for (let y = 0; y < size; y += 1) {
    for (let x = 0; x < size; x += 1) {
      const cx = Math.min(Math.max(x + 0.5, radius), size - radius);
      const cy = Math.min(Math.max(y + 0.5, radius), size - radius);
      const dist = Math.hypot(x + 0.5 - cx, y + 0.5 - cy);
      if (dist <= radius) {
        const t = y / Math.max(1, size - 1);
        const r = Math.round(29 + (30 - 29) * t);
        const g = Math.round(78 + (64 - 78) * t);
        const b = Math.round(216 + (175 - 216) * t);
        setPixel(x, y, r, g, b, 255);
      }
    }
  }

  // Crisp white "M" glyph centered inside the badge
  const left = Math.round(size * 0.23);
  const right = Math.round(size * 0.77);
  const top = Math.round(size * 0.27);
  const bottom = Math.round(size * 0.73);
  const midX = (size - 1) / 2;
  const midY = Math.round(size * 0.56);
  const stroke = Math.max(2, Math.round(size * 0.11));

  const distToSegment = (px, py, x1, y1, x2, y2) => {
    const dx = x2 - x1;
    const dy = y2 - y1;
    const lenSq = dx * dx + dy * dy;
    const t = lenSq === 0 ? 0 : Math.max(0, Math.min(1, ((px - x1) * dx + (py - y1) * dy) / lenSq));
    return Math.hypot(px - (x1 + t * dx), py - (y1 + t * dy));
  };

  const segments = [
    [left, bottom, left, top],
    [left, top, midX, midY],
    [midX, midY, right, top],
    [right, top, right, bottom],
  ];

  const halfStroke = stroke / 2;
  for (let y = 0; y < size; y += 1) {
    for (let x = 0; x < size; x += 1) {
      for (const [x1, y1, x2, y2] of segments) {
        if (distToSegment(x + 0.5, y + 0.5, x1, y1, x2, y2) <= halfStroke) {
          setPixel(x, y, 255, 255, 255, 255);
          break;
        }
      }
    }
  }

  return encodePng(size, size, rgba);
}

fs.mkdirSync(ICONS_DIR, { recursive: true });
for (const size of [16, 32, 48, 128]) {
  const out = path.join(ICONS_DIR, `icon-${size}.png`);
  fs.writeFileSync(out, drawIcon(size));
}
console.log("Generated extension icons in", ICONS_DIR);
