/** Names everything that is cut off by the window or by its own panel, or that would scroll. */
export function misfits() {
  const found = [];
  const dialog = document.querySelector('dialog[open]');
  for (const e of (dialog ?? document).querySelectorAll('button, input, select, h1, h2, h3, p, dt, dd, small, label, kbd')) {
    const box = e.getBoundingClientRect();
    if (!e.checkVisibility() || !box.width || e.closest('#toast, .talk')) continue; // the conversation of the assistant scrolls
    let [left, top, right, bottom] = [0, 0, innerWidth, innerHeight];
    for (let p = e.parentElement; p; p = p.parentElement) {
      if (getComputedStyle(p).overflow === 'visible') continue;
      const b = p.getBoundingClientRect();
      [left, top, right, bottom] = [Math.max(left, b.left), Math.max(top, b.top), Math.min(right, b.right), Math.min(bottom, b.bottom)];
    }
    if (box.left < left - 1.5 || box.top < top - 1.5 || box.right > right + 1.5 || box.bottom > bottom + 1.5) {
      found.push(`${e.tagName} ${(e.textContent || e.id).trim().slice(0, 30)}`);
    }
  }
  for (const e of document.querySelectorAll(':not(.talk)')) {
    if (/auto|scroll/.test(getComputedStyle(e).overflowY) && e.scrollHeight > e.clientHeight + 2) found.push(`${e.tagName} scrolls`);
  }
  return found;
}
