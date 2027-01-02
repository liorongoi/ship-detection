import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { t } from './language';
import type { Answer, Question } from './state';

/** `look` makes it large. In the gallery its keys go on behind it, and with `look="alone"` they do not. */
export function Dialog({ close, look, children }: { close: () => void; look?: boolean | 'alone'; children: React.ReactNode }) {
  const box = useRef<HTMLDialogElement>(null);
  useLayoutEffect(() => {
    const dialog = box.current!;
    dialog.showModal();
    return () => dialog.close();
  }, []);
  return createPortal(<dialog ref={box} className={look ? `look${look === 'alone' ? ' alone' : ''}` : undefined} onCancel={(e) => { e.preventDefault(); close(); }}>{children}</dialog>, document.body);
}

/** A question before something is done. */
export function Ask({ question, yes, close }: { question: Question; yes: (answer: Answer) => void; close: () => void }) {
  const [name, setName] = useState(question.name ?? '');
  const [also, setAlso] = useState(false);
  const [choice, setChoice] = useState(0);
  const naming = question.name !== undefined;
  return (
    <form className="ask" onSubmit={(e) => { e.preventDefault(); yes({ name, also, choice }); }}>
      <h2>{question.title}</h2>
      <p>{question.about}</p>
      {naming && <input autoFocus aria-label={t`Name of the job`} maxLength={80} value={name} onChange={(e) => setName(e.target.value)} />}
      {question.choices?.map((text, i) => <label key={text}><input type="radio" name="choice" checked={choice === i} onChange={() => setChoice(i)} />{text}</label>)}
      {question.also && <label><input type="checkbox" checked={also} onChange={(e) => setAlso(e.target.checked)} />{question.also}</label>}
      <div className="row"><span className="push" />
        <button type="button" autoFocus={!naming} onClick={close}>{t`Cancel`}</button>
        <button className={naming ? 'main' : 'bad'} disabled={naming && !name.trim()}>{question.yes}</button></div>
    </form>
  );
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
