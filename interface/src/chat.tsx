// The questions about the targets and images, under the insights. Only the NVIDIA version with its
// language model has it. The conversation scrolls, which nothing else does.
import { useLayoutEffect, useRef, useState, type FormEvent } from 'react';
import { ask, type ChatAnswer, type ChatStep, type ChatTable } from './api';
import { BASIS_OF_ANSWER, CHAT_IDEAS, CHAT_STEP, lookupWords } from './text';
import { t } from './language';

export interface Talk { question: string; answer?: ChatAnswer; problem?: string }

const KEPT = 4; // earlier questions that the assistant is told about

export interface Talking {
  talks: Talk[]; step: ChatStep['step'] | null; text: string;
  setText: (text: string) => void; send: (question: string) => Promise<void>; stop: () => void; clear: () => void;
  tables: ChatTable[] | null; lay: (tables: ChatTable[] | null) => void; // what lies over the map
}

/** Lives as long as the window, so that an answer goes on while another screen is open. */
export function useTalking(imageId: string | null): Talking {
  const [talks, setTalks] = useState<Talk[]>([]);
  const [text, setText] = useState('');
  const [step, setStep] = useState<ChatStep['step'] | null>(null);
  const [tables, lay] = useState<ChatTable[] | null>(null);
  const running = useRef<AbortController | null>(null);

  const send = async (question: string) => {
    if (!question.trim() || step) return;
    const asked = question.trim();
    const end = running.current = new AbortController();
    const before = talks.filter((t) => t.answer && t.answer.basis !== 'withheld').slice(-KEPT)
      .flatMap((t) => [{ by: 'operator' as const, text: t.question }, { by: 'assistant' as const, text: t.answer!.text }]);
    setText('');
    lay(null);
    setTalks([...talks, { question: asked }]);
    setStep('starting');
    try {
      const answer = await ask({ text: asked, before, image_id: imageId }, setStep, end.signal);
      setTalks([...talks, { question: asked, answer }]);
      if (answer.tables?.[0]?.chart.length) lay(answer.tables); // it compares something
    } catch (error) {
      if (end.signal.aborted) { setTalks(talks); setText(asked); } else setTalks([...talks, { question: asked, problem: (error as Error).message }]);
    }
    running.current = null;
    setStep(null);
  };
  return { talks, step, text, setText, send, stop: () => running.current?.abort(), clear: () => { setTalks([]); lay(null); }, tables, lay };
}

export type ShownTarget = ChatAnswer['targets'][number];

export function Chat({ talking, card, show }: { talking: Talking; card: boolean; show: (target: ShownTarget) => void }) {
  const { talks, step, text, setText } = talking;
  const field = useRef<HTMLTextAreaElement>(null);
  const send = async (question: string) => { await talking.send(question); field.current?.focus(); };
  return (
    <section className="chat" aria-label={t`Chat`} onKeyDown={(e) => e.stopPropagation()}>
      <div className="row">
        <h2>{t`Chat`}</h2><span className="push" />
        {card && <button disabled={!talks.length || !!step} onClick={talking.clear}>{t`New chat`}</button>}
      </div>
      {!card ? <p>{t`The assistant found no NVIDIA graphics card that it can use. The rest of the app works without it.`}</p>
        : talks.length ? <Conversation talks={talks} step={step} send={send} show={(target) => { talking.lay(null); show(target); }} lay={talking.lay} />
          : (
            <div className="talk" tabIndex={0}>
              <div className="ideas">{CHAT_IDEAS.map((idea) => <button key={idea} onClick={() => void send(idea)}>{idea}</button>)}</div>
              <p className="soft">{t`Answers come from the records on this computer. Nothing is sent anywhere.`}</p>
            </div>
          )}
      {card && (
        <form onSubmit={(e: FormEvent) => { e.preventDefault(); void send(text); }}>
          <textarea ref={field} dir="auto" rows={2} maxLength={2000} aria-label={t`Your question`} placeholder={t`Write a question about targets, images or the app`} value={text}
            onChange={(e) => setText(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); void send(text); } }} />
          {step ? <button key="stop" type="button" onClick={talking.stop}>{t`Stop`}</button> : <button key="send" className="main" disabled={!text.trim()}>{t`Send`}</button>}
        </form>
      )}
    </section>
  );
}

function Conversation({ talks, step, send, show, lay }: { lay: Talking['lay']; talks: Talk[]; step: ChatStep['step'] | null; send: (text: string) => void; show: (target: ShownTarget) => void }) {
  const host = useRef<HTMLDivElement>(null);
  const newest = useRef<HTMLDivElement>(null);
  // A new question or answer scrolls to where it begins, or to the end if all of it fits.
  useLayoutEffect(() => { host.current!.scrollTop = newest.current!.offsetTop - host.current!.offsetTop; }, [talks]);

  return (
    <div className="talk" ref={host} tabIndex={0} aria-label={t`Conversation`} aria-live="polite">
      {talks.map((talk, i) => (
        <div key={i} ref={i === talks.length - 1 ? newest : undefined}>
          <p className="asked" dir="auto">{talk.question}</p>
          {talk.answer && (
            <>
              {talk.answer.text.split('\n').filter(Boolean).map((line, n) => <p key={n} dir="auto" className={line.startsWith('- ') ? 'point' : undefined}>{line.replace(/^- /, '')}</p>)}
              {(talk.answer.targets.length > 0 || !!talk.answer.tables?.length) && (
                <div className="row wrap">{!!talk.answer.tables?.length && <button onClick={() => lay(talk.answer!.tables!)}>{talk.answer.tables[0]!.chart.length ? t`Show the chart` : t`Show the table`}</button>}{talk.answer.targets.map((target, n) => <button key={target.id} onClick={() => show(target)}>{talk.answer!.targets.length > 1 ? t`Target ${n + 1}` : t`Show the target`}</button>)}</div>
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
  );
}
