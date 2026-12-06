import Link from "next/link";
import type { Metadata } from "next";

export const metadata: Metadata = {
  title: "Page not found",
};

export default function NotFound() {
  return (
    <main className="min-h-screen bg-[#faf8f3] flex items-center justify-center p-6">
      <div className="max-w-sm w-full text-center space-y-5">
        <div className="text-6xl">🍽️</div>
        <h1 className="text-2xl font-black text-slate-900">Page not found</h1>
        <p className="text-slate-500 text-sm leading-relaxed">
          This page doesn't exist or has moved. Head back to the marketplace to browse stalls.
        </p>
        <Link
          href="/"
          className="inline-block rounded-xl bg-[#F04B14] px-6 py-3 text-sm font-bold text-white hover:bg-orange-700 transition"
        >
          Back to marketplace
        </Link>
      </div>
    </main>
  );
}
