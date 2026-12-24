/** Runs in the page: visible words whose contrast is below WCAG 2.2 AA (UI-7). */
export function faint() {
  const canvas = document.createElement('canvas');
  canvas.width = canvas.height = 1;
  const c = canvas.getContext('2d', { willReadFrequently: true });
  const over = (colours) => { // paints them on each other, the furthest first
    c.fillStyle = '#fff';
    c.fillRect(0, 0, 1, 1);
    for (const colour of colours) { c.fillStyle = colour; c.fillRect(0, 0, 1, 1); }
    return [...c.getImageData(0, 0, 1, 1).data].slice(0, 3);
  };
  const light = (rgb) => rgb.map((v) => v / 255).map((v) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4)).reduce((sum, v, i) => sum + v * [0.2126, 0.7152, 0.0722][i], 0);
  const found = [];
  for (const at of document.querySelectorAll('body *')) {
    const words = [...at.childNodes].filter((n) => n.nodeType === 3).map((n) => n.data.trim()).join(' ').trim();
    if (!words || !at.checkVisibility({ opacityProperty: true, visibilityProperty: true }) || at.closest(':disabled, .maplibregl-map, #toast, option')) continue;
    const behind = [];
    let picture = false;
    for (let up = at; up; up = up.parentElement) {
      const style = getComputedStyle(up);
      behind.unshift(style.backgroundColor);
      if (style.backgroundImage !== 'none') { picture = true; break; }
      if (/^rgb\(/.test(style.backgroundColor)) break;
    }
    if (picture) continue; // words on a photograph are checked by eye
    const style = getComputedStyle(at);
    const [a, b] = [light(over(behind)), light(over([...behind, style.color]))].sort((x, y) => y - x);
    const size = parseFloat(style.fontSize);
    const large = size >= 24 || (size >= 18.66 && Number(style.fontWeight) >= 700);
    const contrast = (a + 0.05) / (b + 0.05);
    if (contrast < (large ? 3 : 4.5)) found.push(`${contrast.toFixed(2)} "${words.slice(0, 40)}" ${style.color} on ${behind.at(0)}`);
  }
  return found;
}
