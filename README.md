# Payvolution: Campus Express Lane

**Order ahead from any campus stall, skip the queue, and collect your food when it's actually ready.**

Payvolution (Sunway Express Lane in the installed app) is a full-stack campus food pre-ordering and analytics platform built for the Payvolution cashless campus campaign. Customers order from a stall, pay by DuitNow QR, upload their transfer receipt and collect at a booked pickup time. Merchants check the receipt in their banking app, then accept or reject the order. Admins run the marketplace, events and refunds.

🌐 **Live:** [payvolution.app](https://payvolution.app/)

> Final Year Project, Sunway College. See [Team](#team) below.

---

## Contents

- [Features](#features)
- [Tech stack](#tech-stack)
- [Architecture](#architecture)
- [How an order moves](#how-an-order-moves)
- [Roles](#roles)
- [Getting started](#getting-started)
- [Environment variables](#environment-variables)
- [Running the tests](#running-the-tests)
- [Project structure](#project-structure)
- [Further documentation](#further-documentation)
- [Team](#team)

---

## Features

### For customers
- **Browse and order** from campus stalls and pop-up event vendors, with dietary, spice and price filters.
- **Book a pickup slot** so the food is ready when you arrive.
- **Pay by DuitNow QR** and upload the transfer receipt from your phone.
- **Track orders** live, and get an email when the food is ready (in Malaysia time).
- **Recommendations**, including "frequently bought together" suggestions.
- **Deals and surplus meals**: time-limited discounts and same-day reduced-price surplus offers.
- **Refunds**: choose an online or walk-in refund for a rejected order, then confirm or dispute the merchant's proof.
- **Messaging** with a stall about a specific order, or with admin support.
- **Personal spending analytics** on the profile.
- **Campus assistant**: a chat widget that answers menu, ordering, payment and refund questions in English, Malay and Chinese.

### For merchants
- **Menu manager** with photos, customisations, daily bookable portion limits and sold-out controls.
- **Pickup scheduling**: weekly opening hours, slot length, capacity, lead time and closed dates.
- **Order panel** with payment verification, preparing, ready and collected stages (refreshes every 15 seconds).
- **Smart receipt check** that flags receipts that look re-used, edited or risky before you press *Verify & Accept*.
- **Wait-time prediction** that estimates how far from the booked slot time an order will be ready.
- **Food Planning**: log prepared, unsold and discarded portions, and see demand forecasts for upcoming days.
- **Promotions** (percentage or RM off) and **surplus offers**, with performance reports.
- **Sales analytics**, anomaly flags and customer segments.

### For admins
- User and role management, stall visibility and ordering, and menu item approval.
- Event management for pop-up vendors and Boulevard rentals.
- Transactions, refund review and conversation oversight.
- Campus-wide analytics and a pseudonymous Food Planning dataset export (CSV).
- An Activity Log of admin changes, visible only to super admins.

### Installable PWA
The frontend ships a web app manifest, a service worker (`public/sw.js`) and an offline page, so phones can **Install** or **Add to Home Screen** the app. Shortcuts open *My orders* and the *Vendor dashboard* directly.

### Machine learning and analytics
All models are written by hand in plain Python with no external ML libraries, so every step can be explained and checked. Each one prefers a simple, transparent baseline and only uses a trained model when it beats that baseline on later, unseen data.

| Module | Technique | What it does |
|---|---|---|
| `demand_planning.py` | Weekday baseline + ridge regression | Forecasts portions per dish and day. The regression is chosen only if it beats the baseline on a chronological validation block, then scored once on a holdout. |
| `wait_time.py` | Ridge regression per stall | Predicts how early or late an order will be ready versus its slot, from portions, slot load and lead time. Falls back to the stall median or a labelled rule of thumb. |
| `receipt_check.py` | Rule-based risk scoring | Flags re-used references, duplicate images (SHA-256), payment history, EXIF editing software and old photos. It never accepts or rejects on its own. |
| `customer_segmentation.py` | k-means++ on RFM features | Groups customers into At Risk, Occasional, Regular and VIP. |
| `basket_analysis.py` | Association rules | Support, confidence and lift for "frequently bought together". |
| `anomaly_detection.py` | Walk-forward z-score | Flags unusual sales spikes or drops using only earlier days. |
| `assistant_intents.py` | Intent classifier | Classifies assistant questions. Training and evaluation scripts are in `train_*_assistant.py`. An optional hosted LLM (Groq or Gemini) can interpret intent; it is off by default. |

Forecast ranges are planning ranges, not calibrated probability intervals. See [`FYP_DATA_PLAN.md`](FYP_DATA_PLAN.md) for the data definitions and evaluation plan.

---

## Tech stack

| Layer | Technology |
|---|---|
| Frontend | Next.js 16 (App Router), React 19, TypeScript, Tailwind CSS 4 |
| Backend | FastAPI, SQLAlchemy 2 (async, asyncpg), Pydantic 2, SlowAPI rate limiting |
| Database | PostgreSQL on Supabase |
| Storage | Supabase Storage (`uploads` public bucket, `receipts` private bucket) |
| Auth | JWT login tokens (python-jose, bcrypt) and Supabase email verification codes |
| Email | Gmail SMTP for "your food is ready" emails |
| Hosting | Vercel (frontend) and Render (backend) |

---

## Architecture

```
┌──────────────────────────┐       HTTPS / JSON        ┌──────────────────────────┐
│  Next.js PWA (Vercel)    │ ────────────────────────► │  FastAPI API (Render)    │
│  payvolution.app         │ ◄──────────────────────── │  main.py + ML modules    │
│  service worker, offline │                           └────────────┬─────────────┘
└──────────────────────────┘                                        │
                                                                    ▼
                                         ┌──────────────────────────────────────────┐
                                         │ Supabase                                 │
                                         │  • PostgreSQL (orders, menus, refunds…)  │
                                         │  • Storage: uploads (public),            │
                                         │             receipts (private)           │
                                         │  • Auth email codes (custom SMTP)        │
                                         └──────────────────────────────────────────┘
```

- The browser only talks to the FastAPI backend. Supabase secret keys stay on the server.
- Receipts are stored in a private bucket and served through one-hour signed links.
- Refund bank details are encrypted before they are saved.
- The backend runs idempotent startup migrations (`startup_migrations.py`), so new tables and columns are added on deploy.
- CORS is limited to the origins listed in `allow_origins` in `backend/main.py`.
- The frontend sets security headers, including a Content Security Policy, in `next.config.ts`.

---

## How an order moves

```
draft ──(customer uploads receipt)──► pending_verification ──► preparing ──► ready ──► completed
  │                                         │
  └─ unpaid for 15 min → cancelled          └─ vendor rejects → rejected (pickup place freed)
```

Vendors can only make the moves shown. Marking an order **ready** emails the customer their pickup time in Malaysia time. A rejected paid order opens a tracked refund case.

---

## Roles

| Role | Can |
|---|---|
| Customer | Order, pay, upload receipts, track orders, request refunds, message stalls |
| Merchant | Manage their own stall: menu, pickup schedule, DuitNow QR, orders, promotions, Food Planning |
| Pop-up vendor | Book a Boulevard rental; once approved, runs a shop like a merchant for an event |
| Admin | Assign roles, show or hide stalls, manage events, review refunds, view analytics |

Everyone signs up at `/vendor/register` with an email code. An admin then assigns the merchant role. New stalls start **hidden** until an admin makes them live.

---

## Getting started

### Prerequisites
- Python 3.13 (Render's default 3.14 fails to install some packages)
- Node.js 20 or later and npm
- A Supabase project with [`SCHEMA.sql`](SCHEMA.sql) applied and both storage buckets created

### 1. Backend (FastAPI)

```bash
cd backend
python -m venv venv
venv\Scripts\activate            # Windows
# source venv/bin/activate       # macOS / Linux
pip install -r requirements.txt
copy .env.example .env           # Windows (cp on macOS / Linux), then fill it in
uvicorn main:app --reload --port 8000
```

The API runs at <http://127.0.0.1:8000>, with interactive docs at <http://127.0.0.1:8000/docs>.

### 2. Frontend (Next.js)

```bash
cd frontend
npm install
npm run dev
```

The app runs at <http://localhost:3000>. In development it calls `http://127.0.0.1:8000` by default. To point it somewhere else, set `NEXT_PUBLIC_API_URL` in `frontend/.env.local`.

### 3. Make yourself an admin

Sign up at `/vendor/register`, then run this in the Supabase SQL Editor:

```sql
update users set role = 'admin'
where lower(trim(email)) = lower(trim('you@example.com'))
returning email, role;
```

Log out and in again. Admins land on `/admin/users`.

### Deploying

Step-by-step setup for Supabase, Render and Vercel is in [`DEPLOYMENT.md`](DEPLOYMENT.md). After deploying, run the read-only smoke test from the repo root:

```bash
python scripts/smoke_public.py https://payvolution.onrender.com
```

---

## Environment variables

### Backend (`backend/.env`)

Copy [`backend/.env.example`](backend/.env.example) and fill it in. Never commit the real `.env`.

| Variable | Required | Purpose |
|---|---|---|
| `DATABASE_URL` | ✅ | Supabase session pooler connection string |
| `SECRET_KEY` | ✅ | Signs login tokens (random, 32+ characters) |
| `SUPABASE_URL` | ✅ | `https://<project>.supabase.co` |
| `SUPABASE_PUBLISHABLE_KEY` | ✅ | Sends and checks email verification codes |
| `SUPABASE_SERVICE_ROLE_KEY` | ✅ | Uploads images. Backend only. |
| `SUPABASE_PUBLIC_BUCKET` | | Public bucket name (`uploads`) |
| `SUPABASE_RECEIPT_BUCKET` | | Private receipt bucket name (`receipts`) |
| `REFUND_DATA_ENCRYPTION_KEY` | ✅ | 32-byte base64 key that encrypts refund bank details. Keep it stable and backed up. |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD` | | Gmail SMTP for "food is ready" emails (use an app password) |
| `SUPER_ADMIN_EMAILS` | | Comma-separated emails allowed to see the admin Activity Log |
| `ASSISTANT_LLM_PROVIDER` | | `off` (default), `groq` or `gemini` |
| `ASSISTANT_LLM_MODEL`, `GROQ_API_KEY`, `GEMINI_API_KEY` | | Only needed when the hosted assistant interpreter is on |
| `DB_POOL_SIZE`, `DB_MAX_OVERFLOW` | | Database pool size (defaults 3 and 2, kept under Supabase's pooler limit) |

### Frontend (`frontend/.env.local`)

| Variable | Purpose |
|---|---|
| `NEXT_PUBLIC_API_URL` | Backend URL. Defaults to `http://127.0.0.1:8000` in development and `https://payvolution.onrender.com` in production. |
| `NEXT_PUBLIC_SUPABASE_URL`, `NEXT_PUBLIC_SUPABASE_ANON_KEY` | Public Supabase settings read by `src/lib/supabase.ts`. Never put the service role key here. |

---

## Running the tests

The backend has a test suite covering checkout, refunds, promotions, pickup scheduling, demand planning, wait time, receipt checks, the assistant and more.

```bash
cd backend
python -m pytest
```

---

## Project structure

```
PayNet/
├── backend/                      FastAPI service
│   ├── main.py                   API routes
│   ├── models.py                 SQLAlchemy tables
│   ├── database.py               Async database engine and pool
│   ├── startup_migrations.py     Idempotent migrations run on startup
│   ├── auth.py, auth_endpoints.py, email_verification.py
│   ├── demand_planning.py        Food demand forecasting
│   ├── wait_time.py              Pickup wait-time prediction
│   ├── receipt_check.py          Smart receipt risk checks
│   ├── customer_segmentation.py  k-means customer segments
│   ├── basket_analysis.py        Frequently bought together
│   ├── anomaly_detection.py      Sales anomaly flags
│   ├── assistant*.py             Campus assistant (intents, search, knowledge, optional LLM)
│   ├── promotions.py, pickup_schedule.py, messaging.py, admin_audit.py, …
│   ├── data/                     Assistant training and evaluation data
│   ├── test_*.py                 Test suite
│   └── .env.example              Backend settings template
├── frontend/                     Next.js PWA
│   ├── public/                   Icons, service worker (sw.js), offline page
│   └── src/
│       ├── app/                  Pages: marketplace, orders, checkout, vendor/, admin/, events, profile…
│       ├── components/           Shared UI (dashboards, menu manager, assistant widget, PWA support…)
│       ├── context/              Cart state
│       └── lib/                  API helpers and shared logic
├── scripts/smoke_public.py       Read-only post-deploy check
├── SCHEMA.sql                    Tables and storage buckets for a new database
└── *.md                          Guides (see below)
```

---

## Further documentation

| File | What it covers |
|---|---|
| [`DEPLOYMENT.md`](DEPLOYMENT.md) | Setting up Supabase, Render and Vercel from scratch |
| [`SCHEMA.sql`](SCHEMA.sql) | Database tables and storage buckets |
| [`AUTH_EMAIL_SETUP.md`](AUTH_EMAIL_SETUP.md) | Email verification codes |
| [`SETUP_EMAIL_VERIFICATION.md`](SETUP_EMAIL_VERIFICATION.md) | Email verification setup notes |
| [`EVENT_VENDOR_GUIDE.md`](EVENT_VENDOR_GUIDE.md) | Pop-up vendors, rentals and events |
| [`FYP_DATA_PLAN.md`](FYP_DATA_PLAN.md) | Food Planning pilot, dataset definitions and evaluation plan |
| [`backend/PROMOTIONS.md`](backend/PROMOTIONS.md) | Promotions and discovery filters |
| [`backend/ASSISTANT_LLM.md`](backend/ASSISTANT_LLM.md) | Optional hosted assistant interpreter |

---

## Team

Built by Sunway students, for Sunwayians, as a Final Year Project at Sunway College.

**Developers:** Aanandha James and Yang Wen Chin (Payvolution Team)

**Student IDs:** 25107707, 25026477

**Supervisor:** Mr. Tan Kai Wei
