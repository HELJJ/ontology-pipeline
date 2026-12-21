// Resolve labels in graph coordinates once per layout, never during camera motion.
// Reserve every visible orb first. Relation captions yield to node captions.
export function placeLabels(
  plane: HTMLElement,
  scale: number,
  width: number,
  height: number,
) {
  if (!scale) return;
  const origin = plane.getBoundingClientRect();
  const rect = (el: Element) => {
    const box = el.getBoundingClientRect();
    return {
      x: (box.left - origin.left) / scale,
      y: (box.top - origin.top) / scale,
      w: box.width / scale,
      h: box.height / scale,
    };
  };
  const labels = [
    ...Array.from(plane.querySelectorAll<HTMLElement>(".caption")),
    ...Array.from(plane.querySelectorAll<HTMLElement>(".relation")),
  ];
  for (const el of labels) el.style.translate = "";
  const taken = Array.from(plane.querySelectorAll(".orb"), rect);
  const bounds = labels.map(rect);
  labels.forEach((el, i) => {
    const box = bounds[i];
    const clamp = (x: number, y: number) => ({
      ...box,
      x: Math.max(-width / 2 + 4, Math.min(x, width / 2 - 4 - box.w)),
      y: Math.max(-height / 2 + 5, Math.min(y, height / 2 - 5 - box.h)),
    });
    let chosen = clamp(box.x, box.y);
    const overlaps = (r: typeof chosen) =>
      taken.some(
        (t) =>
          r.x < t.x + t.w + 5 &&
          t.x < r.x + r.w + 5 &&
          r.y < t.y + t.h + 4 &&
          t.y < r.y + r.h + 4,
      );
    if (overlaps(chosen)) {
      outer: for (let d = 8; d <= 96; d += 8) {
        for (const [dx, dy] of [
          [0, -1],
          [0, 1],
          [-1, 0],
          [1, 0],
          [1, -1],
          [-1, -1],
          [-1, 1],
          [1, 1],
        ]) {
          const candidate = clamp(box.x + d * dx, box.y + d * dy);
          if (!overlaps(candidate)) {
            chosen = candidate;
            break outer;
          }
        }
      }
    }
    taken.push(chosen);
    el.style.translate = `${chosen.x - box.x}px ${chosen.y - box.y}px`;
  });
}
