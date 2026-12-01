"use client";

import { useCallback, useEffect, useState } from "react";
import { BACKEND_URL } from "@/lib/backend-url";

type Segment = { label: string; customer_count: number; avg_recency_days: number; avg_orders: number; avg_spent: number; story: string };
type Customer = { customer_id: string; name: string; email: string; segment: string; recency_days: number; orders: number; spent: number };
type Result = {
  segmented: boolean; reason?: string; method: string | null; customers_considered: number;
  segments: Segment[]; customers: Customer[];
};

const SEGMENT_STYLE: Record<string, string> = {
  "VIP": "border-amber-200 bg-amber-50/60",
  "Regular": "border-emerald-200 bg-emerald-50/60",
  "Occasional": "border-sky-200 bg-sky-50/60",
  "At Risk": "border-red-200 bg-red-50/60",
};

// Unsupervised ML (k-means over recency/frequency/spend -- see
// customer_segmentation.py) grouping customers by behaviour, a different
// paradigm from the regression used for food-demand forecasting or the plain
// counts behind recommendations elsewhere on this platform.
export default function CustomerSegments() {
  const [data, setData] = useState<Result | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [expanded, setExpanded] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const token = localStorage.getItem("token");
      if (!token) { setError("Please sign in again."); setLoading(false); return; }
      const response = await fetch(`${BACKEND_URL}/admin/customers/segments`, {
        headers: { Authorization: `Bearer ${token}` }, cache: "no-store",
      });
      if (!response.ok) throw new Error(`Could not load customer segments (${response.status}).`);
      setData(await response.json());
      setError("");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not load customer segments.");
    } finally { setLoading(false); }
  }, []);

  useEffect(() => { void load(); }, [load]);

  return <section className="rounded-2xl border border-violet-200 bg-white p-5 shadow-sm sm:p-6" aria-label="Customer segments">
    <div className="flex flex-wrap items-start justify-between gap-3">
      <div>
        <p className="text-xs font-bold uppercase tracking-widest text-violet-700">Customer segments</p>
        <h2 className="mt-1 text-xl font-bold text-slate-900">Who's ordering, grouped by behaviour</h2>
        <p className="mt-1 text-xs text-slate-500">{data?.method || "Loading…"}</p>
      </div>
      <button type="button" onClick={() => { setLoading(true); void load(); }} className="rounded-xl border px-4 py-2 text-sm font-semibold text-violet-700">Refresh</button>
    </div>
    {error && <p role="alert" className="mt-3 rounded-xl border border-red-200 bg-red-50 p-3 text-sm text-red-700">{error}</p>}
    {loading && <p className="mt-3 text-sm text-slate-500">Loading customer segments…</p>}
    {data && !data.segmented && <p className="mt-4 text-sm text-slate-500">Not enough paying customers yet ({data.customers_considered} so far) for a reliable segmentation.</p>}
    {data && data.segmented && <>
      <div className="mt-5 grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        {data.segments.map((segment) => <article key={segment.label} className={`rounded-2xl border p-4 ${SEGMENT_STYLE[segment.label] || "border-slate-200 bg-slate-50"}`}>
          <div className="flex items-center justify-between"><h3 className="font-bold text-slate-900">{segment.label}</h3><span className="rounded-full bg-white px-2.5 py-1 text-xs font-bold text-slate-700 shadow-sm">{segment.customer_count}</span></div>
          <dl className="mt-3 grid grid-cols-3 gap-2 text-center text-xs">
            <div><dt className="text-slate-500">Orders</dt><dd className="font-bold text-slate-900">{segment.avg_orders}</dd></div>
            <div><dt className="text-slate-500">Spend</dt><dd className="font-bold text-slate-900">RM{segment.avg_spent.toFixed(0)}</dd></div>
            <div><dt className="text-slate-500">Last seen</dt><dd className="font-bold text-slate-900">{segment.avg_recency_days}d</dd></div>
          </dl>
          <p className="mt-3 text-xs leading-relaxed text-slate-600">{segment.story}</p>
          <button type="button" onClick={() => setExpanded(expanded === segment.label ? null : segment.label)} className="mt-3 text-xs font-bold text-violet-700 underline">
            {expanded === segment.label ? "Hide" : "View"} customers →
          </button>
          {expanded === segment.label && <ul className="mt-3 max-h-48 space-y-1.5 overflow-y-auto border-t pt-2 text-xs">
            {data.customers.filter((c) => c.segment === segment.label)
              .sort((a, b) => b.spent - a.spent)
              .map((c) => <li key={c.customer_id} className="flex items-center justify-between gap-2 rounded-lg bg-white/70 px-2 py-1.5">
                <span className="min-w-0 truncate font-semibold text-slate-800">{c.name}</span>
                <span className="shrink-0 text-slate-500">{c.orders} orders · RM{c.spent.toFixed(0)}</span>
              </li>)}
          </ul>}
        </article>)}
      </div>
      <p className="mt-4 text-xs text-slate-500">Based on {data.customers_considered} customer(s) with at least one paid order. A planning aid for loyalty and win-back campaigns, not a judgement of any individual customer.</p>
    </>}
  </section>;
}
