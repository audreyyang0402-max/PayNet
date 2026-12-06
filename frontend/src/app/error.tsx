"use client";

import { useEffect } from "react";

export default function GlobalError({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  useEffect(() => {
    // Log to the console so errors show up in Vercel's log stream.
    console.error("[GlobalError]", error);
  }, [error]);

  return (
    <main className="min-h-screen bg-[#faf8f3] flex items-center justify-center p-6">
      <div className="max-w-sm w-full text-center space-y-5">
        <div className="text-6xl">⚠️</div>
        <h1 className="text-2xl font-black text-slate-900">Something went wrong</h1>
        <p className="text-slate-500 text-sm leading-relaxed">
          An unexpected error occurred. Try refreshing the page — if the problem keeps happening, check your connection or come back in a few minutes.
        </p>
        <div className="flex justify-center gap-3 flex-wrap">
          <button
            type="button"
            onClick={reset}
            className="rounded-xl bg-[#F04B14] px-6 py-3 text-sm font-bold text-white hover:bg-orange-700 transition"
          >
            Try again
          </button>
          <a
            href="/"
            className="rounded-xl border border-slate-200 bg-white px-6 py-3 text-sm font-bold text-slate-700 hover:bg-slate-50 transition"
          >
            Go home
          </a>
        </div>
        {error.digest && (
          <p className="text-xs text-slate-400 font-mono">Error ID: {error.digest}</p>
        )}
      </div>
    </main>
  );
}
