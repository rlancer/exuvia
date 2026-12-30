import { useEffect, useRef, useState, type ReactNode } from "react";
import { AgentAnswer, useAgent } from "exuvia";

const COLORS = ["#e58a5b", "#8fb8a0", "#e8c87a", "#c9a0b4"];

export function Clay() {
  const chat = useAgent();
  if (!chat.available) return <Closed request={chat.request} requested={chat.requested} />;
  return (
    <aside className="clay">
      <Log hello={!chat.messages.length} doing={chat.busy ? (chat.step ?? "thinking") : null}>
        {chat.messages.map((m) => (
          <div key={m.id} className={m.role}>
            <AgentAnswer message={m} colors={COLORS} />
          </div>
        ))}
      </Log>
      <Question onAsk={chat.ask} busy={chat.busy} />
    </aside>
  );
}

/** For someone the owner has not let chat yet: a button to ask for it. */
function Closed({ request, requested }: { request: (() => void) | null; requested: boolean }) {
  return (
    <aside className="clay closed">
      <Teapot />
      <h2>I'm Clay</h2>
      <p>I answer questions about the shop.</p>
      {request && <button className="go" onClick={request}>Ask to talk to Clay</button>}
      {requested && <p>You've asked. Come back once the owner has said yes.</p>}
    </aside>
  );
}

function Log({ hello, doing, children }: { hello: boolean; doing: string | null; children: ReactNode }) {
  const log = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (doing) log.current?.scrollTo(0, log.current.scrollHeight);
  });
  return (
    <div className="log" ref={log}>
      {hello && <p className="hello"><Teapot /> Hi, I'm Clay. What would you like to know?</p>}
      {children}
      {doing && <p className="quiet" role="status">Clay is {doing}…</p>}
    </div>
  );
}

function Question({ onAsk, busy }: { onAsk: (text: string) => unknown; busy: boolean }) {
  const [text, setText] = useState("");
  return (
    <form onSubmit={(e) => { e.preventDefault(); setText(""); void onAsk(text); }}>
      <input value={text} onChange={(e) => setText(e.target.value)} aria-label="Ask Clay" placeholder="Ask Clay" />
      <button className="go" disabled={busy || !text.trim()}>Ask</button>
    </form>
  );
}

const Teapot = () => (
  <svg viewBox="0 0 64 48" width="52" height="39" aria-hidden="true">
    <path d="M46 20c9-4 13 1 11 7s-8 8-12 7" fill="none" stroke="var(--accent)" strokeWidth="4" />
    <path d="M16 28C8 27 8 17 2 15" fill="none" stroke="var(--accent)" strokeWidth="5" strokeLinecap="round" />
    <path d="M13 24c0-10 8-15 18-15s18 5 18 15-7 20-18 20-18-10-18-20Z" fill="var(--accent)" />
    <circle cx="31" cy="6" r="3.5" fill="var(--accent)" />
    <circle cx="25" cy="25" r="2.4" fill="var(--bg)" />
    <circle cx="37" cy="25" r="2.4" fill="var(--bg)" />
    <path d="M27 32c2.5 2.5 5.5 2.5 8 0" fill="none" stroke="var(--bg)" strokeWidth="2" strokeLinecap="round" />
  </svg>
);
