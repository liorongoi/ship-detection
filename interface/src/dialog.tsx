import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { t } from './language';
import type { Answer, Question } from './state';

export function Dialog({ close, look, children }: { close: () => void; look?: boolean; children: React.ReactNode }) {
  const box = useRef<HTMLDialogElement>(null);
  useLayoutEffect(() => {
    const dialog = box.current!;
    dialog.showModal();
    return () => dialog.close();
  }, []);
  return <dialog ref={box} className={look ? 'look' : undefined} onCancel={(e) => { e.preventDefault(); close(); }}>{children}</dialog>;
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
