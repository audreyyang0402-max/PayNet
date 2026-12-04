import Link from "next/link";
import SiteFooter from "@/components/SiteFooter";

const SURVEY_URL = "https://forms.gle/Uj6xLqsvuHj3TDhZ7";

const FEATURES = [
  { icon: "🛒", title: "Browse & order ahead", body: "See every campus stall's menu before you leave your seat. Add items to your cart, pick a pickup slot and pay — all from your phone." },
  { icon: "⏱️", title: "Live pickup estimates", body: "A trained model learns each stall's prep pace and tells you roughly when your food will be ready, so you don't stand and wait." },
  { icon: "📊", title: "Smart demand planning", body: "Merchants see a ridge-regression forecast of how many portions to prepare each day — built from real order history, not guesswork." },
  { icon: "🏷️", title: "Surplus & deals", body: "Stalls can list end-of-day portions at a reduced price. Less food waste, better value for students picking up a late meal." },
  { icon: "💬", title: "Order messaging", body: "Have a question about your order? Message the stall directly — no cold messages, only conversations anchored to a real order." },
  { icon: "🔒", title: "Secure payments", body: "DuitNow payments, receipt verification, AES-GCM encrypted refund details, and bcrypt-hashed passwords — security from the start." },
];

const TIMELINE = [
  { period: "Early 2025", title: "The idea", body: "A pitch competition. A real campus problem: students defaulting to cash, merchants not ready for QR, and queues that swallowed every short break between lectures. Two CS students — Aanandha and Wen Chin — decided to build the fix." },
  { period: "Mid 2025", title: "Building the core", body: "Next.js frontend, FastAPI backend, Supabase PostgreSQL. The first working prototype: merchants could list a menu, students could place an order and pay with DuitNow." },
  { period: "Late 2025", title: "Analytics & ML", body: "Five hand-rolled ML modules joined the platform — demand forecasting, customer segmentation (K-Means), market basket analysis, anomaly detection and wait-time prediction. No scikit-learn; every algorithm written from scratch." },
  { period: "2026", title: "Live on campus", body: "payvolution.app went live as a production PWA. Real merchants, real students, real orders. The platform handles payments, refunds, messaging, promotions and campus events in one place." },
];

export default function AboutPage() {
  return (
    <>
      <main className="min-h-screen bg-[#faf8f3] text-stone-900">

        {/* Hero */}
        <div className="bg-gradient-to-br from-[#F04B14] via-orange-500 to-amber-400 px-4 py-16 text-white sm:py-24">
          <div className="mx-auto max-w-2xl">
            <Link
              href="/"
              className="mb-8 inline-block text-sm font-medium text-white/80 hover:text-white"
            >
              ← Back to marketplace
            </Link>
            <p className="mb-3 text-sm font-semibold uppercase tracking-widest text-white/70">
              Built by Sunway Students, for Sunwayians
            </p>
            <h1 className="text-4xl font-black tracking-tight sm:text-5xl">
              The campus food app we wished existed.
            </h1>
            <p className="mt-4 max-w-lg text-base leading-relaxed text-white/85">
              Order ahead from any campus stall, skip the queue, and collect your food when it's actually ready.
            </p>
            <div className="mt-7 flex flex-wrap gap-3">
              <Link href="/" className="rounded-lg bg-white px-5 py-2.5 text-sm font-bold text-[#F04B14] hover:bg-orange-50 transition">
                Browse the marketplace →
              </Link>
              <a href={SURVEY_URL} target="_blank" rel="noopener noreferrer" className="rounded-lg border border-white/40 px-5 py-2.5 text-sm font-semibold text-white hover:bg-white/10 transition">
                Share feedback
              </a>
            </div>
          </div>
        </div>

        <div className="mx-auto max-w-2xl space-y-14 px-4 py-14">

          {/* Problem */}
          <section className="space-y-4">
            <h2 className="text-xl font-bold">The campus lunch problem</h2>
            <p className="leading-relaxed text-stone-600">
              You have 30 minutes between lectures. By the time you walk to the food court, pick a stall, join the queue, wait for your order and rush back — the break is gone. For merchants, the lunch rush hits all at once: no warning, no way to plan ahead, food either wasted or customers turned away.
            </p>
            <p className="leading-relaxed text-stone-600">
              Payvolution is our answer to both sides of that problem — built by students who live it, for the community that deserves better.
            </p>
          </section>

          {/* Features */}
          <section className="space-y-5">
            <h2 className="text-xl font-bold">What it does</h2>
            <div className="grid gap-4 sm:grid-cols-2">
              {FEATURES.map((f) => (
                <div key={f.title} className="rounded-2xl border border-stone-200 bg-white p-5">
                  <span className="text-xl">{f.icon}</span>
                  <h3 className="mt-2 font-semibold text-stone-900">{f.title}</h3>
                  <p className="mt-1 text-sm leading-relaxed text-stone-500">{f.body}</p>
                </div>
              ))}
            </div>
          </section>

          {/* Timeline */}
          <section className="space-y-5">
            <h2 className="text-xl font-bold">How we got here</h2>
            <ol className="space-y-6 border-l border-stone-200 pl-6">
              {TIMELINE.map((step, i) => (
                <li key={i} className="relative">
                  <span className="absolute -left-[25px] top-1 h-3 w-3 rounded-full bg-orange-500" />
                  <p className="text-xs font-semibold uppercase tracking-widest text-orange-600">{step.period}</p>
                  <h3 className="mt-0.5 font-semibold text-stone-900">{step.title}</h3>
                  <p className="mt-1 text-sm leading-relaxed text-stone-500">{step.body}</p>
                </li>
              ))}
            </ol>
          </section>

          {/* Team */}
          <section className="space-y-4">
            <h2 className="text-xl font-bold">The team</h2>
            <p className="leading-relaxed text-stone-600">
              Payvolution is a Final Year Project for the <strong>Diploma in Information Technology</strong> at Sunway College, under <strong>DIT 2166 IT Project (Part I)</strong>, supervised by <strong>Mr. Tan Kai Wei</strong>.
            </p>
            <div className="grid gap-3 sm:grid-cols-2">
              <div className="rounded-2xl border border-stone-200 bg-white p-5">
                <p className="font-bold">Aanandha James</p>
                <p className="text-xs text-stone-400">Ibekwe Chukwugozie Aanandha James · 25107707</p>
                <a href="https://www.linkedin.com/in/aanandha17" target="_blank" rel="noopener noreferrer" className="mt-2 inline-block text-xs font-semibold text-orange-600 hover:underline">LinkedIn →</a>
              </div>
              <div className="rounded-2xl border border-stone-200 bg-white p-5">
                <p className="font-bold">Yang Wen Chin</p>
                <p className="text-xs text-stone-400">25026477</p>
                <a href="mailto:audreyyang0402@gmail.com" className="mt-2 inline-block text-xs font-semibold text-orange-600 hover:underline">Email →</a>
              </div>
            </div>
          </section>

          {/* Tech */}
          <section className="space-y-4">
            <h2 className="text-xl font-bold">Under the hood</h2>
            <p className="leading-relaxed text-stone-600">
              A Progressive Web App — install it like a native app. The backend is FastAPI + PostgreSQL, and every ML algorithm is hand-coded from scratch; no machine learning libraries, just mathematics and Python.
            </p>
            <div className="flex flex-wrap gap-2">
              {["Next.js 14", "TypeScript", "Tailwind CSS", "FastAPI", "PostgreSQL", "Supabase", "DuitNow / HitPay", "Ridge Regression", "K-Means RFM", "Market Basket Analysis", "Anomaly Detection", "Wait-Time Prediction"].map((tag) => (
                <span key={tag} className="rounded-full border border-stone-200 px-3 py-1 text-xs font-medium text-stone-600">
                  {tag}
                </span>
              ))}
            </div>
          </section>

          {/* Survey */}
          <section className="rounded-2xl bg-stone-900 p-7 text-white">
            <h2 className="text-lg font-bold">What do you think?</h2>
            <p className="mt-2 text-sm leading-relaxed text-stone-400">
              You're using the real thing — not a mockup. If something felt off, something was great, or you have a feature in mind, we want to hear it. Takes about 2 minutes.
            </p>
            <a href={SURVEY_URL} target="_blank" rel="noopener noreferrer" className="mt-5 inline-block rounded-lg bg-orange-500 px-5 py-2.5 text-sm font-bold text-white hover:bg-orange-600 transition">
              Take the survey →
            </a>
          </section>

          {/* Contact */}
          <section className="text-center space-y-2">
            <p className="text-stone-500 text-sm">
              Questions or bugs?{" "}
              <a href="mailto:payvolutionwebsite@gmail.com" className="font-semibold text-orange-600 hover:underline">
                payvolutionwebsite@gmail.com
              </a>
            </p>
            <div className="flex justify-center gap-3 pt-1">
              <Link href="/" className="rounded-lg bg-orange-600 px-4 py-2 text-sm font-bold text-white hover:bg-orange-700 transition">
                Start ordering →
              </Link>
              <Link href="/register" className="rounded-lg border border-stone-200 px-4 py-2 text-sm font-semibold text-stone-700 hover:bg-stone-50 transition">
                Create account
              </Link>
            </div>
          </section>

        </div>
      </main>
      <SiteFooter />
    </>
  );
}
