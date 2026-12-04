import Link from "next/link";
import SiteFooter from "@/components/SiteFooter";

const SURVEY_URL = "https://forms.gle/Uj6xLqsvuHj3TDhZ7";

const FEATURES = [
  {
    icon: "🛒",
    title: "Browse & order ahead",
    body: "See every campus stall's menu before you leave your seat. Add items to your cart, pick a pickup slot and pay — all from your phone.",
  },
  {
    icon: "⏱️",
    title: "Live pickup estimates",
    body: "A trained model learns each stall's prep pace and tells you roughly when your food will be ready, so you don't stand and wait.",
  },
  {
    icon: "📊",
    title: "Smart demand planning",
    body: "Merchants see a ridge-regression forecast of how many portions to prepare each day — built from real order history, not guesswork.",
  },
  {
    icon: "🏷️",
    title: "Surplus & deals",
    body: "Stalls can list end-of-day portions at a reduced price. Less food waste, better value for students picking up a late meal.",
  },
  {
    icon: "💬",
    title: "Order messaging",
    body: "Have a question about your order? Message the stall directly — conversations anchored to a real order, no cold texts.",
  },
  {
    icon: "🔒",
    title: "Secure payments",
    body: "DuitNow payments, receipt verification, AES-GCM encrypted refund details, and bcrypt-hashed passwords — security from the start.",
  },
];

const TIMELINE = [
  {
    period: "Early 2025",
    title: "The idea",
    body: "Long queues and short breaks between lectures at Sunway Campus. Two CS students — Aanandha and Wen Chin — decided the problem was solvable with the right system.",
  },
  {
    period: "Mid 2025",
    title: "Building the core",
    body: "Next.js frontend, FastAPI backend, Supabase PostgreSQL. The first working prototype: merchants could list a menu, students could place an order and pay with DuitNow.",
  },
  {
    period: "Late 2025",
    title: "Analytics & ML",
    body: "Five hand-rolled ML modules joined the platform — demand forecasting, customer segmentation (K-Means RFM), market basket analysis, anomaly detection and wait-time prediction. No libraries; every algorithm written from scratch.",
  },
  {
    period: "2026",
    title: "Live on campus",
    body: "payvolution.app went live as a production PWA. Real merchants, real students, real orders. The platform handles payments, refunds, messaging, promotions and campus events in one place.",
  },
];

export default function AboutPage() {
  return (
    <>
      <main className="min-h-screen bg-[#faf8f3] text-stone-900">

        {/* ── Hero ─────────────────────────────────────────────── */}
        <div className="relative overflow-hidden bg-gradient-to-br from-[#F04B14] via-orange-500 to-amber-400 px-4 py-16 text-white sm:py-24">
          <div aria-hidden="true" className="pointer-events-none absolute -right-20 -top-20 h-72 w-72 rounded-full bg-white/10 blur-3xl" />
          <div aria-hidden="true" className="pointer-events-none absolute -left-10 bottom-0 h-48 w-48 rounded-full bg-white/10 blur-2xl" />

          <div className="relative mx-auto max-w-3xl">
            <Link
              href="/"
              className="mb-8 inline-flex items-center gap-2 rounded-xl border border-white/30 bg-white/15 px-4 py-2 text-sm font-semibold backdrop-blur-sm hover:bg-white/25 transition"
            >
              ← Back to marketplace
            </Link>

            <div className="flex items-center gap-3 mb-5">
              <img
                src="/payvolution-events.png"
                alt="Payvolution"
                className="h-11 w-11 rounded-2xl bg-white/20 p-2 object-contain"
              />
              <span className="rounded-full bg-white/20 px-3 py-1 text-xs font-bold uppercase tracking-widest">
                Our Story
              </span>
            </div>

            <h1 className="text-4xl font-black tracking-tight sm:text-5xl leading-tight">
              Built by Sunway Students,<br />for Sunwayians.
            </h1>
            <p className="mt-5 max-w-xl text-lg leading-relaxed text-white/85">
              Payvolution is a campus food ordering platform built by people who eat here every day. Order ahead, skip the queue, and collect your food when it's actually ready.
            </p>

            <div className="mt-8 flex flex-wrap gap-3">
              <Link
                href="/"
                className="rounded-xl bg-white px-6 py-3 text-sm font-bold text-[#F04B14] shadow hover:bg-orange-50 transition"
              >
                Browse the marketplace →
              </Link>
              <a
                href={SURVEY_URL}
                target="_blank"
                rel="noopener noreferrer"
                className="rounded-xl border border-white/40 bg-white/15 px-6 py-3 text-sm font-bold text-white backdrop-blur-sm hover:bg-white/25 transition"
              >
                Share your feedback ✍️
              </a>
            </div>
          </div>
        </div>

        <div className="mx-auto max-w-3xl space-y-10 px-4 py-12">

          {/* ── Problem Statement ─────────────────────────────── */}
          <section className="rounded-3xl border border-stone-200 bg-white p-7 sm:p-10 space-y-5">
            <p className="text-xs font-bold uppercase tracking-widest text-orange-700">The problem</p>
            <h2 className="text-2xl font-bold tracking-tight">The campus lunch crunch — on both sides of the counter</h2>

            <div className="space-y-4">
              <div className="rounded-2xl bg-orange-50 border border-orange-100 p-5">
                <p className="text-xs font-bold uppercase tracking-widest text-orange-600 mb-2">For students</p>
                <p className="leading-relaxed text-stone-700">
                  You have 30 minutes between lectures. By the time you walk to the food court, pick a stall, join the queue, wait for your order and rush back — the break is gone. You ate standing up, or skipped lunch entirely. This happens every single day, to thousands of students on campus.
                </p>
              </div>

              <div className="rounded-2xl bg-amber-50 border border-amber-100 p-5">
                <p className="text-xs font-bold uppercase tracking-widest text-amber-700 mb-2">For merchants</p>
                <p className="leading-relaxed text-stone-700">
                  The lunch rush hits all at once. Without any way to know what's coming, stall owners over-prepare and throw food away, or under-prepare and turn paying customers around. There's no tool designed for a small campus stall — only enterprise POS systems built for restaurants ten times their size.
                </p>
              </div>
            </div>

            <p className="font-semibold text-stone-800 text-lg border-l-4 border-orange-500 pl-4">
              Payvolution is our answer to both sides of that problem — built by students who live it, for the community that deserves better.
            </p>
          </section>

          {/* ── Solution ──────────────────────────────────────── */}
          <section className="space-y-4">
            <p className="text-xs font-bold uppercase tracking-widest text-orange-700">The solution</p>
            <h2 className="text-2xl font-bold tracking-tight">One platform. Every stall. Zero queuing blind.</h2>
            <div className="grid gap-4 sm:grid-cols-2">
              {FEATURES.map((f) => (
                <article
                  key={f.title}
                  className="rounded-2xl border border-stone-200 bg-white p-5 space-y-2"
                >
                  <span className="text-2xl" aria-hidden="true">{f.icon}</span>
                  <h3 className="font-bold text-stone-900">{f.title}</h3>
                  <p className="text-sm leading-relaxed text-stone-500">{f.body}</p>
                </article>
              ))}
            </div>
          </section>

          {/* ── Timeline ──────────────────────────────────────── */}
          <section className="rounded-3xl bg-gradient-to-br from-slate-900 to-slate-800 p-7 sm:p-10 text-white space-y-4">
            <p className="text-xs font-bold uppercase tracking-widest text-orange-400">How we got here</p>
            <h2 className="text-2xl font-bold tracking-tight">From lecture hall to live app</h2>
            <ol className="mt-6 space-y-0 relative">
              <div aria-hidden="true" className="absolute left-[7px] top-2 bottom-2 w-px bg-white/20" />
              {TIMELINE.map((step, i) => (
                <li key={i} className="relative pl-8 pb-8 last:pb-0">
                  <span
                    aria-hidden="true"
                    className="absolute left-0 top-1 flex h-4 w-4 items-center justify-center rounded-full bg-orange-500 ring-4 ring-slate-900"
                  />
                  <p className="text-xs font-bold uppercase tracking-widest text-orange-400">{step.period}</p>
                  <h3 className="mt-1 font-bold text-white">{step.title}</h3>
                  <p className="mt-1 text-sm leading-relaxed text-white/70">{step.body}</p>
                </li>
              ))}
            </ol>
          </section>

          {/* ── Team ──────────────────────────────────────────── */}
          <section className="rounded-3xl border border-stone-200 bg-white p-7 sm:p-10">
            <p className="text-xs font-bold uppercase tracking-widest text-orange-700">The team</p>
            <h2 className="mt-2 text-2xl font-bold tracking-tight">Built by two students, for 10,000+</h2>
            <p className="mt-3 leading-relaxed text-stone-600">
              Payvolution is a Final Year Project for the{" "}
              <strong className="text-stone-800">Diploma in Information Technology</strong>{" "}
              at Sunway College, under the module{" "}
              <strong className="text-stone-800">DIT 2166 IT Project (Part I)</strong>, supervised by{" "}
              <strong className="text-stone-800">Mr. Tan Kai Wei</strong>.
            </p>
            <p className="mt-2 leading-relaxed text-stone-500 text-sm italic">
              "Built by Sunway Students, for Sunwayians."
            </p>
            <div className="mt-6 grid gap-4 sm:grid-cols-2">
              <div className="rounded-2xl bg-orange-50 border border-orange-100 p-5 space-y-1">
                <p className="font-black text-stone-900">Aanandha James</p>
                <p className="text-xs text-stone-500">Ibekwe Chukwugozie Aanandha James</p>
                <p className="text-xs text-stone-500">Student ID: 25107707</p>
                <a
                  href="https://www.linkedin.com/in/aanandha17"
                  target="_blank"
                  rel="noopener noreferrer"
                  className="mt-2 inline-flex items-center gap-1.5 text-xs font-semibold text-orange-700 hover:underline"
                >
                  LinkedIn →
                </a>
              </div>
              <div className="rounded-2xl bg-orange-50 border border-orange-100 p-5 space-y-1">
                <p className="font-black text-stone-900">Yang Wen Chin</p>
                <p className="text-xs text-stone-500">Student ID: 25026477</p>
                <a
                  href="mailto:audreyyang0402@gmail.com"
                  className="mt-2 inline-flex items-center gap-1.5 text-xs font-semibold text-orange-700 hover:underline"
                >
                  Email →
                </a>
              </div>
            </div>
          </section>

          {/* ── Tech ──────────────────────────────────────────── */}
          <section className="rounded-3xl border border-violet-200 bg-gradient-to-br from-violet-50 to-white p-7 sm:p-10 space-y-4">
            <p className="text-xs font-bold uppercase tracking-widest text-violet-700">Under the hood</p>
            <h2 className="text-2xl font-bold tracking-tight">What it's built with</h2>
            <p className="leading-relaxed text-stone-600">
              The platform runs as a Progressive Web App — install it on your home screen and it works like a native app. The backend is a FastAPI service with a PostgreSQL database, and every ML algorithm is hand-coded from scratch: no machine learning libraries, just mathematics and Python.
            </p>
            <div className="flex flex-wrap gap-2">
              {[
                "Next.js 14", "TypeScript", "Tailwind CSS", "FastAPI", "PostgreSQL",
                "Supabase", "DuitNow / HitPay", "Ridge Regression", "K-Means RFM",
                "Market Basket Analysis", "Anomaly Detection", "Wait-Time Prediction",
              ].map((tag) => (
                <span key={tag} className="rounded-full border border-violet-200 bg-white px-3 py-1 text-xs font-semibold text-violet-800">
                  {tag}
                </span>
              ))}
            </div>
          </section>

          {/* ── Survey CTA ────────────────────────────────────── */}
          <section className="relative overflow-hidden rounded-3xl bg-gradient-to-br from-violet-700 via-violet-600 to-purple-700 p-7 sm:p-10 text-white">
            <div aria-hidden="true" className="pointer-events-none absolute -right-10 -top-10 h-48 w-48 rounded-full bg-white/10 blur-3xl" />
            <div className="relative space-y-4">
              <p className="text-xs font-bold uppercase tracking-widest text-violet-300">Help us improve</p>
              <h2 className="text-2xl font-bold tracking-tight">What do you think?</h2>
              <p className="max-w-lg leading-relaxed text-white/80">
                You're using the real thing — not a mockup, not a prototype. Built here, used here, by people who eat at these stalls too. If something felt off, something was great, or you have a feature in mind, we genuinely want to hear it. The survey takes about 2 minutes.
              </p>
              <a
                href={SURVEY_URL}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-2 rounded-xl bg-white px-6 py-3.5 text-sm font-bold text-violet-800 shadow hover:bg-violet-50 transition"
              >
                ✍️ Take the survey
                <span className="text-violet-400">→</span>
              </a>
              <p className="text-xs text-white/50 mt-2">Optional &amp; anonymous · takes ~2 minutes</p>
            </div>
          </section>

          {/* ── Contact ───────────────────────────────────────── */}
          <section className="rounded-3xl border border-stone-200 bg-white p-7 sm:p-10 text-center space-y-3">
            <h2 className="text-xl font-bold">Got a question or found a bug?</h2>
            <p className="text-stone-500 text-sm">
              Reach us at{" "}
              <a href="mailto:payvolutionwebsite@gmail.com" className="font-semibold text-orange-600 hover:underline">
                payvolutionwebsite@gmail.com
              </a>
              . We read every message.
            </p>
            <div className="pt-2 flex flex-wrap justify-center gap-3">
              <Link href="/" className="rounded-xl bg-orange-600 px-5 py-2.5 text-sm font-bold text-white hover:bg-orange-700 transition">
                Start ordering →
              </Link>
              <Link href="/register" className="rounded-xl border border-stone-200 px-5 py-2.5 text-sm font-semibold text-stone-700 hover:bg-stone-50 transition">
                Create an account
              </Link>
            </div>
          </section>

        </div>
      </main>
      <SiteFooter />
    </>
  );
}
