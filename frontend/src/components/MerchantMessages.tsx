"use client";

import { useCallback, useEffect, useState } from "react";
import { BACKEND_URL } from "@/lib/backend-url";
import ConversationThread from "@/components/ConversationThread";
import type { Order } from "@/lib/merchant-dashboard-types";

type ConversationRow = {
  id: string; kind: "customer_merchant" | "support"; status: "open" | "closed";
  order_id: string | null; order_number: string | null; customer_name: string | null; last_message_at: string | null;
  unread: boolean;
};

// Merchants never get an open "pick any customer" tool here -- starting a
// new thread always goes through one of their own orders (order_id), same
// anchor the customer side uses, so there's always a real reason for the
// message. A merchant replying in an existing thread doesn't need this at
// all; this is only for the merchant-initiated case.
export default function MerchantMessages({ orders, onMessagesRead }: { orders: Order[]; onMessagesRead?: () => void }) {
  const [conversations, setConversations] = useState<ConversationRow[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [pickedOrderId, setPickedOrderId] = useState("");
  const [starting, setStarting] = useState(false);
  const [openingSupport, setOpeningSupport] = useState(false);

  const load = useCallback(async () => {
    try {
      const token = localStorage.getItem("token");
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

  const ordersWithoutThread = orders.filter((order) => !conversations.some((row) => row.order_id === order.id));

  async function startOrderConversation() {
    if (!pickedOrderId) return;
    setStarting(true);
    setError("");
    try {
      const token = localStorage.getItem("token");
      const response = await fetch(`${BACKEND_URL}/conversations/order/${pickedOrderId}`, { method: "POST", headers: { Authorization: `Bearer ${token}` } });
      if (!response.ok) throw new Error("Could not start that conversation.");
      const result = await response.json();
      setPickedOrderId("");
      setSelectedId(result.conversation.id);
      await load();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not start that conversation.");
    } finally {
      setStarting(false);
    }
  }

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

  // Opening a thread marks it read on the backend -- mirror that here so the
  // dashboard's tab badge doesn't sit stale until the next 20s poll.
  function selectConversation(id: string) {
    setSelectedId(id);
    if (conversations.find((row) => row.id === id)?.unread) onMessagesRead?.();
  }

  return <div className="space-y-4">
    <div className="rounded-2xl border border-stone-200 bg-white p-4 shadow-sm sm:p-5">
      <h2 className="text-lg font-bold text-stone-900">Messages</h2>
      <p className="mt-1 text-xs text-stone-500">Reply to customers who've messaged you about an order, start a conversation about one of your own orders, or contact Payvolution support.</p>
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <select value={pickedOrderId} onChange={(event) => setPickedOrderId(event.target.value)} className="min-w-[12rem] flex-1 rounded-xl border border-stone-200 p-2 text-xs">
          <option value="">Choose one of your orders…</option>
          {ordersWithoutThread.map((order) => (
            <option key={order.id} value={order.id}>{order.order_number || order.id.slice(0, 8)} · {order.customer_name || "Customer"}</option>
          ))}
        </select>
        <button type="button" onClick={startOrderConversation} disabled={!pickedOrderId || starting}
          className="rounded-xl bg-orange-700 px-3 py-2 text-xs font-bold text-white disabled:opacity-50">
          {starting ? "Opening…" : "Message about this order"}
        </button>
        <button type="button" onClick={openSupport} disabled={openingSupport}
          className="rounded-xl border border-sky-200 bg-sky-50 px-3 py-2 text-xs font-bold text-sky-800 hover:bg-sky-100 disabled:opacity-50">
          {openingSupport ? "Opening…" : hasSupportThread ? "Open support chat" : "Contact Payvolution support"}
        </button>
      </div>
      {error && <p role="alert" className="mt-2 text-xs text-red-600">{error}</p>}
    </div>
    {loading ? <p className="text-sm text-slate-500">Loading…</p> : (
      <div className="grid gap-4 sm:grid-cols-[14rem_minmax(0,1fr)]">
        <div className="space-y-2">
          {conversations.length === 0 && <p className="rounded-xl border border-dashed border-stone-300 bg-white p-4 text-xs text-stone-500">No conversations yet.</p>}
          {conversations.map((row) => (
            <button key={row.id} type="button" onClick={() => selectConversation(row.id)}
              className={`block w-full rounded-xl border px-3 py-2.5 text-left text-xs transition ${selectedId === row.id ? "border-orange-400 bg-orange-50" : "border-stone-200 bg-white hover:bg-stone-50"}`}>
              <p className="flex items-center gap-1.5 font-bold text-stone-900">
                {row.unread && <span className="h-2 w-2 shrink-0 rounded-full bg-orange-600" aria-label="Unread" />}
                {row.kind === "support" ? "Payvolution support" : row.customer_name || "Customer"}
              </p>
              <p className="text-stone-500">{row.order_number ? `Order ${row.order_number}` : "Support thread"}</p>
              {row.status === "closed" && <span className="mt-1 inline-block rounded-full bg-stone-200 px-1.5 py-0.5 text-[10px] font-bold text-stone-600">Closed</span>}
            </button>
          ))}
        </div>
        <div>
          {selectedId ? <ConversationThread conversationId={selectedId} viewerRole="merchant" /> : (
            <p className="rounded-2xl border border-dashed border-stone-300 bg-white p-8 text-center text-sm text-stone-500">Select a conversation.</p>
          )}
        </div>
      </div>
    )}
  </div>;
}
