import Link from "next/link";
import SiteFooter from "@/components/SiteFooter";

export default function AboutPage() {
  const survey = process.env.SURVEY_URL;
  const surveyUrl = survey && /^https:\/\//i.test(survey) ? survey : null;
  return <>
    <main className="min-h-screen bg-[#faf8f3] px-4 py-8 text-stone-900">
      <div className="mx-auto max-w-3xl space-y-6">
        <Link href="/" className="inline-flex rounded-xl border border-stone-200 bg-white px-4 py-2 text-sm font-semibold">Back to marketplace</Link>

        {/* Hero */}
        <header className="rounded-3xl bg-gradient-to-br from-orange-100 via-amber-50 to-rose-50 p-7 sm:p-10">
          <p className="text-sm font-semibold text-orange-800">Built by Sunway students, for Sunwayians</p>
          <h1 className="mt-3 text-3xl font-bold tracking-tight sm:text-4xl">The campus food app we wished existed.</h1>
          <p className="mt-5 leading-relaxed text-stone-700">Order ahead from any campus stall, skip the queue, and collect your food when it's actually ready.</p>
        </header>

        {/* Problem + Story */}
        <section className="space-y-4 rounded-2xl border border-stone-200 bg-white p-7">
          <h2 className="text-xl font-bold">Why we built this</h2>
          <p className="leading-relaxed text-stone-600">
            You have 30 minutes between lectures. By the time you walk to the food court, pick a stall, join the queue and wait — the break is gone. It's a problem every Sunway student knows, and it happens every single day.
          </p>
          <p className="leading-relaxed text-stone-600">
            Payvolution started as a pitch to solve exactly that — a campus cashless ordering platform where students could browse menus, place orders ahead of time, and pick up their food without the wait. What began as a competition idea grew into a full product, built from scratch over 2025 by two CS students at Sunway College.
          </p>
          <p className="leading-relaxed text-stone-600">
            On the merchant side, the lunch rush hits all at once with no way to plan ahead — food gets wasted or customers get turned away. So we built tools for them too: live orders, pickup slots, and demand forecasting to help stalls prepare the right amount every day.
          </p>
        </section>

        {/* Survey */}
        <section className="space-y-4 rounded-2xl border border-violet-200 bg-violet-50 p-7">
          <h2 className="text-xl font-bold">Help shape what comes next</h2>
          <p className="leading-relaxed text-stone-600">You're using the real thing — not a mockup. If something felt off, something was great, or you have a feature in mind, we want to hear it.</p>
          {surveyUrl ? <a href={surveyUrl} target="_blank" rel="noopener noreferrer" className="inline-flex rounded-xl bg-violet-700 px-5 py-3 font-semibold text-white">Take the survey</a> : <p className="text-sm text-violet-800">Our survey will be available here soon.</p>}
        </section>

        {/* Contact */}
        <p className="pb-4 text-center text-sm text-stone-400">
          Questions or bugs?{" "}
          <a href="mailto:payvolutionwebsite@gmail.com" className="font-semibold text-orange-600 hover:underline">
            payvolutionwebsite@gmail.com
          </a>
        </p>
      </div>
    </main>
    <SiteFooter />
  </>;
}
