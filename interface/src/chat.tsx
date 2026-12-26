// The box for questions about the ships and images. Only the NVIDIA version with its language
// model has it. Nothing scrolls, so the conversation is laid out in columns and turns pages.
import { useEffect, useLayoutEffect, useRef, useState, type FormEvent } from 'react';
import { ask, type ChatAnswer, type ChatStep } from './api';
import { useApp } from './state';
import { BASIS_OF_ANSWER, CHAT_IDEAS, CHAT_STEP, lookupWords } from './text';

export interface Talk { question: string; answer?: ChatAnswer; problem?: string }

const KEPT = 4; // earlier questions that the assistant is told about

export function Chat({ talks, setTalks, close }: { talks: Talk[]; setTalks: (talks: Talk[]) => void; close: () => void }) {
  const app = useApp();
  const [text, setText] = useState('');
  const [step, setStep] = useState<ChatStep['step'] | null>(null);
  const running = useRef<AbortController | null>(null);
  const field = useRef<HTMLTextAreaElement>(null);
  useEffect(() => { field.current?.focus(); return () => running.current?.abort(); }, []);

  const send = async (question: string) => {
    if (!question.trim() || step) return;
    const asked = question.trim();
    const end = running.current = new AbortController();
    const before = talks.filter((t) => t.answer && t.answer.basis !== 'withheld').slice(-KEPT)
      .flatMap((t) => [{ by: 'operator' as const, text: t.question }, { by: 'assistant' as const, text: t.answer!.text }]);
    setText('');
    setTalks([...talks, { question: asked }]);
    setStep('starting');
    try {
      const answer = await ask({ text: asked, before, image_id: app.imageId }, setStep, end.signal);
      setTalks([...talks, { question: asked, answer }]);
    } catch (error) {
      if (end.signal.aborted) { setTalks(talks); setText(asked); } else setTalks([...talks, { question: asked, problem: (error as Error).message }]);
    }
    running.current = null;
    setStep(null);
    field.current?.focus();
  };

  const card = app.status?.chat !== 'no_card';
  return (
    <aside className="chat" aria-label="Ask" onKeyDown={(e) => { e.stopPropagation(); if (e.key === 'Escape') close(); }}>
      <div className="row">
        <h2>Ask about your data</h2><span className="push" />
        <button disabled={!talks.length || !!step} onClick={() => setTalks([])}>New chat</button>
        <button aria-label="Close the chat" onClick={close}>✕</button>
      </div>
      {!card ? <p>The assistant found no NVIDIA graphics card that it can use. The rest of the app works without it.</p>
        : talks.length ? <Conversation talks={talks} step={step} send={send} />
          : (
            <div className="ideas">
              <p className="soft">Answers come from the records on this computer. Nothing is sent anywhere.</p>
              {CHAT_IDEAS.map((idea) => <button key={idea} onClick={() => void send(idea)}>{idea}</button>)}
            </div>
          )}
      {card && (
        <form onSubmit={(e: FormEvent) => { e.preventDefault(); void send(text); }}>
          <textarea ref={field} dir="auto" rows={2} maxLength={2000} aria-label="Your question" placeholder="Ask about ships, images or the app" value={text}
            onChange={(e) => setText(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); void send(text); } }} />
          {step ? <button key="stop" type="button" onClick={() => running.current?.abort()}>Stop</button> : <button key="ask" className="main" disabled={!text.trim()}>Ask</button>}
        </form>
      )}
    </aside>
  );
}

function Conversation({ talks, step, send }: { talks: Talk[]; step: ChatStep['step'] | null; send: (text: string) => void }) {
  const app = useApp();
  const host = useRef<HTMLDivElement>(null);
  const [page, setPage] = useState(0);
  const [pages, setPages] = useState(1);
  const newest = useRef<HTMLDivElement>(null);
  const width = () => host.current!.clientWidth + parseFloat(getComputedStyle(host.current!).columnGap);

  useLayoutEffect(() => {
    const box = host.current!;
    const measure = () => setPages(Math.max(1, Math.round((box.scrollWidth + parseFloat(getComputedStyle(box).columnGap)) / width())));
    measure();
    const watcher = new ResizeObserver(measure);
    watcher.observe(box);
    return () => watcher.disconnect();
  }, [talks, step]);
  // A new question or answer turns to the page where it begins.
  useLayoutEffect(() => { setPage(Math.round(newest.current!.offsetLeft / width())); }, [talks]);
  const shown = Math.min(page, pages - 1);
  useLayoutEffect(() => { host.current!.scrollLeft = shown * width(); });

  return (
    <>
      <div className="talk" ref={host} aria-live="polite">
        {talks.map((talk, i) => (
          <div key={i} ref={i === talks.length - 1 ? newest : undefined}>
            <p className="asked" dir="auto">{talk.question}</p>
            {talk.answer && (
              <>
                {talk.answer.text.split('\n').filter(Boolean).map((line, n) => <p key={n} dir="auto" className={line.startsWith('- ') ? 'point' : undefined}>{line.replace(/^- /, '')}</p>)}
                {talk.answer.ships.length > 0 && (
                  <div className="row wrap">{talk.answer.ships.map((ship, n) => <button key={ship.id} onClick={() => app.show(ship.image_id, ship.id)}>{talk.answer!.ships.length > 1 ? `Ship ${n + 1}` : 'Show the ship'}</button>)}</div>
                )}
                {i === talks.length - 1 && !!talk.answer.options?.length && (
                  <div className="row wrap">{talk.answer.options.map((option) => <button key={option} dir="auto" onClick={() => send(option)}>{option}</button>)}</div>
                )}
                <p className="soft">{BASIS_OF_ANSWER[talk.answer.basis]}{lookupWords(talk.answer.lookups)}</p>
              </>
            )}
            {talk.problem && <p className="bad">{talk.problem}</p>}
            {!talk.answer && !talk.problem && step && <p className="soft">{CHAT_STEP[step]}</p>}
          </div>
        ))}
      </div>
      <div className="pages" style={{ visibility: pages > 1 ? 'visible' : 'hidden' }}>
        <button disabled={shown === 0} onClick={() => setPage(shown - 1)}>‹ Back</button>
        <span>Page {shown + 1} of {pages}</span>
        <button disabled={shown === pages - 1} onClick={() => setPage(shown + 1)}>Next ›</button>
      </div>
    </>
  );
}
