"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { BACKEND_URL } from "@/lib/backend-url";

interface Summary {
  orders_today: number;
  live_orders: number;
  refunds_needing_action: number;
  active_vendors: number;
  customers: number;
}

export default function AdminHomePage() {
  const [data, setData] = useState<Summary | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    let stopped = false;
    async function load() {
      if (document.hidden) return;
      try {
        const token = localStorage.getItem("token");
        const res = await fetch(`${BACKEND_URL}/admin/summary`, {
          headers: { Authorization: `Bearer ${token}` },
          cache: "no-store",
        });
        if (!res.ok) throw new Error("Could not load the summary.");
        const json = await res.json();
        if (!stopped) { setData(json); setError(""); }
      } catch (e) {
        if (!stopped) setError(e instanceof Error ? e.message : "Could not load the summary.");
      }
    }
    void load();
    const timer = window.setInterval(load, 30000);
    return () => { stopped = true; window.clearInterval(timer); };
  }, []);

  const tiles = data
    ? [
        { label: "Orders today", value: data.orders_today, href: "/admin/transactions", tone: "" },
        { label: "Orders in progress", value: data.live_orders, href: "/admin/transactions", tone: "" },
        {
          label: "Refunds needing action",
          value: data.refunds_needing_action,
          href: "/admin/refunds",
          tone: data.refunds_needing_action > 0 ? "border-amber-300 bg-amber-50" : "",
        },
        { label: "Active vendors", value: data.active_vendors, href: "/admin/merchants", tone: "" },
        { label: "Customers", value: data.customers, href: "/admin/users", tone: "" },
      ]
    : [];

  return (
    <div className="max-w-5xl mx-auto px-6 py-8 space-y-6">
      <div>
        <h1 className="text-2xl font-bold text-gray-900">Overview</h1>
        <p className="text-sm text-gray-500">What needs attention on the platform right now.</p>
      </div>

      {error && <div className="rounded-xl border border-red-100 bg-red-50 p-4 text-sm text-red-600">{error}</div>}
      {!data && !error && <p className="text-sm text-gray-500">Loading…</p>}

      {data && (
        <div className="grid grid-cols-2 lg:grid-cols-3 gap-3">
          {tiles.map((t) => (
            <Link
              key={t.label}
              href={t.href}
              className={`rounded-2xl border border-gray-200 bg-white p-5 transition hover:shadow-sm ${t.tone}`}
            >
              <p className="text-xs font-semibold uppercase tracking-wide text-gray-500">{t.label}</p>
              <p className="mt-1 text-3xl font-black text-gray-900">{t.value.toLocaleString("en-MY")}</p>
            </Link>
          ))}
        </div>
      )}
    </div>
  );
}
