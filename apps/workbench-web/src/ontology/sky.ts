// A single deterministic backdrop per canvas. It never takes part in graph picking.
let stored: HTMLCanvasElement | undefined;
export function paintSky(canvas: HTMLCanvasElement) {
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  if (stored) {
    canvas.width = stored.width;
    canvas.height = stored.height;
    ctx.drawImage(stored, 0, 0);
    return;
  }
  let seed = 9367;
  const random = () =>
    (seed = (Math.imul(1664525, seed) + 1013904223) >>> 0) / 4294967296;
  const grid = Float32Array.from({ length: 256 * 256 }, random);
  const sample = (x: number, y: number) => grid[(x & 255) + ((y & 255) << 8)];
  const mix = (a: number, b: number, k: number) => a + (b - a) * k;
  const smooth = (v: number) => v * v * (3 - 2 * v);
  function noise(x: number, y: number) {
    const a = Math.floor(x),
      b = Math.floor(y),
      tx = smooth(x - a);
    return mix(
      mix(sample(a, b), sample(a + 1, b), tx),
      mix(sample(a, b + 1), sample(a + 1, b + 1), tx),
      smooth(y - b),
    );
  }
  const w = (canvas.width = 900),
    h = (canvas.height = 520);
  const amplitude = Array.from({ length: 6 }, (_, i) => 2 ** (-i * 0.63));
  const field = ctx.createImageData(w, h);
  for (let y = 0; y < h; y++)
    for (let x = 0; x < w; x++) {
      const u = x / w,
        v = y / h;
      let dust = 0;
      for (let i = 0, k = 1; i < 6; i++, k *= 2)
        dust += (noise((x * k) / 112, (y * k) / 99) - 0.5) * amplitude[i];
      const band = Math.exp(
        -Math.pow((v - 0.77 + u * 0.56 + dust * 0.18) * 4, 2),
      );
      const light = Math.pow(Math.max(0, 0.57 + dust), 2) * band;
      const t = (x + y * w) * 4;
      field.data[t] = 3 + light * (9 + u * 24) + random() * 2;
      field.data[t + 1] = 9 + light * (28 - 15 * u) + random() * 2;
      field.data[t + 2] = 22 + light * (48 + 10 * u) + random() * 2;
      field.data[t + 3] = 255;
    }
  ctx.putImageData(field, 0, 0);
  // Render points at a higher resolution than the soft background.
  const raster = document.createElement("canvas");
  raster.width = w;
  raster.height = h;
  raster.getContext("2d")?.drawImage(canvas, 0, 0);
  canvas.width = w * 2;
  canvas.height = h * 2;
  ctx.drawImage(raster, 0, 0, w * 2, h * 2);
  for (let i = 0; i < 3350; i++) {
    const x = random() * w * 2,
      y = random() * h * 2,
      depth = random() ** 7;
    ctx.fillStyle = ["#d1f6ff", "#83bcff", "#ddcaff", "#89d6ff"][i % 4];
    ctx.globalAlpha = 0.18 + random() * 0.6;
    ctx.beginPath();
    ctx.arc(x, y, 0.36 + 1.04 * depth, 0, Math.PI * 2);
    ctx.fill();
    if (depth > 0.86) {
      ctx.globalAlpha = 0.1;
      ctx.beginPath();
      ctx.arc(x, y, 3.4, 0, Math.PI * 2);
      ctx.fill();
    }
  }
  stored = raster;
  raster.width = canvas.width;
  raster.height = canvas.height;
  raster.getContext("2d")?.drawImage(canvas, 0, 0);
}
