"use client";

import { useCallback, useEffect, useState } from "react";
import { BACKEND_URL } from "@/lib/backend-url";
import ConversationThread from "@/components/ConversationThread";

type ConversationRow = {
  id: string; kind: "customer_merchant" | "support"; status: "open" | "closed";
  order_number: string | null; customer_name: string | null; merchant_name: string | null;
  last_message_at: string | null; flag_reason: string | null; unread: boolean;
};

type Filter = "all" | "customer_merchant" | "support" | "closed";

// Oversight only: admin can read every thread here (and reply inside a
// "support" one, since that's a team inbox), but can never post into a
// customer<->merchant thread -- ConversationThread enforces that itself from
// what the backend's can_reply says, not from anything decided in this file.
export default function AdminConversationsPage() {
  const [conversations, setConversations] = useState<ConversationRow[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [filter, setFilter] = useState<Filter>("all");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [actioning, setActioning] = useState(false);

  const load = useCallback(async () => {
    try {
      const token = localStorage.getItem("token");
      const response = await fetch(`${BACKEND_URL}/admin/conversations`, { headers: { Authorization: `Bearer ${token}` }, cache: "no-store" });
      if (!response.ok) throw new Error("Could not load conversations.");
      const rows: ConversationRow[] = await response.json();
      setConversations(rows);
      setError("");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not load conversations.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
    const timer = window.setInterval(() => { if (!document.hidden) void load(); }, 20000);
    return () => window.clearInterval(timer);
  }, [load]);

  const visible = conversations.filter((row) => {
    if (filter === "all") return true;
    if (filter === "closed") return row.status === "closed";
    return row.kind === filter;
  });

  const selected = conversations.find((row) => row.id === selectedId) || null;

  async function setStatus(status: "open" | "closed") {
    if (!selected) return;
    let reason: string | null = null;
    if (status === "closed") {
      reason = window.prompt("Reason for closing this conversation (shown to both sides):", "") || "";
      if (reason === null) return;
    }
    setActioning(true);
    setError("");
    try {
      const token = localStorage.getItem("token");
      const response = await fetch(`${BACKEND_URL}/admin/conversations/${selected.id}/status`, {
        method: "POST", headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
        body: JSON.stringify({ status, reason: reason || null }),
      });
      if (!response.ok) throw new Error("Could not update this conversation.");
      await load();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not update this conversation.");
    } finally {
      setActioning(false);
    }
  }

  return <main className="min-h-screen bg-gray-50 p-4 sm:p-8">
    <div className="mx-auto max-w-5xl space-y-4">
      <div>
        <p className="text-xs font-bold uppercase tracking-widest text-orange-600">Oversight</p>
        <h1 className="mt-1 text-xl font-bold text-gray-900">All conversations</h1>
        <p className="mt-1 text-sm text-gray-500">Every customer↔stall and support thread on the platform. You can close one being misused, but you never post into someone else's 1:1 -- only into a support thread.</p>
      </div>

      <div className="flex flex-wrap gap-2">
        {([
          ["all", "All"], ["customer_merchant", "Customer ↔ Stall"], ["support", "Support"], ["closed", "Closed"],
        ] as [Filter, string][]).map(([value, label]) => (
          <button key={value} type="button" onClick={() => setFilter(value)}
            className={`rounded-lg px-3 py-1.5 text-xs font-semibold ${filter === value ? "bg-orange-600 text-white" : "bg-orange-50 text-orange-800 hover:bg-orange-100"}`}>
            {label}
          </button>
        ))}
      </div>

      {error && <p role="alert" className="rounded-xl border border-red-200 bg-red-50 p-3 text-sm text-red-700">{error}</p>}
      {loading ? <p className="text-sm text-gray-500">Loading…</p> : (
        <div className="grid gap-4 sm:grid-cols-[16rem_minmax(0,1fr)]">
          <div className="max-h-[36rem] space-y-2 overflow-y-auto pr-1">
            {visible.length === 0 && <p className="rounded-xl border border-dashed border-gray-300 bg-white p-4 text-xs text-gray-500">No conversations match this filter.</p>}
            {visible.map((row) => (
              <button key={row.id} type="button" onClick={() => setSelectedId(row.id)}
                className={`block w-full rounded-xl border px-3 py-2.5 text-left text-xs transition ${selectedId === row.id ? "border-orange-400 bg-orange-50" : "border-gray-200 bg-white hover:bg-gray-50"}`}>
                <p className="flex items-center gap-1.5 font-bold text-gray-900">
                  {row.unread && <span className="h-2 w-2 shrink-0 rounded-full bg-orange-600" aria-label="Unread" />}
                  {row.kind === "support" ? (row.merchant_name ? `Support · ${row.merchant_name}` : `Support · ${row.customer_name || "Customer"}`) : `${row.customer_name || "Customer"} ↔ ${row.merchant_name || "Stall"}`}
                </p>
                <p className="text-gray-500">{row.order_number ? `Order ${row.order_number}` : row.kind === "support" ? "Support thread" : "Order conversation"}</p>
                {row.status === "closed" && <span className="mt-1 inline-block rounded-full bg-gray-200 px-1.5 py-0.5 text-[10px] font-bold text-gray-600">Closed{row.flag_reason ? `: ${row.flag_reason}` : ""}</span>}
              </button>
            ))}
          </div>
          <div className="space-y-2">
            {selected ? <>
              <div className="flex justify-end gap-2">
                {selected.status === "open" ? (
                  <button type="button" disabled={actioning} onClick={() => setStatus("closed")}
                    className="rounded-lg border border-red-200 bg-red-50 px-3 py-1.5 text-xs font-bold text-red-700 hover:bg-red-100 disabled:opacity-50">Close conversation</button>
                ) : (
                  <button type="button" disabled={actioning} onClick={() => setStatus("open")}
                    className="rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-1.5 text-xs font-bold text-emerald-700 hover:bg-emerald-100 disabled:opacity-50">Reopen</button>
                )}
              </div>
              <ConversationThread conversationId={selected.id} viewerRole="admin" />
            </> : (
              <p className="rounded-2xl border border-dashed border-gray-300 bg-white p-8 text-center text-sm text-gray-500">Select a conversation.</p>
            )}
          </div>
        </div>
      )}
    </div>
  </main>;
}
