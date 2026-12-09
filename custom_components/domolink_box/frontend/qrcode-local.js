/**
 * DomoLink Box — Standalone Local QR Code SVG Generator (Zero External CDN)
 * Implements ISO/IEC 18004 QR Code (Versions 1..10, ECC Level L, Byte Mode)
 * Specifically tailored for WIFI:T:WPA;S:<ssid>;P:<key>;; payloads.
 */

const GF_EXP = new Uint8Array(512);
const GF_LOG = new Uint8Array(256);
(function initGalois() {
  let x = 1;
  for (let i = 0; i < 255; i++) {
    GF_EXP[i] = x;
    GF_LOG[x] = i;
    x <<= 1;
    if (x & 0x100) x ^= 0x11d;
  }
  for (let i = 255; i < 512; i++) {
    GF_EXP[i] = GF_EXP[i - 255];
  }
})();

function gfMul(a, b) {
  if (a === 0 || b === 0) return 0;
  return GF_EXP[GF_LOG[a] + GF_LOG[b]];
}

function rsGeneratorPoly(degree) {
  let poly = [1];
  for (let i = 0; i < degree; i++) {
    const next = new Array(poly.length + 1).fill(0);
    const root = GF_EXP[i];
    for (let j = 0; j < poly.length; j++) {
      next[j] ^= poly[j];
      next[j + 1] ^= gfMul(poly[j], root);
    }
    poly = next;
  }
  return poly;
}

function rsEncode(data, ecLen) {
  const gen = rsGeneratorPoly(ecLen);
  const rem = new Uint8Array(ecLen);
  for (let i = 0; i < data.length; i++) {
    const factor = data[i] ^ rem[0];
    for (let j = 0; j < ecLen - 1; j++) {
      rem[j] = rem[j + 1] ^ gfMul(gen[j + 1], factor);
    }
    rem[ecLen - 1] = gfMul(gen[ecLen], factor);
  }
  return rem;
}

// Version 1..10 ECC Level L parameters: [totalDataCodewords, ecCodewordsPerBlock, numBlocks, alignmentPositions]
const VERSION_TABLE_L = [
  null,
  { dataCw: 19, ecCw: 7, blocks: 1, align: [] },
  { dataCw: 34, ecCw: 10, blocks: 1, align: [6, 18] },
  { dataCw: 55, ecCw: 15, blocks: 1, align: [6, 22] },
  { dataCw: 80, ecCw: 20, blocks: 1, align: [6, 26] },
  { dataCw: 108, ecCw: 26, blocks: 1, align: [6, 30] },
  { dataCw: 136, ecCw: 18, blocks: 2, align: [6, 34] },
  { dataCw: 156, ecCw: 20, blocks: 2, align: [6, 22, 38] },
  { dataCw: 194, ecCw: 24, blocks: 2, align: [6, 24, 42] },
  { dataCw: 232, ecCw: 30, blocks: 2, align: [6, 26, 46] },
];

export function buildWifiQrPayload(ssid, password) {
  const esc = (s) => String(s || "").replace(/([\\;,:"])/g, "\\$1");
  if (!password) {
    return `WIFI:T:nopass;S:${esc(ssid)};;`;
  }
  return `WIFI:T:WPA;S:${esc(ssid)};P:${esc(password)};;`;
}

export function renderQrSvg(text, sizePx = 188) {
  const bytes = new TextEncoder().encode(String(text || ""));
  let ver = 1;
  while (ver <= 9) {
    const cap = VERSION_TABLE_L[ver].dataCw - (ver <= 9 ? 2 : 3);
    if (bytes.length <= cap) break;
    ver++;
  }
  if (ver > 9) return "";

  const spec = VERSION_TABLE_L[ver];
  const bits = [];
  const pushBits = (val, len) => {
    for (let i = len - 1; i >= 0; i--) bits.push((val >>> i) & 1);
  };

  // Mode indicator: Byte (0100), count (8 bits for v1..9)
  pushBits(0b0100, 4);
  pushBits(bytes.length, 8);
  for (const b of bytes) pushBits(b, 8);

  const maxBits = spec.dataCw * 8;
  pushBits(0, Math.min(4, maxBits - bits.length));
  while (bits.length % 8 !== 0) bits.push(0);

  const dataBytes = new Uint8Array(spec.dataCw);
  for (let i = 0; i < bits.length / 8; i++) {
    let v = 0;
    for (let b = 0; b < 8; b++) v = (v << 1) | bits[i * 8 + b];
    dataBytes[i] = v;
  }
  const pads = [0xec, 0x11];
  for (let i = bits.length / 8, p = 0; i < spec.dataCw; i++, p ^= 1) {
    dataBytes[i] = pads[p];
  }

  // Interleave blocks (1 or 2 equal blocks for v1..9 Level L)
  const blockLen = spec.dataCw / spec.blocks;
  const dataBlocks = [];
  const ecBlocks = [];
  for (let b = 0; b < spec.blocks; b++) {
    const slice = dataBytes.slice(b * blockLen, (b + 1) * blockLen);
    dataBlocks.push(slice);
    ecBlocks.push(rsEncode(slice, spec.ecCw));
  }

  const codewords = [];
  for (let i = 0; i < blockLen; i++) {
    for (let b = 0; b < spec.blocks; b++) codewords.push(dataBlocks[b][i]);
  }
  for (let i = 0; i < spec.ecCw; i++) {
    for (let b = 0; b < spec.blocks; b++) codewords.push(ecBlocks[b][i]);
  }

  const n = ver * 4 + 17;
  const grid = Array.from({ length: n }, () => new Int8Array(n).fill(0));
  const reserved = Array.from({ length: n }, () => new Uint8Array(n).fill(0));

  const setFunc = (r, c, dark) => {
    if (r < 0 || r >= n || c < 0 || c >= n) return;
    grid[r][c] = dark ? 1 : 0;
    reserved[r][c] = 1;
  };

  const placeFinder = (row, col) => {
    for (let dr = -1; dr <= 7; dr++) {
      for (let dc = -1; dc <= 7; dc++) {
        const inOuter = dr >= 0 && dr <= 6 && dc >= 0 && dc <= 6;
        const onBorder = dr === 0 || dr === 6 || dc === 0 || dc === 6;
        const inCore = dr >= 2 && dr <= 4 && dc >= 2 && dc <= 4;
        setFunc(row + dr, col + dc, inOuter && (onBorder || inCore));
      }
    }
  };

  placeFinder(0, 0);
  placeFinder(0, n - 7);
  placeFinder(n - 7, 0);

  // Alignment patterns
  const pos = spec.align;
  for (let i = 0; i < pos.length; i++) {
    for (let j = 0; j < pos.length; j++) {
      if ((i === 0 && j === 0) || (i === 0 && j === pos.length - 1) || (i === pos.length - 1 && j === 0)) {
        continue;
      }
      const cr = pos[i];
      const cc = pos[j];
      for (let dr = -2; dr <= 2; dr++) {
        for (let dc = -2; dc <= 2; dc++) {
          setFunc(cr + dr, cc + dc, Math.max(Math.abs(dr), Math.abs(dc)) !== 1);
        }
      }
    }
  }

  // Timing patterns
  for (let i = 8; i < n - 8; i++) {
    if (!reserved[6][i]) setFunc(6, i, i % 2 === 0);
    if (!reserved[i][6]) setFunc(i, 6, i % 2 === 0);
  }

  // Dark module & reserve format info slots
  setFunc(4 * ver + 9, 8, true);
  for (let i = 0; i < 9; i++) {
    if (!reserved[8][i]) reserved[8][i] = 1;
    if (!reserved[i][8]) reserved[i][8] = 1;
  }
  for (let i = 0; i < 8; i++) {
    reserved[8][n - 1 - i] = 1;
    reserved[n - 1 - i][8] = 1;
  }

  // Zig-zag data placement with mask 0 ((r + c) % 2 === 0)
  let bitIdx = 0;
  const totalCwBits = codewords.length * 8;
  let upward = true;
  for (let right = n - 1; right >= 1; right -= 2) {
    if (right === 6) right = 5;
    for (let vert = 0; vert < n; vert++) {
      const r = upward ? n - 1 - vert : vert;
      for (let j = 0; j < 2; j++) {
        const c = right - j;
        if (reserved[r][c]) continue;
        let bit = 0;
        if (bitIdx < totalCwBits) {
          bit = (codewords[bitIdx >>> 3] >>> (7 - (bitIdx & 7))) & 1;
          bitIdx++;
        }
        if ((r + c) % 2 === 0) bit ^= 1;
        grid[r][c] = bit;
      }
    }
    upward = !upward;
  }

  // Format bits for ECC Level L (01) + Mask 0 (000) -> BCH & XOR 0x5412 => 0x77c4
  const fmt = 0x77c4;
  const fmtBit = (i) => ((fmt >>> i) & 1) === 1;
  for (let i = 0; i <= 5; i++) setFunc(8, i, fmtBit(i));
  setFunc(8, 7, fmtBit(6));
  setFunc(8, 8, fmtBit(7));
  setFunc(7, 8, fmtBit(8));
  for (let i = 9; i < 15; i++) setFunc(14 - i, 8, fmtBit(i));
  for (let i = 0; i < 8; i++) setFunc(8, n - 1 - i, fmtBit(i));
  for (let i = 8; i < 15; i++) setFunc(n - 15 + i, 8, fmtBit(i));

  const quiet = 3;
  const total = n + quiet * 2;
  let path = "";
  for (let r = 0; r < n; r++) {
    for (let c = 0; c < n; c++) {
      if (grid[r][c]) {
        path += `M${c + quiet},${r + quiet}h1v1h-1z`;
      }
    }
  }

  return `<svg xmlns="http://www.w3.org/2000/svg" width="${Number(sizePx)}" height="${Number(sizePx)}" viewBox="0 0 ${total} ${total}" shape-rendering="crispEdges" role="img" aria-label="QR Code Wi-Fi"><rect width="${total}" height="${total}" rx="2" fill="#ffffff"/><path d="${path}" fill="#0d1117"/></svg>`;
}
