"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { BACKEND_URL } from "@/lib/backend-url";

type Message = { id: string; sender_id: string; sender_role: "customer" | "merchant" | "admin"; body: string; created_at: string };
type ConversationSummary = {
  id: string; kind: "customer_merchant" | "support"; status: "open" | "closed";
  order_id: string | null; order_number: string | null;
  customer_name: string | null; merchant_name: string | null; flag_reason: string | null;
};

// Shared message view + composer used by the customer, merchant and admin
// messages pages alike -- the backend (not this component) decides who can
// read or post into a given thread, so this just reflects can_reply/
// viewer_role back from GET /conversations/{id}/messages rather than
// guessing locally.
export default function ConversationThread({ conversationId, viewerRole }: { conversationId: string; viewerRole: "customer" | "merchant" | "admin" }) {
  const [conversation, setConversation] = useState<ConversationSummary | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [canReply, setCanReply] = useState(false);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const scrollRef = useRef<HTMLDivElement>(null);

  const load = useCallback(async () => {
    try {
      const token = localStorage.getItem("token");
      const response = await fetch(`${BACKEND_URL}/conversations/${conversationId}/messages`, {
        headers: { Authorization: `Bearer ${token}` }, cache: "no-store",
      });
      if (!response.ok) throw new Error("Could not load this conversation.");
      const result = await response.json();
      setConversation(result.conversation);
      setMessages(result.messages);
      setCanReply(Boolean(result.can_reply));
      setError("");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not load this conversation.");
    } finally {
      setLoading(false);
    }
  }, [conversationId]);

  useEffect(() => {
    setLoading(true);
    void load();
    const timer = window.setInterval(() => { if (!document.hidden) void load(); }, 10000);
    return () => window.clearInterval(timer);
  }, [load]);

  useEffect(() => {
    scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight, behavior: "smooth" });
  }, [messages.length]);

  async function send() {
    const trimmed = input.trim();
    if (!trimmed || sending) return;
    setSending(true);
    setError("");
    try {
      const token = localStorage.getItem("token");
      const response = await fetch(`${BACKEND_URL}/conversations/${conversationId}/messages`, {
        method: "POST",
        headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
        body: JSON.stringify({ message: trimmed }),
      });
      const result = await response.json().catch(() => null);
      if (!response.ok) throw new Error(typeof result?.detail === "string" ? result.detail : "Could not send that message.");
      setMessages((current) => [...current, result]);
      setInput("");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not send that message.");
    } finally {
      setSending(false);
    }
  }

  if (loading) return <p className="p-4 text-sm text-slate-500">Loading conversation…</p>;
  if (!conversation) return <p className="p-4 text-sm text-red-600">{error || "Conversation not found."}</p>;

  const otherPartyLabel = conversation.kind === "support"
    ? "Payvolution support"
    : viewerRole === "merchant" ? (conversation.customer_name || "Customer") : (conversation.merchant_name || "Stall");

  return <div className="flex h-[28rem] flex-col rounded-2xl border border-slate-200 bg-white shadow-sm">
    <div className="flex items-center justify-between gap-2 border-b border-slate-100 px-4 py-3">
      <div className="min-w-0">
        <p className="truncate text-sm font-bold text-slate-900">{otherPartyLabel}</p>
        <p className="text-[11px] text-slate-500">
          {conversation.order_number ? `About order ${conversation.order_number}` : conversation.kind === "support" ? "Support thread" : "Order conversation"}
        </p>
      </div>
      <span className={`shrink-0 rounded-full px-2 py-0.5 text-[10px] font-bold uppercase ${conversation.status === "open" ? "bg-emerald-50 text-emerald-700" : "bg-slate-200 text-slate-600"}`}>
        {conversation.status}
      </span>
    </div>
    <div ref={scrollRef} className="flex-1 space-y-2 overflow-y-auto p-3">
      {messages.length === 0 && <p className="py-6 text-center text-xs text-slate-400">No messages yet. Say hello below.</p>}
      {messages.map((message) => {
        const mine = message.sender_role === viewerRole;
        return <div key={message.id} className={`max-w-[80%] rounded-2xl px-3 py-2 text-sm ${mine ? "ml-auto bg-orange-600 text-white" : "bg-slate-100 text-slate-800"}`}>
          {!mine && <p className="text-[10px] font-bold uppercase opacity-60">{message.sender_role}</p>}
          <p className="whitespace-pre-wrap">{message.body}</p>
          <p className={`mt-1 text-[10px] ${mine ? "text-orange-100" : "text-slate-400"}`}>
            {new Date(message.created_at).toLocaleString("en-MY", { timeZone: "Asia/Kuala_Lumpur", dateStyle: "short", timeStyle: "short" })}
          </p>
        </div>;
      })}
    </div>
    {error && <p role="alert" className="px-3 pb-1 text-xs text-red-600">{error}</p>}
    {conversation.flag_reason && <p className="px-3 pb-1 text-xs text-amber-700">Closed by admin: {conversation.flag_reason}</p>}
    {canReply ? (
      <form onSubmit={(event) => { event.preventDefault(); void send(); }} className="flex items-center gap-2 border-t border-slate-100 p-2.5">
        <input value={input} onChange={(event) => setInput(event.target.value)} placeholder="Type a message…" maxLength={1000}
          className="min-w-0 flex-1 rounded-xl border border-slate-200 px-3 py-2 text-sm outline-none focus:border-orange-500" />
        <button type="submit" disabled={sending || !input.trim()} className="shrink-0 rounded-xl bg-orange-600 px-3 py-2 text-sm font-bold text-white disabled:opacity-50">Send</button>
      </form>
    ) : (
      <p className="border-t border-slate-100 p-3 text-center text-xs text-slate-500">
        {conversation.status === "closed" ? "This conversation is closed." : "You can view this conversation but not reply."}
      </p>
    )}
  </div>;
}
