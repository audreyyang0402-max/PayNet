"use client";

import { useEffect, useState } from "react";
import { BACKEND_URL } from "@/lib/backend-url";

interface SdgDay {
  date: string;
  portions_sold: number;
  order_value: number;
  surplus_uptake: number;
}

interface SdgSummary {
  days: number;
  completed_orders: number;
  portions_sold: number;
  order_value: number;
  surplus_orders: number;
  surplus_share_pct: number;
  daily: SdgDay[];
}

const RANGES = [7, 30, 90, 365];

export default function AdminSdgPage() {
  const [days, setDays] = useState(30);
  const [data, setData] = useState<SdgSummary | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    (async () => {
      try {
        const token = localStorage.getItem("token");
        const res = await fetch(`${BACKEND_URL}/admin/sdg?days=${days}`, {
          headers: { Authorization: `Bearer ${token}` },
          signal: controller.signal,
          cache: "no-store",
        });
        if (!res.ok) throw new Error("Could not load impact data.");
        setData(await res.json());
        setError("");
      } catch (e) {
        if (!controller.signal.aborted) setError(e instanceof Error ? e.message : "Could not load impact data.");
      } finally {
        if (!controller.signal.aborted) setLoading(false);
      }
    })();
    return () => controller.abort();
  }, [days]);

  const maxPortions = data ? Math.max(1, ...data.daily.map((d) => d.portions_sold)) : 1;

  const cards = data
    ? [
        { label: "Orders collected", value: data.completed_orders.toLocaleString("en-MY"), note: "Completed orders" },
        { label: "Portions served", value: data.portions_sold.toLocaleString("en-MY"), note: "Meals handed over" },
        { label: "Local spend", value: `RM ${data.order_value.toLocaleString("en-MY", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`, note: "Paid to campus stalls" },
        { label: "Surplus-food orders", value: `${data.surplus_orders.toLocaleString("en-MY")} (${data.surplus_share_pct}%)`, note: "Orders with rescued surplus" },
      ]
    : [];

  return (
    <div className="max-w-5xl mx-auto px-6 py-8 space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-gray-900">Impact (SDG 11)</h1>
          <p className="text-sm text-gray-500">Sustainable cities and communities: food access, local economy and surplus-food use, from completed orders.</p>
        </div>
        <div className="flex bg-gray-100 p-1 rounded-xl text-xs font-semibold">
          {RANGES.map((r) => (
            <button
              key={r}
              onClick={() => setDays(r)}
              className={`px-3 py-1.5 rounded-lg transition-all ${days === r ? "bg-white text-gray-900 shadow-sm" : "text-gray-500 hover:text-gray-900"}`}
            >
              {r === 365 ? "1 year" : `${r} days`}
            </button>
          ))}
        </div>
      </div>

      {error && <div className="rounded-xl border border-red-100 bg-red-50 p-4 text-sm text-red-600">{error}</div>}
      {loading && !data && <p className="text-gray-500 text-sm">Loading…</p>}

      {data && (
        <>
          <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
            {cards.map((c) => (
              <div key={c.label} className="rounded-2xl border border-gray-200 bg-white p-4">
                <p className="text-xs font-semibold uppercase tracking-wide text-gray-500">{c.label}</p>
                <p className="mt-1 text-xl font-black text-gray-900">{c.value}</p>
                <p className="mt-0.5 text-xs text-gray-400">{c.note}</p>
              </div>
            ))}
          </div>

          <section className="rounded-2xl border border-gray-200 bg-white p-5">
            <h2 className="text-sm font-bold text-gray-900">Portions served per day</h2>
            {data.daily.length === 0 ? (
              <p className="mt-4 text-sm text-gray-400">No completed orders in this period yet. Metrics are recorded when a stall marks an order completed.</p>
            ) : (
              <div className="mt-4 space-y-1.5">
                {data.daily.map((d) => (
                  <div key={d.date} className="flex items-center gap-3 text-xs">
                    <span className="w-20 shrink-0 text-gray-500">{d.date}</span>
                    <div className="h-4 flex-1 rounded bg-gray-100">
                      <div className="h-4 rounded bg-orange-500" style={{ width: `${(d.portions_sold / maxPortions) * 100}%` }} />
                    </div>
                    <span className="w-24 shrink-0 text-right font-semibold text-gray-700">
                      {d.portions_sold} <span className="font-normal text-gray-400">portions</span>
                    </span>
                  </div>
                ))}
              </div>
            )}
          </section>

          <p className="text-xs text-gray-400">
            Only orders completed after this feature went live are counted. Earlier orders have no impact record.
          </p>
        </>
      )}
    </div>
  );
}
