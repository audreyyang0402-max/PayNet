// src/app/orders/[id]/page.tsx
"use client";

import { BACKEND_URL } from "@/lib/backend-url";
import { useEffect, useState, useRef } from "react";
import { useParams } from "next/navigation";
import Link from "next/link";
import BackLink from "@/components/BackLink";
import CustomerRefundPanel, { RefundCase } from "@/components/CustomerRefundPanel";
import ConversationThread from "@/components/ConversationThread";

interface OrderDetail {
  id: string;
  merchant_id: string;
  merchant_name?: string | null;
  merchant_location?: string | null;
  status: string;
  total_price: number;
  created_at: string;
  order_number?: string | null;
  pickup_time?: string | null;
  transaction_ref?: string | null;
  rejection_reason?: string | null;
  rejection_note?: string | null;
  refund?: RefundCase | null;
  payment_reference?: string | null;
  pickup_estimate?: {
    expected_ready_at: string;
    minutes_after_slot: number;
    verdict: "on_track" | "slightly_late" | "late";
    method: "trained" | "stall_median" | "rule_of_thumb";
    typical_error_min?: number | null;
  } | null;
  items: Array<{
    id: string;
    menu_item_id?: string | null;
    name: string;
    quantity: number;
    price_at_order: number;
    special_instructions?: string | null;
  }>;
}

const STATUS_LABELS: Record<string, string> = {
  draft: "Awaiting Payment",
  pending_verification: "Verifying Payment",
  pending: "Verifying Payment",
  preparing: "Preparing",
  ready: "Ready For Pickup",
  completed: "Completed",
  rejected: "Rejected",
  cancelled: "Cancelled",
};

const STATUS_STYLES: Record<string, string> = {
  completed: "bg-green-100 text-green-700",
  ready: "bg-emerald-100 text-emerald-700",
  preparing: "bg-blue-100 text-blue-700",
  pending_verification: "bg-yellow-100 text-yellow-700",
  pending: "bg-yellow-100 text-yellow-700",
  draft: "bg-amber-100 text-amber-800",
  rejected: "bg-red-100 text-red-700",
  cancelled: "bg-red-100 text-red-700",
};

// Never show a pickup slot's time without its date -- a slot picked days out
// must never read like it's for today. "Today"/"Tomorrow" keep the common
// case easy to scan; anything further out always spells out the date.
function formatPickupLabel(isoString: string): { label: string; isToday: boolean } {
  const pickup = new Date(isoString);
  const tz = "Asia/Kuala_Lumpur";
  const dayKey = (d: Date) => d.toLocaleDateString("en-CA", { timeZone: tz }); // YYYY-MM-DD, stable for comparison

  const now = new Date();
  const tomorrow = new Date(now.getTime() + 24 * 60 * 60 * 1000);

  const pickupDay = dayKey(pickup);
  const todayDay = dayKey(now);
  const tomorrowDay = dayKey(tomorrow);

  const time = pickup.toLocaleString("en-MY", { timeZone: tz, hour: "2-digit", minute: "2-digit" });

  if (pickupDay === todayDay) {
    return { label: `Today, ${time}`, isToday: true };
  }
  if (pickupDay === tomorrowDay) {
    return { label: `Tomorrow, ${time}`, isToday: false };
  }
  const dateStr = pickup.toLocaleDateString("en-MY", { timeZone: tz, weekday: "short", day: "numeric", month: "short" });
  return { label: `${dateStr} · ${time}`, isToday: false };
}

export default function OrderReceiptPage() {
  const params = useParams();
  const orderId = params.id;

  const [data, setData] = useState<OrderDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [justBecameReady, setJustBecameReady] = useState(false);
  const prevStatus = useRef<string | null>(null);
  const receiptRef = useRef<HTMLDivElement>(null);
  const [exporting, setExporting] = useState<"image" | "pdf" | null>(null);
  const [exportError, setExportError] = useState("");
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [showMessages, setShowMessages] = useState(false);
  const [openingChat, setOpeningChat] = useState(false);
  const [chatError, setChatError] = useState("");

  // Rating state
  const [existingRating, setExistingRating] = useState<{ id: string; stars: number; note: string | null } | null>(null);
  const [ratingFetched, setRatingFetched] = useState(false);
  const [hoverStar, setHoverStar] = useState(0);
  const [pendingStar, setPendingStar] = useState(0);
  const [ratingNote, setRatingNote] = useState("");
  const [submittingRating, setSubmittingRating] = useState(false);
  const [ratingError, setRatingError] = useState("");
  const [ratingSuccess, setRatingSuccess] = useState(false);

  async function openStallChat() {
    if (!orderId) return;
    setOpeningChat(true);
    setChatError("");
    try {
      const token = localStorage.getItem("token");
      const response = await fetch(`${BACKEND_URL}/conversations/order/${orderId}`, {
        method: "POST", headers: { Authorization: `Bearer ${token}` },
      });
      if (!response.ok) throw new Error("Could not open a conversation for this order.");
      const result = await response.json();
      setConversationId(result.conversation.id);
      setShowMessages(true);
    } catch (cause) {
      setChatError(cause instanceof Error ? cause.message : "Could not open a conversation for this order.");
    } finally {
      setOpeningChat(false);
    }
  }

  useEffect(() => {
    let stopped = false;
    let firstLoad = true;
    async function fetchOrderDetails() {
      if (!orderId) return;
      try {
        const token = localStorage.getItem("token");
        if (!token) throw new Error("You must be logged in to view this order.");

        const res = await fetch(`${BACKEND_URL}/orders/${orderId}`, {
          headers: { Authorization: `Bearer ${token}` },
        });

        if (!res.ok) throw new Error("Failed to load this order.");

        const result = await res.json();
        if (!stopped) {
          setData(result);
          setError(null);
          // Detect the "ready" transition so we can flash a banner.
          if (!firstLoad && result.status === "ready" && prevStatus.current !== "ready") {
            setJustBecameReady(true);
            if (typeof window !== "undefined" && Notification.permission === "granted") {
              new Notification("🍱 Order Ready for Pickup!", {
                body: result.merchant_name ? `Your order from ${result.merchant_name} is ready.` : "Your order is ready for pickup.",
                icon: "/icons/icon-192x192.png",
              });
            }
          }
          prevStatus.current = result.status;
        }
      } catch (err: any) {
        if (!stopped && firstLoad) setError(err.message);
      } finally {
        if (!stopped) setLoading(false);
        firstLoad = false;
      }
    }

    fetchOrderDetails();
    const timer = setInterval(() => { if (!document.hidden) fetchOrderDetails(); }, 15_000);
    return () => { stopped = true; clearInterval(timer); };
  }, [orderId]);

  // Fetch existing rating once the order is known to be completed
  useEffect(() => {
    if (!orderId || !data || data.status !== "completed" || ratingFetched) return;
    setRatingFetched(true);
    (async () => {
      try {
        const token = localStorage.getItem("token");
        const res = await fetch(`${BACKEND_URL}/orders/${orderId}/rating`, {
          headers: { Authorization: `Bearer ${token}` },
        });
        if (!res.ok) return;
        const result = await res.json();
        if (result.rating) {
          setExistingRating(result.rating);
          setPendingStar(result.rating.stars);
          setRatingNote(result.rating.note || "");
        }
      } catch {
        // silently ignore — rating UI just shows empty
      }
    })();
  }, [orderId, data, ratingFetched]);

  async function submitRating() {
    if (!pendingStar || !orderId) return;
    setSubmittingRating(true);
    setRatingError("");
    setRatingSuccess(false);
    try {
      const token = localStorage.getItem("token");
      const res = await fetch(`${BACKEND_URL}/orders/${orderId}/rating`, {
        method: "POST",
        headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
        body: JSON.stringify({ stars: pendingStar, note: ratingNote.trim() || null }),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || "Could not submit rating.");
      }
      const saved = await res.json();
      setExistingRating(saved);
      setRatingSuccess(true);
    } catch (err) {
      setRatingError(err instanceof Error ? err.message : "Could not submit rating.");
    } finally {
      setSubmittingRating(false);
    }
  }

  // Export libraries (html2canvas + jsPDF) are loaded from CDN on demand, not
  // bundled, so saving a receipt doesn't cost every visitor extra JS.
  function loadScript(src: string): Promise<void> {
    return new Promise((resolve, reject) => {
      const existing = document.querySelector(`script[src="${src}"]`) as HTMLScriptElement | null;
      if (existing) {
        if ((existing as any)._loaded) { resolve(); return; }
        existing.addEventListener("load", () => resolve());
        existing.addEventListener("error", () => reject(new Error("Could not load a required library. Check your connection and try again.")));
        return;
      }
      const script = document.createElement("script");
      script.src = src;
      script.async = true;
      script.onload = () => { (script as any)._loaded = true; resolve(); };
      script.onerror = () => reject(new Error("Could not load a required library. Check your connection and try again."));
      document.body.appendChild(script);
    });
  }

  async function ensureExportLibs(): Promise<{ html2canvas: any; jsPDF: any }> {
    if (!(window as any).html2canvas) {
      // html2canvas-pro, not the original html2canvas: this project's Tailwind v4
      // colors are oklch()/lab(), and only the "pro" fork can parse those —
      // same API and same window.html2canvas global, so nothing else changes.
      await loadScript("https://cdn.jsdelivr.net/npm/html2canvas-pro@2.6.0/dist/html2canvas-pro.min.js");
    }
    if (!(window as any).jspdf) {
      await loadScript("https://cdn.jsdelivr.net/npm/jspdf@2.5.2/dist/jspdf.umd.min.js");
    }
    return { html2canvas: (window as any).html2canvas, jsPDF: (window as any).jspdf.jsPDF };
  }

  const receiptFileBase = () => (data?.order_number || String(orderId || "receipt")).replace(/[^a-zA-Z0-9-]/g, "");

  const handleExportImage = async () => {
    if (!receiptRef.current || exporting) return;
    setExportError(""); setExporting("image");
    try {
      const { html2canvas } = await ensureExportLibs();
      const canvas = await html2canvas(receiptRef.current, { scale: 2, backgroundColor: "#ffffff", useCORS: true });
      const link = document.createElement("a");
      link.download = `receipt-${receiptFileBase()}.png`;
      link.href = canvas.toDataURL("image/png");
      link.click();
    } catch (err) {
      setExportError(err instanceof Error ? err.message : "Could not save the receipt. Please try again.");
    } finally {
      setExporting(null);
    }
  };

  const handleExportPdf = async () => {
    if (!receiptRef.current || exporting) return;
    setExportError(""); setExporting("pdf");
    try {
      const { html2canvas, jsPDF } = await ensureExportLibs();
      const canvas = await html2canvas(receiptRef.current, { scale: 2, backgroundColor: "#ffffff", useCORS: true });
      const imgData = canvas.toDataURL("image/png");
      const pdf = new jsPDF({ orientation: "portrait", unit: "px", format: [canvas.width, canvas.height] });
      pdf.addImage(imgData, "PNG", 0, 0, canvas.width, canvas.height);
      pdf.save(`receipt-${receiptFileBase()}.pdf`);
    } catch (err) {
      setExportError(err instanceof Error ? err.message : "Could not save the receipt. Please try again.");
    } finally {
      setExporting(null);
    }
  };

  const statusLabel = data ? (STATUS_LABELS[data.status] || data.status) : "";
  const statusStyle = data ? (STATUS_STYLES[data.status] || "bg-gray-200 text-gray-800") : "";

  return (
    <main className="min-h-screen bg-gray-50 px-4 py-6 sm:p-8">
      <div className="max-w-xl mx-auto">
        <BackLink href="/orders" className="mb-6">Back to Order History</BackLink>

        {/* "Ready" flash banner — appears when the merchant marks the order ready while the customer has this page open */}
        {justBecameReady && (
          <div className="mb-5 flex items-center gap-3 bg-emerald-50 border-2 border-emerald-400 text-emerald-800 rounded-xl px-4 py-4 shadow animate-pulse">
            <span className="text-3xl">🍱</span>
            <div className="flex-1">
              <p className="font-bold text-base">Your order is ready for pickup!</p>
              <p className="text-sm text-emerald-700">Head to the stall now.</p>
            </div>
            <button
              onClick={() => setJustBecameReady(false)}
              className="text-emerald-500 hover:text-emerald-700 text-2xl leading-none cursor-pointer"
              aria-label="Dismiss"
            >×</button>
          </div>
        )}

        {/* Reorder shortcut — only shown once the order is done */}
        {data && data.merchant_id && ["completed", "rejected", "cancelled"].includes(data.status) && (
          <div className="mb-5">
            <button
              type="button"
              onClick={() => {
                try {
                  sessionStorage.setItem("reorder", JSON.stringify({
                    merchant_id: data.merchant_id,
                    items: data.items
                      .filter((i) => i.menu_item_id)
                      .map((i) => ({
                        menu_item_id: i.menu_item_id!,
                        quantity: i.quantity,
                        special_instructions: i.special_instructions ?? "",
                      })),
                  }));
                } catch { /* sessionStorage unavailable — navigate anyway */ }
                window.location.href = "/";
              }}
              className="inline-flex items-center gap-2 rounded-xl bg-orange-600 px-5 py-2.5 text-sm font-bold text-white hover:bg-orange-700 transition"
            >
              🔁 Order again from {data.merchant_name ?? "this stall"}
            </button>
          </div>
        )}

        {/* Star rating — only for completed orders */}
        {data && data.status === "completed" && (
          <div className="rounded-2xl border border-amber-200 bg-amber-50 p-5 space-y-3">
            <h2 className="text-sm font-bold text-amber-900">
              {existingRating ? "Your rating" : "How was your order?"}
            </h2>
            {/* Star picker */}
            <div className="flex items-center gap-1">
              {[1, 2, 3, 4, 5].map((star) => (
                <button
                  key={star}
                  type="button"
                  aria-label={`${star} star${star !== 1 ? "s" : ""}`}
                  onMouseEnter={() => setHoverStar(star)}
                  onMouseLeave={() => setHoverStar(0)}
                  onClick={() => { setPendingStar(star); setRatingSuccess(false); }}
                  className="text-3xl leading-none transition-transform hover:scale-110 focus:outline-none"
                >
                  <span className={(hoverStar || pendingStar) >= star ? "text-amber-400" : "text-gray-300"}>
                    ★
                  </span>
                </button>
              ))}
              {pendingStar > 0 && (
                <span className="ml-2 text-sm text-amber-800 font-medium">
                  {["Terrible", "Poor", "Okay", "Good", "Great!"][pendingStar - 1]}
                </span>
              )}
            </div>
            {/* Optional note */}
            {pendingStar > 0 && (
              <textarea
                rows={2}
                maxLength={1000}
                value={ratingNote}
                onChange={(e) => setRatingNote(e.target.value)}
                placeholder="Add a note (optional)"
                className="w-full rounded-xl border border-amber-200 bg-white px-3 py-2 text-sm text-stone-800 placeholder-stone-400 focus:outline-none focus:ring-2 focus:ring-amber-300 resize-none"
              />
            )}
            {/* Submit */}
            {pendingStar > 0 && !ratingSuccess && (
              <button
                type="button"
                onClick={submitRating}
                disabled={submittingRating}
                className="rounded-xl bg-amber-500 px-5 py-2.5 text-sm font-bold text-white hover:bg-amber-600 disabled:opacity-50 transition"
              >
                {submittingRating ? "Saving…" : existingRating ? "Update rating" : "Submit rating"}
              </button>
            )}
            {ratingSuccess && (
              <p className="text-sm font-semibold text-green-700">✓ Thanks for your feedback!</p>
            )}
            {ratingError && (
              <p role="alert" className="text-sm text-red-600">{ratingError}</p>
            )}
          </div>
        )}

        {loading && <p className="text-gray-500">Loading order...</p>}
        {error && <div className="bg-red-50 text-red-600 p-4 rounded-xl mb-4 border border-red-100">{error}</div>}

        {data && (
          <div className="space-y-5">

            {/* Message the stall about this order */}
            <div className="rounded-2xl border border-sky-200 bg-sky-50 p-4">
              {!showMessages ? (
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <p className="text-xs text-sky-800">Have a question about this order? Message the stall directly.</p>
                  <button type="button" onClick={openStallChat} disabled={openingChat}
                    className="rounded-xl bg-sky-700 px-4 py-2 text-xs font-bold text-white hover:bg-sky-800 disabled:opacity-50">
                    {openingChat ? "Opening…" : "Message the stall"}
                  </button>
                </div>
              ) : conversationId && (
                <ConversationThread conversationId={conversationId} viewerRole="customer" />
              )}
              {chatError && <p role="alert" className="mt-2 text-xs text-red-600">{chatError}</p>}
            </div>

            {/* Save/export receipt */}
            <div className="bg-white rounded-2xl shadow-sm border border-gray-200 p-4 flex flex-col sm:flex-row sm:items-center gap-3">
              <p className="text-xs text-gray-500 flex-1">Save a copy of this receipt to show at pickup or keep for your records.</p>
              <div className="flex gap-2">
                <button
                  type="button"
                  onClick={handleExportImage}
                  disabled={exporting !== null}
                  className="flex-1 sm:flex-none rounded-xl border border-orange-200 bg-orange-50 px-4 py-2 text-xs font-semibold text-orange-700 hover:bg-orange-100 disabled:opacity-50 transition"
                >
                  {exporting === "image" ? "Saving..." : "Save as Picture"}
                </button>
                <button
                  type="button"
                  onClick={handleExportPdf}
                  disabled={exporting !== null}
                  className="flex-1 sm:flex-none rounded-xl border border-orange-200 bg-orange-50 px-4 py-2 text-xs font-semibold text-orange-700 hover:bg-orange-100 disabled:opacity-50 transition"
                >
                  {exporting === "pdf" ? "Saving..." : "Save as PDF"}
                </button>
              </div>
              {exportError && <p className="text-xs text-red-600 w-full">{exportError}</p>}
            </div>

            {/* Rejected-order banner: explains why and points to a fresh order */}
            {data.status === "rejected" && (
              <div className="rounded-2xl bg-red-50 border border-red-200 px-5 py-4 text-center space-y-3">
                <p className="text-sm font-semibold text-red-800">
                  {data.refund
                    ? "The stall could not fulfil this paid order. Your refund case is ready below."
                    : "This order was rejected because the payment could not be accepted."}
                </p>
                <p className="text-xs text-red-600">
                  {data.rejection_note || (data.refund
                    ? "Your pickup slot was released. Choose a refund method and track every step on this receipt."
                    : "Your pickup slot was released. If you believe this is incorrect, please contact Payvolution support.")}
                </p>
                {!data.refund && data.merchant_id && (
                  <Link
                    href={`/merchants/${data.merchant_id}`}
                    className="inline-block rounded-xl bg-red-700 px-4 py-2 text-xs font-bold text-white hover:bg-red-800 transition"
                  >
                    Order again from this stall →
                  </Link>
                )}
              </div>
            )}

            {data.refund && (
              <CustomerRefundPanel
                orderId={data.id}
                refund={data.refund}
                onUpdated={(refund) => setData((current) => current ? { ...current, refund } : current)}
              />
            )}

            {/* Receipt (captured together for export) */}
            <div ref={receiptRef} className="space-y-5">

            {/* Header card */}
            <div className="bg-white rounded-2xl shadow-sm border border-gray-200 p-6 space-y-5">
              <div className="flex justify-between items-start border-b border-gray-100 pb-5">
                <div>
                  <p className="text-xs text-gray-400 font-mono">Order Number</p>
                  <p className="text-lg font-black text-gray-900">{data.order_number || `#${data.id.slice(0, 8).toUpperCase()}`}</p>
                  <p className="text-xs text-gray-500 mt-1">
                    {new Date(data.created_at).toLocaleString("en-MY", { timeZone: "Asia/Kuala_Lumpur", dateStyle: "medium", timeStyle: "short" })}
                  </p>
                </div>
                <span className={`px-3 py-1 rounded-full text-xs font-semibold uppercase ${statusStyle}`}>
                  {statusLabel}
                </span>
              </div>

              {/* Merchant + pickup info */}
              {(data.merchant_name || data.pickup_time) && (
                <div className="bg-orange-50 border border-orange-100 rounded-xl p-4 text-sm space-y-1">
                  {data.merchant_name && (
                    <p className="font-bold text-gray-900">📍 {data.merchant_name}</p>
                  )}
                  {data.merchant_location && (
                    <p className="text-gray-600">{data.merchant_location}</p>
                  )}
                  {data.pickup_time && (() => {
                    const { label, isToday } = formatPickupLabel(data.pickup_time);
                    return (
                      <p className="text-gray-700 mt-1">
                        🕐 Pickup slot:{" "}
                        <strong className={isToday ? "" : "text-orange-800"}>{label}</strong>
                        {!isToday && (
                          <span className="block text-xs text-orange-600 font-semibold mt-0.5">
                            Not today -- don't head to the stall until this date.
                          </span>
                        )}
                      </p>
                    );
                  })()}
                  {data.pickup_estimate && (() => {
                    const est = data.pickup_estimate;
                    const readyAt = new Date(est.expected_ready_at).toLocaleString("en-MY", { timeZone: "Asia/Kuala_Lumpur", hour: "2-digit", minute: "2-digit" });
                    const tone = est.verdict === "on_track" ? "text-emerald-700" : est.verdict === "slightly_late" ? "text-amber-700" : "text-red-700";
                    const headline = est.verdict === "on_track"
                      ? "On track for your pickup slot"
                      : `Running about ${est.minutes_after_slot} min behind your slot`;
                    const basis = est.method === "rule_of_thumb"
                      ? "Early estimate based on how busy this slot is."
                      : `Based on this stall's recent orders${est.typical_error_min != null ? `, usually within ${Math.max(1, Math.round(est.typical_error_min))} min` : ""}.`;
                    return (
                      <div className="mt-2 rounded-lg bg-white/70 px-3 py-2">
                        <p className={`font-semibold ${tone}`}>⏱️ {headline}</p>
                        <p className="text-xs text-gray-600">Expected ready around <strong>{readyAt}</strong>. {basis}</p>
                      </div>
                    );
                  })()}
                </div>
              )}

              {/* Items */}
              <div>
                <h2 className="text-sm font-semibold text-gray-700 uppercase tracking-wider mb-3">Items Ordered</h2>
                <div className="space-y-3">
                  {data.items.map((item, index) => (
                    <div key={index} className="flex justify-between items-start gap-4 text-sm">
                      <div className="min-w-0">
                        <span className="font-medium text-gray-900">{item.name}</span>
                        <span className="text-gray-500 ml-2">x{item.quantity}</span>
                        {item.special_instructions && (
                          <p className="mt-1 text-xs leading-relaxed text-orange-700">{item.special_instructions}</p>
                        )}
                      </div>
                      <span className="font-medium text-gray-900">
                        RM {(Number(item.price_at_order) * item.quantity).toFixed(2)}
                      </span>
                    </div>
                  ))}
                </div>
              </div>

              <div className="border-t border-gray-100 pt-5 flex justify-between items-center">
                <span className="text-base font-bold text-gray-900">Total Paid</span>
                <span className="text-2xl font-bold text-blue-600">
                  RM {Number(data.total_price).toFixed(2)}
                </span>
              </div>
            </div>

            {/* Payment receipt */}
            <div className="bg-white rounded-2xl shadow-sm border border-gray-200 p-6">
              <h2 className="text-sm font-semibold text-gray-700 uppercase tracking-wider mb-3">Payment Receipt</h2>
              {data.transaction_ref ? (
                <a href={data.transaction_ref} target="_blank" rel="noopener noreferrer" className="block">
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img
                    src={data.transaction_ref}
                    alt="Payment receipt screenshot"
                    crossOrigin="anonymous"
                    className="w-full max-w-xs mx-auto rounded-xl border border-gray-200 object-contain hover:opacity-90 transition cursor-pointer"
                  />
                  <p className="text-center text-xs text-gray-400 mt-2">Tap to view full size</p>
                </a>
              ) : (
                <p className="text-sm text-gray-400 text-center py-6">No receipt uploaded for this order yet.</p>
              )}
            </div>

            </div>

          </div>
        )}
      </div>
    </main>
  );
}
