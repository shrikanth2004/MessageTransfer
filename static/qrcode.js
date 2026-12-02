/**
 * qrcode.js — Pure client-side ISO/IEC 18004 QR Code SVG generator (Byte mode, ECC Level M, Versions 1-10)
 * Zero external dependencies. Works offline and in any browser.
 */
(function (global) {
  'use strict';

  // Version configs for Error Correction Level M (Versions 1..10):
  // [totalDataCodewords, ecPerBlock, g1Blocks, g1Data, g2Blocks, g2Data]
  const VERSIONS_M = {
    1:  [16,  10, 1, 16, 0, 0],
    2:  [28,  16, 1, 28, 0, 0],
    3:  [44,  26, 1, 44, 0, 0],
    4:  [64,  18, 2, 32, 0, 0],
    5:  [86,  24, 2, 43, 0, 0],
    6:  [108, 16, 4, 27, 0, 0],
    7:  [124, 18, 4, 31, 0, 0],
    8:  [154, 22, 2, 38, 2, 39],
    9:  [182, 22, 3, 36, 2, 37],
    10: [216, 26, 4, 43, 1, 44],
  };

  const ALIGNMENT_POS = {
    1: [],
    2: [6, 18],
    3: [6, 22],
    4: [6, 26],
    5: [6, 30],
    6: [6, 34],
    7: [6, 22, 38],
    8: [6, 24, 42],
    9: [6, 26, 46],
    10: [6, 28, 50],
  };

  // Precomputed 15-bit format info for ECC Level M (00) + mask 0..7, XOR 0x5412
  const FORMAT_M = [
    0x5412, 0x5125, 0x5e7c, 0x5b4b,
    0x45f9, 0x40ce, 0x4f97, 0x4aa0,
  ];

  // Precomputed 18-bit version info for Versions 7..10
  const VERSION_BITS = {
    7:  0x07c94,
    8:  0x085bc,
    9:  0x09a99,
    10: 0x0a4d3,
  };

  // GF(256) log / exp tables (primitive polynomial 0x11d)
  const EXP = new Uint8Array(512);
  const LOG = new Uint8Array(256);
  (function initGF() {
    let x = 1;
    for (let i = 0; i < 255; i++) {
      EXP[i] = x;
      LOG[x] = i;
      x <<= 1;
      if (x & 0x100) x ^= 0x11d;
    }
    for (let i = 255; i < 512; i++) {
      EXP[i] = EXP[i - 255];
    }
  })();

  function gfMul(a, b) {
    if (a === 0 || b === 0) return 0;
    return EXP[LOG[a] + LOG[b]];
  }

  function rsGeneratorPoly(degree) {
    let poly = [1];
    for (let i = 0; i < degree; i++) {
      const next = new Array(poly.length + 1).fill(0);
      const factor = EXP[i];
      for (let j = 0; j < poly.length; j++) {
        next[j] ^= poly[j];
        next[j + 1] ^= gfMul(poly[j], factor);
      }
      poly = next;
    }
    return poly;
  }

  function rsEncode(data, ecLen) {
    const gen = rsGeneratorPoly(ecLen);
    const res = new Uint8Array(data.length + ecLen);
    res.set(data);
    for (let i = 0; i < data.length; i++) {
      const coef = res[i];
      if (coef !== 0) {
        for (let j = 0; j < gen.length; j++) {
          res[i + j] ^= gfMul(gen[j], coef);
        }
      }
    }
    return res.slice(data.length);
  }

  function pickVersion(byteLen) {
    for (let v = 1; v <= 10; v++) {
      const ccBits = v < 10 ? 8 : 16;
      const availBits = VERSIONS_M[v][0] * 8;
      const neededBits = 4 + ccBits + byteLen * 8;
      if (neededBits <= availBits) return v;
    }
    throw new Error('QR payload exceeds supported length (max ~213 bytes).');
  }

  function buildCodewords(bytes, version) {
    const [totalData, ecLen, g1B, g1D, g2B, g2D] = VERSIONS_M[version];
    const bits = [];

    function pushBits(val, count) {
      for (let i = count - 1; i >= 0; i--) {
        bits.push((val >>> i) & 1);
      }
    }

    // Mode: Byte (0100)
    pushBits(0b0100, 4);
    pushBits(bytes.length, version < 10 ? 8 : 16);
    for (let i = 0; i < bytes.length; i++) {
      pushBits(bytes[i], 8);
    }

    const totalDataBits = totalData * 8;
    const terminator = Math.min(4, totalDataBits - bits.length);
    pushBits(0, terminator);

    while (bits.length % 8 !== 0) bits.push(0);

    const dataBytes = [];
    for (let i = 0; i < bits.length; i += 8) {
      let b = 0;
      for (let j = 0; j < 8; j++) b = (b << 1) | bits[i + j];
      dataBytes.push(b);
    }

    const pad = [0xec, 0x11];
    let p = 0;
    while (dataBytes.length < totalData) {
      dataBytes.push(pad[p & 1]);
      p++;
    }

    // Split into RS blocks
    const dataBlocks = [];
    const ecBlocks = [];
    let offset = 0;

    for (let i = 0; i < g1B; i++) {
      const blk = Uint8Array.from(dataBytes.slice(offset, offset + g1D));
      offset += g1D;
      dataBlocks.push(blk);
      ecBlocks.push(rsEncode(blk, ecLen));
    }
    for (let i = 0; i < g2B; i++) {
      const blk = Uint8Array.from(dataBytes.slice(offset, offset + g2D));
      offset += g2D;
      dataBlocks.push(blk);
      ecBlocks.push(rsEncode(blk, ecLen));
    }

    const interleaved = [];
    const maxDataLen = Math.max(g1D, g2D);
    for (let i = 0; i < maxDataLen; i++) {
      for (let b = 0; b < dataBlocks.length; b++) {
        if (i < dataBlocks[b].length) interleaved.push(dataBlocks[b][i]);
      }
    }
    for (let i = 0; i < ecLen; i++) {
      for (let b = 0; b < ecBlocks.length; b++) {
        interleaved.push(ecBlocks[b][i]);
      }
    }
    return interleaved;
  }

  function createMatrix(version) {
    const size = version * 4 + 17;
    const mod = Array.from({ length: size }, () => new Int8Array(size)); // 0=unset, 1=light, 2=dark
    const func = Array.from({ length: size }, () => new Uint8Array(size));

    function setFunc(r, c, dark) {
      if (r >= 0 && r < size && c >= 0 && c < size) {
        mod[r][c] = dark ? 2 : 1;
        func[r][c] = 1;
      }
    }

    function drawFinder(r0, c0) {
      for (let dr = -1; dr <= 7; dr++) {
        for (let dc = -1; dc <= 7; dc++) {
          const r = r0 + dr;
          const c = c0 + dc;
          if (r < 0 || r >= size || c < 0 || c >= size) continue;
          const inBox = dr >= 0 && dr <= 6 && dc >= 0 && dc <= 6;
          const dark =
            inBox &&
            (dr === 0 || dr === 6 || dc === 0 || dc === 6 || (dr >= 2 && dr <= 4 && dc >= 2 && dc <= 4));
          setFunc(r, c, dark);
        }
      }
    }

    drawFinder(0, 0);
    drawFinder(0, size - 7);
    drawFinder(size - 7, 0);

    // Alignment patterns
    const centers = ALIGNMENT_POS[version];
    for (let i = 0; i < centers.length; i++) {
      for (let j = 0; j < centers.length; j++) {
        const cr = centers[i];
        const cc = centers[j];
        if (func[cr][cc]) continue;
        for (let dr = -2; dr <= 2; dr++) {
          for (let dc = -2; dc <= 2; dc++) {
            const dark = Math.abs(dr) === 2 || Math.abs(dc) === 2 || (dr === 0 && dc === 0);
            setFunc(cr + dr, cc + dc, dark);
          }
        }
      }
    }

    // Timing patterns
    for (let i = 8; i < size - 8; i++) {
      if (!func[6][i]) setFunc(6, i, i % 2 === 0);
      if (!func[i][6]) setFunc(i, 6, i % 2 === 0);
    }

    // Dark module + reserve format areas
    setFunc(size - 8, 8, true);
    for (let i = 0; i < 9; i++) {
      if (!func[8][i]) func[8][i] = 1;
      if (!func[i][8]) func[i][8] = 1;
    }
    for (let i = size - 8; i < size; i++) {
      if (!func[8][i]) func[8][i] = 1;
      if (!func[i][8]) func[i][8] = 1;
    }

    // Version info (v >= 7)
    if (version >= 7) {
      const vBits = VERSION_BITS[version];
      for (let i = 0; i < 18; i++) {
        const dark = ((vBits >>> i) & 1) === 1;
        const a = Math.floor(i / 3);
        const b = size - 11 + (i % 3);
        setFunc(a, b, dark);
        setFunc(b, a, dark);
      }
    }

    return { size, mod, func };
  }

  function placeData(matrix, codewords) {
    const { size, mod, func } = matrix;
    let bitIdx = 0;
    const totalBits = codewords.length * 8;
    let up = true;

    for (let right = size - 1; right >= 1; right -= 2) {
      if (right === 6) right = 5;
      for (let step = 0; step < size; step++) {
        const r = up ? size - 1 - step : step;
        for (let k = 0; k < 2; k++) {
          const c = right - k;
          if (func[r][c]) continue;
          let dark = false;
          if (bitIdx < totalBits) {
            const byte = codewords[bitIdx >>> 3];
            dark = ((byte >>> (7 - (bitIdx & 7))) & 1) === 1;
            bitIdx++;
          }
          mod[r][c] = dark ? 2 : 1;
        }
      }
      up = !up;
    }
  }

  function applyMask(matrix, maskId) {
    const { size, mod, func } = matrix;
    const out = Array.from({ length: size }, (_, r) => new Uint8Array(size));
    for (let r = 0; r < size; r++) {
      for (let c = 0; c < size; c++) {
        let dark = mod[r][c] === 2;
        if (!func[r][c]) {
          let flip = false;
          switch (maskId) {
            case 0: flip = (r + c) % 2 === 0; break;
            case 1: flip = r % 2 === 0; break;
            case 2: flip = c % 3 === 0; break;
            case 3: flip = (r + c) % 3 === 0; break;
            case 4: flip = (Math.floor(r / 2) + Math.floor(c / 3)) % 2 === 0; break;
            case 5: flip = ((r * c) % 2) + ((r * c) % 3) === 0; break;
            case 6: flip = (((r * c) % 2) + ((r * c) % 3)) % 2 === 0; break;
            case 7: flip = (((r + c) % 2) + ((r * c) % 3)) % 2 === 0; break;
          }
          if (flip) dark = !dark;
        }
        out[r][c] = dark ? 1 : 0;
      }
    }

    // Write format info (bit 0 = LSB .. bit 14 = MSB per ISO 18004)
    const fmt = FORMAT_M[maskId];
    for (let i = 0; i < 15; i++) {
      const bit = (fmt >>> i) & 1;
      // Vertical strip: top-left (0..8) and bottom-left (size-7..size-1)
      if (i < 6) out[i][8] = bit;
      else if (i < 8) out[i + 1][8] = bit;
      else out[size - 15 + i][8] = bit;

      // Horizontal strip: top-right (size-1..size-8) and top-left (7..0)
      if (i < 8) out[8][size - 1 - i] = bit;
      else if (i === 8) out[8][7] = bit;
      else out[8][14 - i] = bit;
    }
    return out;
  }

  function scoreMask(grid) {
    const n = grid.length;
    let score = 0;

    // N1: 5+ consecutive same color in row or col
    for (let r = 0; r < n; r++) {
      let runRow = 1;
      let runCol = 1;
      for (let c = 1; c < n; c++) {
        if (grid[r][c] === grid[r][c - 1]) {
          runRow++;
          if (runRow === 5) score += 3;
          else if (runRow > 5) score += 1;
        } else {
          runRow = 1;
        }
        if (grid[c][r] === grid[c - 1][r]) {
          runCol++;
          if (runCol === 5) score += 3;
          else if (runCol > 5) score += 1;
        } else {
          runCol = 1;
        }
      }
    }

    // N2: 2x2 blocks
    for (let r = 0; r < n - 1; r++) {
      for (let c = 0; c < n - 1; c++) {
        const v = grid[r][c];
        if (v === grid[r][c + 1] && v === grid[r + 1][c] && v === grid[r + 1][c + 1]) {
          score += 3;
        }
      }
    }

    // N3: finder-like patterns 10111010000 or 00001011101
    function checkPattern(arr) {
      let hits = 0;
      for (let i = 0; i <= n - 11; i++) {
        const matchA =
          arr[i] === 1 && arr[i + 1] === 0 && arr[i + 2] === 1 && arr[i + 3] === 1 &&
          arr[i + 4] === 1 && arr[i + 5] === 0 && arr[i + 6] === 1 && arr[i + 7] === 0 &&
          arr[i + 8] === 0 && arr[i + 9] === 0 && arr[i + 10] === 0;
        const matchB =
          arr[i] === 0 && arr[i + 1] === 0 && arr[i + 2] === 0 && arr[i + 3] === 0 &&
          arr[i + 4] === 1 && arr[i + 5] === 0 && arr[i + 6] === 1 && arr[i + 7] === 1 &&
          arr[i + 8] === 1 && arr[i + 9] === 0 && arr[i + 10] === 1;
        if (matchA || matchB) hits++;
      }
      return hits * 40;
    }

    const colBuf = new Uint8Array(n);
    for (let r = 0; r < n; r++) {
      score += checkPattern(grid[r]);
      for (let c = 0; c < n; c++) colBuf[c] = grid[c][r];
      score += checkPattern(colBuf);
    }

    // N4: dark ratio
    let dark = 0;
    for (let r = 0; r < n; r++) {
      for (let c = 0; c < n; c++) dark += grid[r][c];
    }
    const pct = (dark * 100) / (n * n);
    const k = Math.floor(Math.abs(pct - 50) / 5);
    score += k * 10;

    return score;
  }

  function encodeQR(text) {
    const utf8 = new TextEncoder().encode(text);
    const version = pickVersion(utf8.length);
    const codewords = buildCodewords(utf8, version);
    const matrix = createMatrix(version);
    placeData(matrix, codewords);

    let bestGrid = null;
    let bestScore = Infinity;
    for (let m = 0; m < 8; m++) {
      const grid = applyMask(matrix, m);
      const s = scoreMask(grid);
      if (s < bestScore) {
        bestScore = s;
        bestGrid = grid;
      }
    }
    return bestGrid;
  }

  function renderQrSvg(text, sizePx) {
    const grid = encodeQR(text);
    const n = grid.length;
    const quiet = 3;
    const total = n + quiet * 2;
    const px = sizePx || 180;

    let d = '';
    for (let r = 0; r < n; r++) {
      for (let c = 0; c < n; c++) {
        if (grid[r][c]) {
          d += `M${c + quiet},${r + quiet}h1v1h-1z`;
        }
      }
    }

    return (
      `<svg xmlns="http://www.w3.org/2000/svg" width="${px}" height="${px}" viewBox="0 0 ${total} ${total}" shape-rendering="crispEdges" role="img" aria-label="QR code for transfer link">` +
      `<rect width="${total}" height="${total}" fill="#FFFFFF"/>` +
      `<path d="${d}" fill="#09090B"/>` +
      `</svg>`
    );
  }

  global.encodeQRMatrix = encodeQR;
  global.renderQrSvg = renderQrSvg;
})(typeof window !== 'undefined' ? window : globalThis);
