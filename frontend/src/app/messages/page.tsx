"use client";

import { useCallback, useEffect, useState } from "react";
import { BACKEND_URL } from "@/lib/backend-url";
import BackLink from "@/components/BackLink";
import ConversationThread from "@/components/ConversationThread";

type ConversationRow = {
  id: string; kind: "customer_merchant" | "support"; status: "open" | "closed";
  order_number: string | null; merchant_name: string | null; last_message_at: string | null; unread: boolean;
};

export default function CustomerMessagesPage() {
  const [conversations, setConversations] = useState<ConversationRow[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [openingSupport, setOpeningSupport] = useState(false);

  const load = useCallback(async () => {
    try {
      const token = localStorage.getItem("token");
      if (!token) { setError("Please sign in to view your messages."); setLoading(false); return; }
      const response = await fetch(`${BACKEND_URL}/conversations`, { headers: { Authorization: `Bearer ${token}` }, cache: "no-store" });
      if (!response.ok) throw new Error("Could not load your conversations.");
      const rows: ConversationRow[] = await response.json();
      setConversations(rows);
      setSelectedId((current) => current ?? rows[0]?.id ?? null);
      setError("");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not load your conversations.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
    const timer = window.setInterval(() => { if (!document.hidden) void load(); }, 20000);
    return () => window.clearInterval(timer);
  }, [load]);

  async function openSupport() {
    setOpeningSupport(true);
    setError("");
    try {
      const token = localStorage.getItem("token");
      const response = await fetch(`${BACKEND_URL}/conversations/support`, { method: "POST", headers: { Authorization: `Bearer ${token}` } });
      if (!response.ok) throw new Error("Could not open a support conversation.");
      const result = await response.json();
      setSelectedId(result.conversation.id);
      await load();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not open a support conversation.");
    } finally {
      setOpeningSupport(false);
    }
  }

  const hasSupportThread = conversations.some((row) => row.kind === "support");

  return <main className="min-h-screen bg-slate-50 p-4 sm:p-8">
    <div className="mx-auto max-w-4xl space-y-4">
      <BackLink href="/">Back to marketplace</BackLink>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-black text-slate-900">Messages</h1>
        <button type="button" onClick={openSupport} disabled={openingSupport}
          className="rounded-xl border border-sky-200 bg-sky-50 px-4 py-2 text-sm font-bold text-sky-800 hover:bg-sky-100 disabled:opacity-50">
          {openingSupport ? "Opening…" : hasSupportThread ? "Open support chat" : "Contact Payvolution support"}
        </button>
      </div>
      {error && <p role="alert" className="rounded-xl border border-red-200 bg-red-50 p-3 text-sm text-red-700">{error}</p>}
      {loading ? <p className="text-sm text-slate-500">Loading…</p> : (
        <div className="grid gap-4 sm:grid-cols-[14rem_minmax(0,1fr)]">
          <div className="space-y-2">
            {conversations.length === 0 && <p className="rounded-xl border border-dashed border-slate-300 bg-white p-4 text-xs text-slate-500">
              No conversations yet. Message a stall from one of your orders, or contact support above.
            </p>}
            {conversations.map((row) => (
              <button key={row.id} type="button" onClick={() => setSelectedId(row.id)}
                className={`block w-full rounded-xl border px-3 py-2.5 text-left text-xs transition ${selectedId === row.id ? "border-orange-400 bg-orange-50" : "border-slate-200 bg-white hover:bg-slate-50"}`}>
                <p className="flex items-center gap-1.5 font-bold text-slate-900">
                  {row.unread && <span className="h-2 w-2 shrink-0 rounded-full bg-orange-600" aria-label="Unread" />}
                  {row.kind === "support" ? "Payvolution support" : row.merchant_name || "Stall"}
                </p>
                <p className="text-slate-500">{row.order_number ? `Order ${row.order_number}` : "Support thread"}</p>
                {row.status === "closed" && <span className="mt-1 inline-block rounded-full bg-slate-200 px-1.5 py-0.5 text-[10px] font-bold text-slate-600">Closed</span>}
              </button>
            ))}
          </div>
          <div>
            {selectedId ? <ConversationThread conversationId={selectedId} viewerRole="customer" /> : (
              <p className="rounded-2xl border border-dashed border-slate-300 bg-white p-8 text-center text-sm text-slate-500">Select a conversation.</p>
            )}
          </div>
        </div>
      )}
    </div>
  </main>;
}
