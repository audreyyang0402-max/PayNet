"use client";

import { useEffect, useRef, useState } from "react";
import { useSignedIn } from "@/lib/use-signed-in";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useCart } from "@/context/CartContext";
import { BACKEND_URL } from "@/lib/backend-url";

type Action = { type: "link"; href: string; label: string } | null;
type Message = { from: "me" | "bot"; text: string; action?: Action; suggestions?: string[] };

const STARTERS = ["What's popular?", "What's cheap?", "Any deals right now?", "How does pickup work?"];

// Reset conversation state when signing in or out, but keep the launcher visible.
export default function AssistantWidget() {
  const signedIn = useSignedIn();
  return <AssistantPanel key={signedIn ? "member" : "guest"} signedIn={signedIn} />;
}

function AssistantPanel({ signedIn }: { signedIn: boolean }) {
  const [open, setOpen] = useState(false);
  const [messages, setMessages] = useState<Message[]>([]);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");
  const [signInRequired, setSignInRequired] = useState(false);
  const [searchContext, setSearchContext] = useState<string | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  function choosePhrase(phrase: string) { void send(phrase); }
  const [pendingSupport, setPendingSupport] = useState<string | null>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const pathname = usePathname();
  const { cart } = useCart();

  useEffect(() => {
    scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight, behavior: "smooth" });
  }, [messages, open, signInRequired]);

  async function send(text: string) {
    const trimmed = text.trim();
    if (!trimmed || sending) return;
    const token = localStorage.getItem("token");
    if (!signedIn || !token) {
      setSignInRequired(true);
      return;
    }
    if (pendingSupport && /^(no|no thanks|no thank you)[.!]?$/i.test(trimmed)) {
      setPendingSupport(null);
      setInput("");
      setMessages(current => [...current, { from: "me", text: trimmed }, { from: "bot", text: "Okay, I haven’t sent this to admin. You can continue asking me for help." }]);
      return;
    }
    const confirmed = Boolean(pendingSupport && /^(yes|yes please|yes send it)[.!]?$/i.test(trimmed));
    const question = confirmed ? pendingSupport! : trimmed;
    if (!confirmed) setPendingSupport(null);
    setMessages((current) => [...current, { from: "me", text: trimmed }]);
    setInput("");
    setSending(true);
    setError("");
    try {

      const response = await fetch(`${BACKEND_URL}/assistant/ask`, {
        method: "POST",
        headers: { "Content-Type": "application/json", ...(token ? { Authorization: `Bearer ${token}` } : {}) },
        body: JSON.stringify({ message: question, confirm_support: confirmed, search_context: searchContext, transcript: messages.map(m => `${m.from === "me" ? "User" : "Assistant"}: ${m.text}`).join("\n").slice(-16000) }),
      });
      if (response.status === 401 || response.status === 403) {
        setSignInRequired(true);
        return;
      }
      if (!response.ok) {
        const body = await response.json().catch(() => null);
        throw new Error(typeof body?.detail === "string" ? body.detail : "Could not reach the assistant.");
      }
      const result: { confirm_support_required?: boolean; reply: string; action: Action; suggestions?: string[]; search_context?: string } = await response.json();
      if (localStorage.getItem("token") !== token) return;
      setPendingSupport(result.confirm_support_required ? question : null);
      setSearchContext(result.search_context ?? null);
      setMessages((current) => [...current, { from: "bot", text: result.reply, action: result.action, suggestions: result.suggestions }]);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not reach the assistant.");
    } finally {
      setSending(false);
    }
  }

  // Mirrors CartSummary.tsx's own visibility rule exactly (empty cart, or on
  // "/checkout"/"/" where that bar never renders at all) rather than a blanket
  // offset -- so on every page where there's nothing to clear (home included,
  // which is where this was reported as "floating", since home has its own
  // header cart and CartSummary always hides there), the bubble sits at the
  // true bottom of the screen like a normal chat launcher.
  const cartBarVisible = cart.length > 0 && pathname !== "/checkout" && pathname !== "/";

  // flex-col + items-end: without this, the launcher button (56px wide) and
  // the open chat panel (20-22rem wide) are just stacked block children, so
  // whichever is narrower ends up flush with the CONTAINER's left edge
  // instead of staying pinned to the right -- which is why the button visibly
  // "jumped left" whenever the wider panel toggled open above it.
  return <div className={`fixed right-4 z-40 flex flex-col items-end sm:right-6 ${cartBarVisible ? "bottom-24" : "bottom-4 sm:bottom-6"}`}>
    {open && <div className="mb-3 flex h-[28rem] w-[20rem] flex-col overflow-hidden rounded-2xl border border-orange-200 bg-white shadow-2xl sm:w-[22rem]">
      <div className="flex items-center justify-between bg-gradient-to-r from-orange-600 to-amber-500 px-4 py-3 text-white">
        <div><p className="text-sm font-bold">Campus Express Lane Assistant</p><p className="text-[11px] text-orange-50">Menu search, pickup guidance and order help.</p></div>
        <button type="button" onClick={() => setOpen(false)} aria-label="Close assistant" className="rounded-full bg-white/20 px-2.5 py-1 text-sm font-bold">×</button>
      </div>
      <div ref={scrollRef} className="flex-1 space-y-3 overflow-y-auto p-3">
        {messages.length === 0 && <div className="space-y-2">
          <p className="text-xs text-slate-500">Hey there! Tap a phrase below to get started.</p>
          {STARTERS.map((starter) => <button key={starter} type="button" disabled={sending} onClick={() => choosePhrase(starter)}
            className="block w-full rounded-xl border border-orange-200 bg-orange-50 px-3 py-2 text-left text-xs font-semibold text-orange-800 hover:bg-orange-100">{starter}</button>)}
        </div>}
        {messages.map((message, index) => <div key={index}>
          <div className={`max-w-[85%] rounded-2xl px-3 py-2 text-sm ${message.from === "me" ? "ml-auto bg-orange-600 text-white" : "bg-slate-100 text-slate-800"}`}>
            <p className="whitespace-pre-wrap">{message.text}</p>
            {message.action?.type === "link" && <Link href={message.action.href} className="mt-2 inline-block rounded-lg bg-white px-3 py-1.5 text-xs font-bold text-orange-700 shadow-sm">{message.action.label} →</Link>}
          </div>
          {/* Only on the most recent bot message -- these are "what to ask
              next" shortcuts, not something worth repeating under every old
              greeting still sitting in the scrollback. */}
          {message.from === "bot" && message.suggestions && index === messages.length - 1 && (
            <div className="mt-2 flex flex-wrap gap-1.5">
              {message.suggestions.map((suggestion) => (
                <button key={suggestion} type="button" disabled={sending} onClick={() => choosePhrase(suggestion)}
                  className="rounded-full border border-orange-200 bg-orange-50 px-2.5 py-1 text-xs font-semibold text-orange-800 hover:bg-orange-100 disabled:opacity-50">
                  {suggestion}
                </button>
              ))}
            </div>
          )}
        </div>)}
        {signInRequired && <div role="status" className="rounded-2xl bg-orange-50 p-3 text-sm text-slate-800">
          <p>Please sign in or register an account to continue chatting.</p>
          <div className="mt-3 flex flex-wrap gap-2">
            <Link href="/login" className="rounded-lg bg-orange-600 px-3 py-2 font-semibold text-white">Sign in</Link>
            <Link href="/register" className="rounded-lg border border-orange-200 bg-white px-3 py-2 font-semibold text-orange-800">Register</Link>
          </div>
        </div>}
        {sending && <p className="text-xs text-slate-400">Thinking…</p>}
        {error && <p role="alert" className="text-xs text-red-600">{error}</p>}
      </div>
      <div className="flex flex-wrap items-center justify-between gap-2 px-3">
        {pendingSupport && <div className="flex gap-2" role="group" aria-label="Send conversation to admin?">
          <button type="button" disabled={sending} onClick={() => void send("Yes")} className="min-h-10 rounded-lg bg-orange-50 px-3 text-xs font-semibold text-orange-800 disabled:opacity-50">Yes, send to admin</button>
          <button type="button" disabled={sending} onClick={() => void send("No")} className="min-h-10 rounded-lg bg-slate-100 px-3 text-xs font-semibold disabled:opacity-50">No thanks</button>
        </div>}
        {messages.length > 0 && <button type="button" disabled={sending} onClick={() => { setMessages([]); setPendingSupport(null); setSearchContext(null); setError(""); setInput(""); }} className="min-h-10 text-xs text-slate-500 disabled:opacity-50">Start a new conversation</button>}
      </div>
      <form onSubmit={(e) => { e.preventDefault(); void send(input); }} className="flex items-center gap-2 border-t border-slate-100 p-2.5">
        <input ref={inputRef} value={input} onChange={(e) => setInput(e.target.value)} placeholder="Ask something…" maxLength={300}
          className="min-w-0 flex-1 rounded-xl border border-slate-200 px-3 py-2 text-sm outline-none focus:border-orange-500" />
        <button type="submit" disabled={sending || !input.trim()} className="shrink-0 rounded-xl bg-orange-600 px-3 py-2 text-sm font-bold text-white disabled:opacity-50">Send</button>
      </form>
    </div>}
    <button type="button" onClick={() => setOpen((value) => !value)} aria-expanded={open} aria-label="Open assistant"
      className="flex h-14 w-14 items-center justify-center rounded-full bg-gradient-to-br from-orange-500 to-amber-500 text-white shadow-xl ring-4 ring-white/40 transition hover:scale-105 hover:shadow-2xl">
      {open ? (
        <span className="text-2xl leading-none">×</span>
      ) : (
        // Chat bubble + spark, the common "AI assistant" mark -- not a flat
        // emoji and not a crop of the festival poster, but still reads as
        // "this app's assistant" rather than a generic messaging icon. Same
        // gradient as the panel header above, so opening it feels like one
        // continuous piece rather than two unrelated styles.
        <svg viewBox="0 0 24 24" fill="none" className="h-7 w-7" aria-hidden="true">
          <path d="M4 5.5A2.5 2.5 0 0 1 6.5 3h11A2.5 2.5 0 0 1 20 5.5v8A2.5 2.5 0 0 1 17.5 16H10l-4 3.5V16H6.5A2.5 2.5 0 0 1 4 13.5v-8Z"
            fill="white" fillOpacity="0.95" />
          <path d="M14.3 6.2c.6 1.7 1 2.1 2.7 2.7-1.7.6-2.1 1-2.7 2.7-.6-1.7-1-2.1-2.7-2.7 1.7-.6 2.1-1 2.7-2.7Z"
            fill="#F59E0B" />
        </svg>
      )}
    </button>
  </div>;
}
