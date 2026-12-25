import { useEffect, useLayoutEffect, useRef, useState } from 'react';

export function Dialog({ close, look, children }: { close: () => void; look?: boolean; children: React.ReactNode }) {
  const box = useRef<HTMLDialogElement>(null);
  useLayoutEffect(() => {
    const dialog = box.current!;
    dialog.showModal();
    return () => dialog.close();
  }, []);
  return <dialog ref={box} className={look ? 'look' : undefined} onCancel={(e) => { e.preventDefault(); close(); }}>{children}</dialog>;
}

/** Whether Ctrl is held down. It shows the boxes of the ships. */
export function useCtrl(): boolean {
  const [held, setHeld] = useState(false);
  useEffect(() => {
    const press = (event: KeyboardEvent) => { if (event.key === 'Control') setHeld(true); };
    const release = (event: KeyboardEvent) => { if (event.key === 'Control') setHeld(false); };
    const leave = () => setHeld(false); // the release is not heard in another window
    addEventListener('keydown', press);
    addEventListener('keyup', release);
    addEventListener('blur', leave);
    return () => {
      removeEventListener('keydown', press);
      removeEventListener('keyup', release);
      removeEventListener('blur', leave);
    };
  }, []);
  return held;
}
