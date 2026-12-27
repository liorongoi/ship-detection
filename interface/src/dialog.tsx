import { useEffect, useLayoutEffect, useRef } from 'react';

export function Dialog({ close, look, children }: { close: () => void; look?: boolean; children: React.ReactNode }) {
  const box = useRef<HTMLDialogElement>(null);
  useLayoutEffect(() => {
    const dialog = box.current!;
    dialog.showModal();
    return () => dialog.close();
  }, []);
  return <dialog ref={box} className={look ? 'look' : undefined} onCancel={(e) => { e.preventDefault(); close(); }}>{children}</dialog>;
}

/** Calls `press` when Ctrl is pressed and released alone, and not as a part of Ctrl+A or Ctrl and the mouse. */
export function useCtrl(press: () => void) {
  const now = useRef(press);
  now.current = press;
  useEffect(() => {
    let alone = false;
    const down = (event: KeyboardEvent) => { alone = event.key === 'Control' && (alone || !event.repeat) && !event.altKey && !event.shiftKey; };
    const up = (event: KeyboardEvent) => {
      if (event.key === 'Control' && alone) now.current();
      alone = false;
    };
    const other = () => { alone = false; };
    addEventListener('keydown', down);
    addEventListener('keyup', up);
    for (const event of ['pointerdown', 'wheel', 'blur']) addEventListener(event, other);
    return () => {
      removeEventListener('keydown', down);
      removeEventListener('keyup', up);
      for (const event of ['pointerdown', 'wheel', 'blur']) removeEventListener(event, other);
    };
  }, []);
}
