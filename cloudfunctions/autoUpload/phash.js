// 纯 JS 感知哈希（pHash）：JPEG 解码 → 灰度 → 32x32 Lanczos3 下采样（Pillow 语义，
// 下采样核随缩放比拉伸）→ 2D DCT-II（scipy fftpack 语义，非归一）→ 左上 8x8 低频
// 系数 vs 中值（numpy median）→ 64bit 十六进制串。
//
// 算法与本地 tools/uploader 的 Python imagehash.phash 对齐（同样的 Lanczos/DCT/中值
// 链路），仅 JPEG 解码器不同（jpeg-js vs Pillow），两两距离分布一致、阈值语义相同。
// 仍约定：云端门只比云端库的 phash，本地门只比本地缓存，互不混用、互为独立二层。
// 解码失败（gif/png/webp/坏图）返回 null → 调用方放行（fail-open），与本地门同哲学。

const jpeg = require('jpeg-js');

const HASH_SIZE = 8; // 每边取 8 个低频系数 → 64bit
const IMG_SIZE = HASH_SIZE * 4; // 32x32 缩放基准（与 imagehash 同构）
const A = 3; // Lanczos 窗口参数（与 Pillow LANCZOS 一致）

function lanczos(x) {
  if (x === 0) return 1;
  if (x <= -A || x >= A) return 0;
  const px = Math.PI * x;
  return (A * Math.sin(px) * Math.sin(px / A)) / (px * px);
}

// separable Lanczos 重采样（灰度平面 W×H → out×out，Pillow 下采样语义：
// 支持半径随缩放比拉伸 + 权重归一化，即标准的抗锯齿 Lanczos）
function resample(gray, w, h, out) {
  const scale = w / out; // >1 下采样；≤1 上采样
  const support = A * Math.max(1, scale);
  const dest = new Float64Array(out * h);
  // 水平趟：W → out
  for (let dx = 0; dx < out; dx++) {
    const center = (dx + 0.5) * scale - 0.5;
    const lo = Math.max(0, Math.floor(center - support + 0.5));
    const hi = Math.min(w - 1, Math.ceil(center + support - 0.5));
    let sum = 0;
    const weights = [];
    for (let x = lo; x <= hi; x++) {
      const wt = lanczos((x - center) / Math.max(1, scale));
      weights.push(wt);
      sum += wt;
    }
    for (let y = 0; y < h; y++) {
      let acc = 0;
      for (let i = 0; i < weights.length; i++) acc += gray[y * w + lo + i] * weights[i];
      dest[y * out + dx] = acc / sum;
    }
  }
  // 垂直趟：H → out
  const scaleV = h / out;
  const supportV = A * Math.max(1, scaleV);
  const result = new Float64Array(out * out);
  for (let dy = 0; dy < out; dy++) {
    const center = (dy + 0.5) * scaleV - 0.5;
    const lo = Math.max(0, Math.floor(center - supportV + 0.5));
    const hi = Math.min(h - 1, Math.ceil(center + supportV - 0.5));
    let sum = 0;
    const weights = [];
    for (let y = lo; y <= hi; y++) {
      const wt = lanczos((y - center) / Math.max(1, scaleV));
      weights.push(wt);
      sum += wt;
    }
    for (let x = 0; x < out; x++) {
      let acc = 0;
      for (let i = 0; i < weights.length; i++) acc += dest[(lo + i) * out + x] * weights[i];
      result[dy * out + x] = acc / sum;
    }
  }
  return result;
}

// scipy.fftpack.dct(x, type=2) 非归一语义：F[u] = 2 * Σ_x f(x)·cos(πu(2x+1)/(2N))
let DCT_COS = null;
function dct2d(plane, n) {
  if (!DCT_COS || DCT_COS.n !== n) {
    DCT_COS = { n, t: [] };
    for (let u = 0; u < n; u++) {
      DCT_COS.t[u] = [];
      for (let x = 0; x < n; x++) DCT_COS.t[u][x] = Math.cos((Math.PI * u * (2 * x + 1)) / (2 * n));
    }
  }
  const rows = new Float64Array(n * n); // 沿 x（轴1）变换
  for (let y = 0; y < n; y++) {
    for (let u = 0; u < n; u++) {
      let s = 0;
      for (let x = 0; x < n; x++) s += plane[y * n + x] * DCT_COS.t[u][x];
      rows[y * n + u] = 2 * s;
    }
  }
  const out = new Float64Array(n * n); // 沿 y（轴0）变换
  for (let v = 0; v < n; v++) {
    for (let x = 0; x < n; x++) {
      let s = 0;
      for (let y = 0; y < n; y++) s += rows[y * n + x] * DCT_COS.t[v][y];
      out[v * n + x] = 2 * s;
    }
  }
  return out;
}

function computePHash(jpegBuffer) {
  let img;
  try {
    img = jpeg.decode(jpegBuffer, { useTArray: true });
  } catch (e) {
    return null; // 非 JPEG/坏图：fail-open
  }
  const { width, height, data } = img;
  if (!width || !height) return null;

  // 灰度化（PIL convert('L') 的 ITU-R 601 语义）
  const gray = new Float64Array(width * height);
  for (let i = 0; i < width * height; i++) {
    gray[i] = (0.299 * data[i * 4] + 0.587 * data[i * 4 + 1] + 0.114 * data[i * 4 + 2]) / 1.0;
  }

  const small = resample(gray, width, height, IMG_SIZE);
  const dct = dct2d(small, IMG_SIZE);

  // 左上 8x8 低频块 + 中值（numpy 偶数长度语义：排序后取中间两数平均）
  const low = new Float64Array(HASH_SIZE * HASH_SIZE);
  for (let u = 0; u < HASH_SIZE; u++) {
    for (let v = 0; v < HASH_SIZE; v++) low[u * HASH_SIZE + v] = dct[u * IMG_SIZE + v];
  }
  const sorted = Array.from(low).sort((a, b) => a - b);
  const median = (sorted[31] + sorted[32]) / 2;

  // 位 = 系数 > 中值（imagehash 语义），行优先 MSB-first 打包 16 位 hex
  let value = 0n;
  for (let i = 0; i < HASH_SIZE * HASH_SIZE; i++) {
    if (low[i] > median) value |= 1n << BigInt(63 - i);
  }
  return value.toString(16).padStart(16, '0');
}

function hamming(hexA, hexB) {
  // 64bit 超出 Number 安全整数（2^53），必须 BigInt——parseInt 会精度截断导致距离错乱
  let v = BigInt('0x' + hexA) ^ BigInt('0x' + hexB);
  let n = 0;
  while (v) {
    v &= v - 1n;
    n++;
  }
  return n;
}

module.exports = { computePHash, hamming, HASH_SIZE };
