import Link from "next/link";
import SiteFooter from "@/components/SiteFooter";

export default function AboutPage() {
  const survey = process.env.SURVEY_URL;
  const surveyUrl = survey && /^https:\/\//i.test(survey) ? survey : null;
  return <>
    <main className="min-h-screen bg-[#faf8f3] px-4 py-8 text-stone-900">
      <div className="mx-auto max-w-3xl space-y-6">
        <Link href="/" className="inline-flex rounded-xl border border-stone-200 bg-white px-4 py-2 text-sm font-semibold">Back to marketplace</Link>
        <header className="rounded-3xl bg-gradient-to-br from-orange-100 via-amber-50 to-rose-50 p-7 sm:p-10">
          <p className="text-sm font-semibold text-orange-800">Our story</p>
          <h1 className="mt-3 text-3xl font-bold tracking-tight sm:text-4xl">More time for campus life.</h1>
          <p className="mt-5 leading-relaxed text-stone-700">Sunway Express Lane is a student project built around a familiar campus problem: finding a meal and waiting for it during a short break between classes.</p>
        </header>
        <section className="space-y-4 rounded-2xl border border-stone-200 bg-white p-7">
          <h2 className="text-xl font-bold">From an idea to a campus service</h2>
          <p className="leading-relaxed text-stone-600">Developed as part of a Diploma in Computer Science project at Sunway College, the platform brings campus menus, ordering and pickup arrangements into one place. Students can browse before they reach a stall, place an order and follow its progress.</p>
          <p className="leading-relaxed text-stone-600">For merchants, it brings orders, menu availability and pickup slots together. Sales records and food planning tools help them understand demand and decide how much to prepare. Our aim is to reduce unnecessary waiting and help merchants avoid preparing more food than they can sell.</p>
        </section>
        <section className="space-y-4 rounded-2xl border border-violet-200 bg-violet-50 p-7">
          <h2 className="text-xl font-bold">Help shape what comes next</h2>
          <p className="leading-relaxed text-stone-600">Your experience matters. Tell us what makes ordering easier, what gets in the way and what you would change. Taking part in our survey is optional.</p>
          {surveyUrl ? <a href={surveyUrl} target="_blank" rel="noopener noreferrer" className="inline-flex rounded-xl bg-violet-700 px-5 py-3 font-semibold text-white">Take the survey</a> : <p className="text-sm text-violet-800">Our survey will be available here soon.</p>}
        </section>
      </div>
    </main>
    <SiteFooter />
  </>;
}
