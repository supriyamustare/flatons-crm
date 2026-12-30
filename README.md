# Flatons CRM

Lead management, inventory, bookings and post-sales document engine for Flatons.

- **Backend:** Python 3.12, FastAPI, SQLAlchemy (async) + Alembic, PostgreSQL 16, Celery + Redis
- **Frontend:** React 19, TypeScript, Vite, Tailwind CSS v4, React Router, TanStack Query
- **Server:** Ubuntu on Google Cloud, Nginx, Gunicorn, systemd

## Repository layout

```
backend/     FastAPI app (app/api, core, models, schemas, services, tasks), tests, migrations
frontend/    React app (src/components, pages, hooks, lib)
nginx/       Nginx site config
systemd/     flatons-api, flatons-worker, flatons-beat service files
scripts/     deploy.sh (and backup.sh from Sprint 17)
docker-compose.dev.yml   PostgreSQL + Redis for local development only
```

## Branches

- `main` — production; changes only via pull request
- `dev` — integration branch
- `feature/<name>` — work branches, merged into `dev` by pull request

## Local development

Requirements: Python 3.12, [Poetry](https://python-poetry.org/) 2.x, Node 24 LTS, Docker Desktop.

```bash
# 1. Database + Redis
docker compose -f docker-compose.dev.yml up -d

# 2. Backend (http://localhost:8000/api/docs)
cd backend
cp .env.example .env          # use the "Local Docker dev" DATABASE_URL and set a SECRET_KEY
poetry install
poetry run uvicorn app.main:app --reload

# 3. Frontend (http://localhost:5173) — in a second terminal
cd frontend
npm install
npm run dev
```

## Database migrations

Schema changes go through Alembic and are never applied by hand in production.

```bash
cd backend
poetry run alembic revision --autogenerate -m "describe the change"   # then review the file
poetry run alembic upgrade head
```

`scripts/deploy.sh` runs `alembic upgrade head` automatically on every deploy.

## First admin user

Users are created by an admin in the app, so the very first admin is created from the command line:

```bash
cd backend
poetry run python -m app.cli create-admin --email you@company.com --name "Your Name"
```

On the server, run it as the `crm` user:

```bash
sudo -iu crm bash -c 'cd ~/flatons-crm/backend && .venv/bin/python -m app.cli create-admin --email you@company.com --name "Your Name"'
```

## Tests and linting

Integration tests need the local PostgreSQL from `docker-compose.dev.yml`. They create and rebuild
a separate `flatons_crm_test` database, so your development data is never touched.

```bash
cd backend
poetry run pytest
poetry run ruff check . && poetry run ruff format --check .

cd ../frontend
npm run typecheck
npm test
```

## Interest on delayed payment, revisions and cancellations (Dec 2026)

**How interest is calculated** (`services/demand_interest.py`; rates per project under Cost sheet settings):

- Consideration unpaid × (base 8.95% + margin 2% = 10.95% a year) ÷ 365 × days late; GST unpaid × 18% a year ÷ 365 × days late (the formula sheet), plus GST on the interest itself (18%) on the demand letter.
- **On the agreement value:** each stage's full amount and GST, whoever pays it. Own funds, GST payments, TDS and bank-loan disbursements all count, on the date received.
- **Proportional split:** a payment covers a stage's consideration and GST in that stage's ratio (e.g. ₹1,57,500 against ₹3,00,000 + ₹15,000 GST leaves ₹1,50,000 + ₹7,500). A payment made "from GST" clears GST first. The TDS calculation keeps its own rule.
- **Part payments:** interest runs day by day: on the full amount until a part payment, then on what's left (interest already earned on the paid part stays).
- **Carried forward:** interest on a stage paid late stays payable, and shows on later demands, until it's paid with an Interest receipt (or waived with an approved waiver).

**Receipts → Paid from → Interest on delayed payment:** settles interest (taken to include the GST on it); it isn't matched to stages and doesn't count as received towards the flat, an advance, or the agreement trigger. The Receipts tab shows **Interest due (incl. GST)**; the receipt letter shows it in the Interest column.

**Demands** now carry their interest (`interest_due`, incl. GST on it, worked out when the demand is made and again when it's sent) and show the total with interest.

**Part payment → revised demand:** when a receipt that pays towards an issued demand is confirmed and the demand isn't cleared, a revised version (DMD-00012 v2: what's still unpaid plus interest) is prepared and sent for approval (finance approvers are notified). Another part payment updates the same revision; paying in full withdraws it. When the revision is issued, the old letter is cancelled automatically and the customer is emailed. A revision keeps the stages' original due dates, so interest keeps running from them.

**Cancelling a demand:** cancelling an issued demand emails the customer automatically (event **Demand cancelled**, with the demand number, its date and the reason, and the replacement's number if one follows). The template is added approved; edit it under Communications. Cancelling a demand the customer never received sends nothing. Migration `4ecf52550e63`.

## Malware scanning of uploads

Every uploaded file (documents, KYC, receipts, TDS certificates, photos, evidence, change-request and ticket attachments, floor plans, bank statements) is checked **before it is stored or available to anyone** (spec: document upload step 3), and refused with a plain message if it fails:

- **Built-in checks, always on:** the real file type (PDF, JPG or PNG by content, not name), the EICAR antivirus test file, programs or scripts hidden inside a file (Windows/Linux/Mac programs, PHP, `<script>`), and PDFs with **active content**: JavaScript, launch actions, embedded files or rich media. A genuine document refused for active content can be printed to PDF and uploaded again.
- **ClamAV, when the server runs it:** each file is streamed to `clamd` and refused if a signature is found.

Server setup for ClamAV (Ubuntu):

```
sudo apt install clamav-daemon
sudo systemctl enable --now clamav-freshclam clamav-daemon
sudo usermod -aG clamav crm          # so the CRM can use clamd's socket
```

Then in `backend/.env`: `CLAMAV_SOCKET=/var/run/clamav/clamd.ctl` and, once it's running reliably, `MALWARE_SCAN_REQUIRED=true` (uploads are then refused while ClamAV is down rather than going ahead on the built-in checks). Restart the services. **Connections → Upload security** (admin) and `GET /api/health/scanner` show the state. To rescan files already stored: `poetry run python -m app.services.malware` in `backend` (lists anything that fails; nothing is deleted).

## Business calendar and reminder schedule

**Calendar › Holidays & working days** (admins edit, everyone sees): the working days of the week, business hours, and holidays, for every project or one project only. Holidays and non-working days are marked on the week view. By default every day is a working day and there are no holidays, so nothing changes until it's set up.

- **Demand due dates**: when a demand's due date (issue date + the project's payment period, or a milestone's due date) lands on a holiday or non-working day, it moves to the next working day (switch this off with "Move demand due dates off holidays").
- **Reminders** go out on working days only: a step that falls on a holiday is sent on the next working day (once).

**Projects → Reminder schedule** (admin and CRM managers; spec 4D): each project's timeline of steps, in days from the due date (negative = before it). On every step the customer's CRM (or the CRM managers) and admins are told; a step can also **email the customer** (the demand follow-up mail; before the due date, the "payment due soon" message if the follow-up template isn't approved), create a **follow-up call task** for the CRM, and **escalate** to the collections supervisor (CRM managers), the finance and CRM managers (finance approvers and CRM managers), or management review (management and legal). The default, from the spec:

| Day | Step | Customer email | Task | Escalation |
|---|---|---|---|---|
| −7 | Courtesy reminder | ✓ | | |
| −3 | Upcoming payment reminder | ✓ | | |
| 0 | Payment due notification | ✓ | | |
| 1 | Initial overdue notification | ✓ | | |
| 7 | CRM executive follow-up | ✓ | ✓ | |
| 15 | Escalation to collections supervisor | ✓ | | CRM managers |
| 30 | Escalation to finance/CRM manager | ✓ | | Finance approvers and CRM managers |
| 60 | Management review and contractual/legal escalation | | | Management and legal |

A project can be put back on the default at any time. Changes are in the audit log. Migration `19b98c98da18`.

## Stage 1: sales handover details

The booking page has a **Handover details** section (managers, admins, or the salesperson who handled the booking) for what the post-sales spec's Stage 1 asks sales to hand over:

- **Ownership**: individual, joint, company, partnership/LLP, HUF, trust or other entity (with its name); the primary applicant's date of birth; up to five **co-applicants** with relation, mobile, email, date of birth and, for joint ownership, their share (shares must add up to 100%).
- **Sales manager** (an active sales manager or admin), alongside the salesperson and channel partner already recorded.
- **Payment plan type**: construction-linked, time-linked, down-payment, subvention or other, with a note.
- **Parking** type (covered, open, stilt, basement, podium, mechanical, none) and allocation status; the slot number stays on the flat.
- **Approved discount** with what it is and who approved it.
- **Source systems**: original sales CRM ID (the lead ID by default), ERP ID and accounting customer code.

Projects have an optional **project code** (Projects → Edit), unique and shown next to the name.

Until post-sales accepts the handover, these details are copied to the case's customer profile and co-applicants, so post-sales doesn't re-enter them (co-applicants are replaced only while none has a KYC document). After acceptance, changes go through a change request. The case's **Handover** tab shows a **From sales** summary, and its checklist now also lists date of birth, ownership type, parking, payment plan type, sales manager, source IDs and the five booking documents (booking form, application, quotation, cost sheet, payment proof). These are shown as gaps but don't block acceptance; for **joint ownership**, at least one co-applicant and shares totalling 100% are required before accepting. Booking documents can be uploaded to **01 Booking & Application** while the handover is pending (other folders wait for acceptance). Migration `e00650aa7b8b`.

## Customer feedback and satisfaction

The customer is asked for feedback automatically after (spec 3D):

| Event | Department | When |
|---|---|---|
| Agreement registration | Legal | Agreement marked registered |
| Complaint closure | the ticket's team | Ticket closed as resolved (the satisfaction score given when confirming the resolution is used as the answer) |
| Defect repair | After-sales | Defect closed after the customer accepts the repair |
| Unit inspection | Projects / site | Inspection recorded with the date it took place |
| Possession handover | CRM | Handover completed |

Each event is asked about once. The customer gets an email/SMS (event **Feedback request**: drafts are added under Communications and must be approved before anything is sent) and answers on the portal under **My Feedback**: a 1–5 rating, comments, and whether anything is still unresolved. Staff can also ask by hand and record an answer given by phone, in person or by email (case → **After booking › Feedback**).

**Negative feedback** (rated 1–2, or anything unresolved) opens a review: the case's CRM (or a CRM manager) owns it, it's due in 2 days, a task appears in their Follow-ups, and CRM managers are notified. The owner records a **corrective action** with its own owner and due date, and closes the review with what was done; closing completes the task. CRM managers can reassign. Each answer also records how many other complaints the customer raised in the past 180 days.

**Reports › Satisfaction** (admin, management, CRM manager, post-sales executive, auditor): average rating, response rate, negative and unresolved counts, open and overdue reviews and closed actions, by department, project and event, plus the list of open reviews. Migration `a3c13f0e4ed6`.

## Customer change requests

Post-sales case → **Customer › Change requests**. Every change a customer asks for after booking (spec 3A): mobile, email, address for letters, co-applicants, ownership or purchaser name, nominee, authorised representative, unit or parking, payment plan or commercial terms, document corrections, other.

1. **Raise**: the CRM team (admin, CRM manager, post-sales executive) or the customer from the portal (My Profile → Request a change). Each gets a number, CR-00001.
2. **Documents**: attach the supporting documents (PDF, JPG or PNG; up to 10). They can be removed until it's verified.
3. **Verify**: the team checks it; needs at least one document. CRM managers are notified.
4. **Approve or reject**: a CRM manager or admin who neither raised nor verified it, with an **effective date** (rejecting needs a reason).
5. **Apply**: mobile, email and address are written to the customer's profile (and the booking's contact details) on the effective date: at once if it's today, otherwise by the daily job at 00:10. Everything else is never changed by the CRM: the team (or legal) carries it out through the legal and contractual process and clicks **Mark as done** with what was done. A change of name or ownership never alters the executed agreement.

Each step is in the request's history and the audit log. Customers see their requests and status on the portal's My Profile page. Who sees it: admin, CRM manager, post-sales executive, legal, management, auditor. Migration `19df237495ac`.

## Statement of account covers the payment plan only

The statement of account (Receipts tab › Statement) shows only the payment plan: agreement value and GST, stage by stage. Charges outside the plan (stamp duty, registration, legal, furnishing, maintenance deposit and the rest) are not listed and are left out of total payable, total outstanding and the own-contribution figure, because they are settled separately at registration. The ledger itself still holds them.

## Reports › Flat-wise

**Reports** sits right below Bookings in the left menu. Admin, management, sales managers, the CRM team, finance and auditors see **Flat-wise**; admins and sales managers also get a **Sales** tab (the calls, visits, conversion, campaign and staff reports that were already there); sales executives see only Sales.

Flat-wise lists every flat of every project in tower, floor and flat order, sold or not: type, carpet area, status, the buyer and mobile, booking number and date, channel partner, sales executive, agreement value, total payable, demanded, received, dues, overdue, balance to collect, agreement number and date, KYC, CRM, home loan and possession. Above it are totals and a by-project summary (flats, available, booked, agreement done, sales value, demanded, received, dues, balance). Filter by project, flat status or search.

Money uses the same calculation as Centralize: confirmed receipts only. **Download Excel** gives a Summary sheet plus one sheet per project (filtered and frozen headers); **CSV** gives one table. Each download is recorded in the audit log. API: `GET /api/flat-report?project_id=`, `GET /api/flat-report/export?format=xlsx|csv&project_id=`.

## Lead edits reach the booking and post-sales

Changing a lead's **name, mobile or email** also updates the same detail on the customer's **booking** and **post-sales customer profile**. The case page, Centralize, demand letters, emails and the customer portal all then use the new value.

- A detail is updated only if it still holds the lead's old value, or is empty.
- If post-sales has deliberately changed it (for example the full legal name as on the PAN), it's left as it is.
- The lead's history says where the change was also made and what was left as changed by post-sales.
- The customer's case history records "updated from the lead".

## Demands: one demand for everything due

- **A new booking** made after some slabs are already complete gets **one first demand** (one DMD number, one letter, one email) covering all those slabs, for example "Plinth + 1st Slab + 2nd Slab". It doesn't get a separate demand per slab.
- **Existing customers:** each new demand is one demand for the new slab. Anything still unpaid from earlier demands (and an unpaid booking amount) is added as **earlier dues**, and the letter's totals include it.
- **Project › Approve and send demands:** each customer gets one demand covering every stage going out now. Separate drafts made when milestones were verified are replaced by the combined one (marked "Combined into one demand").
- **When a slab is verified** and a customer has other due slabs not yet in any demand, they go into the same draft.
- **Only construction slabs are combined.** Booking and date stages stay separate and show as earlier dues when unpaid.
- **Payments:** a combined demand counts as paid only when all its slabs are paid. Follow-ups, reminders and interest work on the whole demand.
- **Deploying:** adds migration `4a8d2c6e9f13` (`demands.covers`). Existing demands are unchanged.

## Customer page sections

The customer page's sections are grouped so they all fit on screen without sideways scrolling: **Customer** (Handover, Customer, KYC, Agreement, Documents), **Payments** (Ledger, Receipts, Demands, Follow-ups, Loan, OCR), **After booking** (Appointments, Service, Possession, After-sales, Cancellation) and **Records** (Communications, History). On phones they are one "Section" dropdown. People see only the sections their role allows.

## Customer onboarding link (Stage 2)

When a case is accepted and the customer portal is switched on, the customer is emailed a private onboarding link, valid for 14 days. Staff can also click **Send onboarding link** (or **Send a new link**) on the **KYC** tab. The panel there shows how far the customer has got: link opened, email verified, details confirmed, submitted. A new link stops the old one working.

The customer opens the link and:
1. **Verifies** their email with a 6-digit code: 10 minutes, 5 tries, 5 codes per 15 minutes. The mobile is verified too once an SMS provider is set up. A short session cookie then keeps them in, for that case only.
2. **Reviews their details.** Empty ones (PAN, date of birth, addresses, ownership share) can be filled in. Anything already on file is changed only through **Request a correction**, which becomes a ticket for the team and is never overwritten. They tick that the details are correct.
3. **Adds joint purchasers** with their shares. They can remove only those they added themselves.
4. **Uploads each KYC document** required for each person. It uses the same checks as staff uploads; replacing a document keeps the old one in history.
5. **Sets preferences** (language, needs, contact channels, nominee) and **consents** (data processing is required; portal and electronic communication are optional).
6. **Submits for review.** It's refused, with a list, until details are confirmed, data consent is given and every document is uploaded.

Statuses follow the spec: Not started → OTP verification (link sent) → Documents pending (verified) → Under review (submitted) → Clarification required → Approved. Staff review, clarification and approval work as before. On clarification, the customer can use the same link again while it's valid.

The email is the **Onboarding link** template under Communications. It starts as a draft, so approve it first. It's a service email, so it goes before consent is recorded. Without the portal switched on, the old "onboarding pending" email is sent instead.

Deploying adds migration `9e3c5a7b1d82`.

## Welcome and CRM introduction emails

Both use the company's formats (Mail_formats.docx). They are **sent with buttons**, not automatically: on the customer's **Handover** tab, the **Welcome & introduction emails** panel. The buttons are for admins, CRM managers and post-sales executives.

- **Send welcome email:** Welcome & confirmation of booking details. It's filled from:
  - **Property details:** project, unit, tower, floor, configuration, carpet area, parking and channel partner.
  - **Commercial details** from the unit's cost sheet: price, other charges, GST, agreement value, additional charges, booking amount paid and the balance.
  - **Key terms:** the payment plan and the project's welcome-email settings (possession timeline, specifications, maintenance, other terms), plus the commitments made at booking.
  - **Signature:** the CRM manager chosen in Cost sheet settings › Welcome email.
- **Send introduction email:** you choose **From** which CRM it comes from. The default is the case's assigned CRM, else the welcome signer. It's signed with their name, mobile and email.
- **Sending again:** either can be sent again. The panel shows the last one's status (sending, sent, held, failed or not sent, with the reason), when, to whom, and from whom.
- **Booking, accepting or assigning a case sends neither.**
- **Templates:** the wording is under **Communications**, and the templates must be approved before the buttons work. They're service emails, so they go before onboarding consent is recorded; opt-outs still apply.
- **Users:** users have a **Mobile** field (Users › Add or Edit), shown in the emails they sign.

## Customer portal, part 2

New portal sections:
- **My Loan:** lender, sanction, technical and legal check status, disbursements (requested, expected, received) and the documents the bank asked for. No account or application numbers, and no UTRs.
- **My Requests:**
  - The customer raises a request in any service category; profile corrections still go through My Profile.
  - They follow it with a timeline of public messages only, never internal notes.
  - They can reply. A reply to "waiting for your reply" restarts the clock.
  - They confirm a proposed resolution with an optional 1–5 rating, or say it isn't resolved, with a reason.
- **Possession:**
  - Readiness status, what's still in progress, what the customer needs to do, and key dates.
  - Inspection and handover appointments, plus **Request an inspection slot**.
  - Snags: once one is closed, the customer accepts the fix or disputes it with a note, and after-sales is told.
- **Warranties & Defects:** warranty coverage with real dates, the customer's defect complaints with their status, and **Report a defect**, which goes straight to after-sales.
- **My Documents:**
  - Search by title, demand or receipt number, type and date.
  - Select several documents and download them as a zip, up to 30. Each document is checked on the server like a single download.
  - **Request a document** if something is missing.

Every route checks that the case belongs to the signed-in customer; another customer's case is "not found".

## Credit notes, debit notes and waivers (maker-checker)

Ledger tab › **Credit notes, debit notes and waivers**. Finance or admin proposes; a finance approver approves. The approver must be someone other than the proposer, so an admin can't approve their own. Adjustments can be made only on an approved ledger; while the ledger is a draft, finance edits it directly.

- **Credit or debit note on a payment stage:**
  - Changes the stage and the agreement value. GST at the ledger's rate moves with it.
  - Added as a charge line: a discount for a credit note; the chosen head (base price, floor rise, PLC, parking or amenities) for a debit note.
- **Credit or debit note on a statutory or other charge:** lowers that charge or adds a new one.
- **Waiver:**
  - **On a charge:** lowers that charge.
  - **On interest:** takes a percentage off one stage's interest in demand letters. Interest isn't booked in the ledger, so the ledger doesn't change.
- **On approval:** the approved ledger changes as a new version, and balances, demands and the statement all follow.
- **Limits:** a credit can't take a stage or charge below what receipts are already matched to it.
- **Withdraw or reject:** the proposer (or an admin) can withdraw a pending adjustment; the approver can reject one with a reason.
- **Reports:** numbered CN-, DN- and WV-. They appear on the statement of account and in MIS › Finance › Adjustments.
- **Deploying:** adds migration `8c4d2e6f1a37`; `deploy.sh` applies it.

## Record receipt: Paid from TDS

**Record receipt › Paid from** has **TDS** under GST. Choosing it asks for the Form 26QB acknowledgement number, the buyer's PAN (suggested from KYC) and the Form 16B number, which is optional. It is saved as a TDS credit, the same as **Record TDS** in the TDS section.

## Centralize: agreement number

Centralize has an **Agreement no.** column (the registration number) between *Booking date* and *Agreement date*. The search and the CSV export include it.

## Receipt letter columns

"Paid from" decides the column on the receipt letter. A **GST** payment is shown entirely under *ST/GST*. **Own funds**, a **loan disbursement** or **TDS** is shown entirely under *Towards Consideration*. The amount is no longer split between the two.

## TDS on the flat (section 194-IA)

When the agreement value is Rs 50 lakh or more, the buyer pays 99% to the company and deposits 1% with the government through Form 26QB. They then give us Form 16B, the TDS certificate from TRACES.

- **Receipts tab › TDS section:**
  - Shows the TDS expected so far: 1% of the stage principal paid, with GST left out.
  - Shows the amounts credited, waiting for confirmation and short.
  - Below Rs 50 lakh it says TDS isn't required, but a deposit can still be credited.
- **Record TDS** (finance or admin) takes the amount, deposit date, Form 26QB acknowledgement number, the buyer's PAN (suggested from KYC) and, optionally, the Form 16B number.
  - It creates a receipt with *Paid from: TDS*, matched to the oldest unpaid stages like any payment.
  - The same acknowledgement can't be recorded twice.
  - The total TDS can't exceed 1% of everything payable.
- **Upload Form 16B** takes a PDF, plus the certificate number.
  - A finance approver can confirm the TDS credit only after the Form 16B is uploaded. Until then the receipt shows "Needs the Form 16B".
  - Once confirmed, the credit counts as the customer's own money in balances, interest and the OCR. No "payment received" message is sent for it.
- **Ordinary receipts** can't be recorded with *Paid from: TDS*.
- **Bank reconciliation** never offers TDS credits as matches, since that money goes to the government, not to our account.
- **MIS:** MIS › Finance has a **TDS** report listing customers who are short, waiting for confirmation, or missing a Form 16B.
- **Fix:** a cancellation's "own funds" figure now includes GST payments and TDS credits.
- **Deploying:** adds migration `5b0e3c7a9d21`; `deploy.sh` applies it.

## Bank reconciliation (Stage 6)

Menu: **Bank reconciliation** (admin, finance, finance approver, CRM manager, management, auditor).

- **Import:** finance or admin uploads the collection account's statement, as a CSV or Excel file exported from net banking. The header row is found automatically. Columns are recognised by their usual names: Date, Value date, Narration/Description, Ref/Cheque/UTR, Credit/Deposit (or Amount with a Cr/Dr column), Balance.
- **What is kept:** only credits are kept. Lines already imported are skipped, so overlapping statements can be uploaded safely.
- **Automatic matching:** a credit is matched automatically when an open receipt in the project has the same amount and its UTR or cheque number appears in the line. Otherwise the line shows a suggestion: a same-amount receipt within 7 days, or the customer whose booking code or name is in the narration.
- **Actions on an unmatched line:**
  - **Match…** links it to a same-amount receipt.
  - **Create receipt…** records a receipt for the chosen customer with the credit's amount, date and reference. The receipt then waits for a finance approver's confirmation like any receipt.
  - **Ignore…** (reason required) is for bank interest, charges and transfers between own accounts.
- **Reopen:** a finance approver or admin can reopen a matched or ignored line, with a reason.
- **Match again** re-runs automatic matching, for example after receipts are recorded. **Export CSV** downloads the current view.
- **Receipts tab:** a receipt found in the bank statement shows **In bank statement**.
- **MIS:** MIS › Finance has an **Unmatched bank transactions** report.
- **Deploying:** adds migration `1835d8c92539` and the `openpyxl` dependency; `deploy.sh` installs both.

## Centralize (all customers, slab-wise collections)

Left menu → **Centralize** (under Dashboard, Projects and Leads; the page lives at `/collections`). One table of every post-sales customer across all projects:
customer, project · unit, booking date, agreement date (registered date, else signed date, else its status),
then for each payment slab the amount **demanded** and **paid**, and totals for demanded, paid, dues and overdue.
A slab counts as demanded once its demand date has come; amounts past their due date and unpaid show in red.
Filter by project or **agreement year** (or "No agreement yet"), or search by name, unit or case code; **Export CSV** downloads the whole table (audit-logged).
Visible to admin, management, CRM manager, post-sales executive, finance, finance approver and auditor.
API: `GET /api/collections`, `GET /api/collections/export`. No database change.

## Receipts: "Paid from: GST"

Record receipt → **Paid from** has three choices: Customer's own funds, Loan disbursement and **GST**. A GST
payment is the customer's own money (it counts in own funds received, OCR and MIS), but it clears the matched stage's
**GST first** and only then its principal, where other payments clear the principal first. This is used everywhere
amounts are split: the demand letter's GST received (B), interest on late GST, and the receipt document's milestone
table. The receipts list labels it "GST". Migration `979055ca1811` adds the value to `fund_source`.

## Demand letter in the company format (Demand & Tax Invoice)

Every demand gets a Word letter in the company's format (`backend/app/demand_templates/default.docx`, made from the
supplied Demand_Format.docx). It is **made automatically when the demand is approved**, and **made again as of the
day it is sent** (so dates, payments and interest are current) unless staff edited it in the Word editor, in which
case the edited version goes out. It shows:
- customer and co-applicants, address, phone, invoice number (DMD-…) and date; unit, tower and project;
- the payment period (15 days by default) and the due date;
- **(A) principal**: everything demanded up to and including this stage, less what has been received towards it;
- **(B) taxes**: CGST and SGST (half the project's GST rate each) on the same stages, less GST received;
- **(C) interest** on late payment (the formula sheet: own contribution at base rate + margin, GST at 18%, per day
  late) plus GST on that interest (18%, set in Cost sheet settings);
- GSTIN, TDS note, favouring name and the payment accounts (all three rows use the project's collection account
  from Legal & bank details), the developer's name in the logo box and the site address in the footer.
The demand email carries **one PDF**: the letter, then the architect's certificate(s). A demand is not sent if the
letter's PDF can't be made (the message says so; "Make PDF" retries). In the one-click send, such a customer is
skipped and listed, and nothing is sent to them.
Demands tab → **Letter** opens it: Review in Word editor, View PDF, Download Word, Fill the format again.
A project can have its own format: put `<project-slug>.docx` in `FILE_STORAGE_PATH/demand_templates/`.
Migration `c175a732a508` (demand_docs table).

## Interest on late payment and the architect's certificate (demands)

**Interest** (the company's formula sheet) is worked out on every demand letter for earlier stages that are past
their due date and not fully paid:
- own contribution unpaid × (base rate + margin, default 8.95% + 2% = 10.95% a year) ÷ 365 × days late;
- GST unpaid × 18% a year ÷ 365 × days late.
Only the customer's own share of a stage (the OCR split) attracts interest; the bank loan's share doesn't. Own
payments clear a stage's consideration first, then its GST. The rates are in the project's **Cost sheet settings**
(Interest on late payment). The letter shows a table per late stage, the total interest and the total payable
including interest; the demand email adds one sentence with the interest. Interest is worked out as of the day the
demand is sent. It is shown and payable, not yet booked into the ledger as a charge.

**Architect's certificate**: on the project's **Construction milestones**, a project manager, CRM manager or admin
uploads the architect's certificate (PDF) for each reported or verified milestone (**Upload architect's
certificate**; uploading again replaces it). A milestone's demand can't be sent until its certificate is there
(the Demands tab says "Waits for the architect's certificate"; the one-click send preview lists the milestones
still waiting). The demand email carries the certificate as a PDF attachment; when several stages go to a
customer in one email, their certificates are merged into one PDF.

After deploying, approve the new **"Demand issued"** email wording under **Communications** (it mentions the
interest and the attached certificate). Migration `7ef754171274`. New dependency: `pypdf`.

## Approve and send demands (one click, whole project)

Verifying a construction milestone still drafts a demand for every booked customer, but nothing reaches the
customer until a **CRM manager or admin** presses **Approve and send demands** in the project's **Construction
milestones** (or **Send demands** on one verified milestone's row). A preview lists who gets which stages and how
much, and who is on hold and why. Pressing it, for every booked customer in the project, whatever floor the flat is on:
- every completed (verified) milestone's demand is created if missing (also for customers who booked after the
  slab was done), approved (no separate finance approval) and issued, due the payment period from today;
- each customer gets **one email**: the latest stage's letter, which carries the earlier unpaid stages as earlier dues;
- customers whose agreement isn't registered yet (or whose ledger isn't approved) are held and listed;
- demands already sent or stages already paid are skipped, so pressing it again sends nothing twice.
The project's legal and bank details must be complete. API: `GET/POST /api/projects/{id}/demands/send-preview|send`.
The per-demand flow (submit, approve, send) on a case's Demands tab still works as before. No database change.

## Correcting a customer's name

Correct the name in Post-sales → case → **Customer** tab (Legal name) and **Save customer details**. The corrected
name becomes the customer's name everywhere after that: the case heading, the Post-sales list, Centralize, MIS,
demand letters, emails, the calendar, tickets and staff notifications (it's stored on the booking). Migration
`7632b2f95818` applies names already corrected before this change.

## Payment receipts in the company format (Receipts tab)

Every **confirmed** receipt has a **Receipt** button. It opens the receipt document:
1. **Create receipt** fills the company's e-Receipt format (`backend/app/receipt_templates/default.docx`, made from
   the format supplied) with: customer and co-applicants, mobile, receipt number (RCT-…) and date, project, site,
   tower, flat and floor; the payment by milestone (consideration first, then that stage's GST, continuing from
   earlier receipts on the same stage; statutory and other charges as their own rows; anything unmatched as an
   advance); payment mode, particulars, instrument date and number; the amount in words; and the developer's
   name, address, GSTIN and CIN from **Legal & bank details**. Interest and admin charges show 0 (the CRM charges none).
2. **Review in Word editor** opens it in the same ONLYOFFICE editor as the agreement. **Save** makes a new
   version and its PDF.
3. **Send to customer** emails only the PDF, using the **"Payment receipt sent (PDF attached)"** template, which an
   admin approves once under Communications. The receipt row then shows **Receipt sent**.
Who: admin, CRM manager, post-sales executive, finance and finance approver prepare and send; other ledger viewers
can view. A project can have its own format: put `<project-slug>.docx` in `FILE_STORAGE_PATH/receipt_templates/`.
Migration `e6f00a0e8291` (receipt_docs table + the email template draft).

## Demand letters wait for the registered agreement

Demands are still raised at every stage (a verified construction milestone drafts them) and go through
submit and approve as before. But **Send to customer** stays off until the case's agreement is
**registered and its registration date has come**. Until then:
- the Demands tab shows "Demand letters are on hold" with the reason, and each approved demand shows a
  greyed-out **Send to customer** with "Waits for the registered agreement";
- the server refuses to send (`POST …/demands/{id}/issue` returns 422 with the reason);
- the verified stage counts as demanded but gets **no due date**, so it can't turn overdue in the ledger,
  Centralize, MIS or the portal; the 15-day payment period starts when the letter is sent.
This matches RERA practice: up to 10% is taken at booking against receipts; stage demands follow the
registered agreement. No database change.

## Project page: booked flats

Each project page shows a **Booked flats** box above the building grid: how many flats are booked out of the total,
the agreed value and booking amounts, and one row per booked flat with the customer who booked it, mobile, booking
date, agreed price, booking amount, agreement date (or Pending) and the sales person. The customer name opens the
booking. Executives see only their own bookings, as on the Bookings page. Uses `GET /api/bookings?project_id=…`.

Left menu order: Dashboard, Projects, Leads, Centralize, Post-sales, Bookings, then the rest.

## Leads (Sprint 2)

- Lead IDs look like `LEAD-20261022-0001`, numbered per day in India time.
- Executives see and work only the leads assigned to them; leads they create are assigned to them.
  Managers and admins see everything and can reassign. Documents staff have read-only access.
- Lost and Junk need a reason. Only managers and admins can set or undo Booked.
- Duplicate phone numbers or emails trigger a warning, never a block.
- Search and filters are sent in the body of `POST /api/leads/search`, so phone numbers and
  names never appear in URLs or server logs.

## Follow-ups and notifications (Sprint 3)

- Follow-ups belong to a lead and a person. Views: Today (everything due today, including
  anything already late), Overdue (past due and not done), Upcoming (after today) and Completed.
  "Overdue" is worked out from the due time, so it is always current.
- Completing needs a short note, which goes on the lead's timeline. Rescheduling closes the old
  follow-up and creates a new one linked to it, so the history of postponements is kept.
- Executives work their own follow-ups. Managers and admins see everyone's and can assign
  follow-ups to others. Documents staff don't use follow-ups.
- In-app notifications: lead assigned to you, follow-up given to you by someone else, and a daily
  digest at 08:00 India time (Celery beat job `followups.daily_digest`). The bell checks for new
  notifications every minute. Email delivery comes in Sprint 15.

## Calls and site visits (Sprint 4)

- Calls: outcome (connected: Interested, Call back later, Not interested; not connected: No answer,
  Busy, Switched off/unreachable, Wrong number), direction, optional duration and notes. Setting a
  next date creates a follow-up. Logged from a follow-up, a call can close that follow-up too.
  Calls can be logged up to 30 days after they happened, never in the future.
- Site visits: project, date and time, how the visit came about (separate from the lead source) and
  who hosts it. Afterwards: completed (feedback, interest, next step, optional follow-up), no-show,
  rescheduled or cancelled (reason required). Outcomes can be recorded from the visit day on.
- Lead status moves automatically: scheduling a visit moves an early-stage lead to Visit scheduled;
  completing one moves it to Visit done (Revisit for later visits). Leads in Negotiation, On hold,
  Booked, Lost or Junk are never changed automatically. These changes are marked "automatic" in the
  timeline and audit log.
- The 8:00 daily digest also counts the day's site visits.

## Dashboards (Sprint 5)

`GET /api/dashboard/admin` (admins, managers: whole team) and `GET /api/dashboard/executive`
(your own work). Periods: `today`, `7d`, `30d`, or `custom` with `date_from`/`date_to` (max one year),
all in India time. Exact definitions are on `Kpis` in `backend/app/schemas/dashboard.py`:

- total leads (any date) and new leads (created in the period); deleted leads never count
- follow-ups due today (incl. today's late ones) and overdue follow-ups (any day)
- site visits in the period, excluding cancelled; and those completed
- calls in the period, connected calls, and connection rate (N/A when there were no calls)

`tests/test_dashboard.py` checks every figure against plain SQL on a 60-lead dataset.

### Dashboard overview (everyone in sales; managers can pick a person)

`GET /api/dashboard/overview?person_id=&tab=`: summary line (deals in Negotiation, New leads with no call yet),
tiles (follow-ups due by end of today incl. overdue, visits today, in closing), this week (Mon–today) and this
month for completed site visits, **sales closed** and **sales value** (live bookings by booking date), performance
cards (enquiries, site visits, sales, and spend with cost per sale for the team or calls for one person) with the
change against the **same number of days last month** and a 30-day trend, lead tabs (Fresh, Due today, Visit
booked, Closing, Re-engage = quiet 7+ days) and This month (new, active, qualified or further, unassigned, active
rate, win rate). Executives always get their own figures. Definitions: `Overview` in `backend/app/schemas/overview.py`.
The header search (Ctrl/⌘+K) passes the query to Leads in navigation state, never the address bar.

### Dashboard insights

`GET /api/dashboard/insights?person_id=`: project inventory (units sold or booked / on hold / available, price
range of units still for sale, bookings this month), lead status split (being worked = activity in the last 7
days, gone quiet, unassigned, booked, lost/junk), New leads with no call yet by owner, median first response
this month, follow-ups and site visits scheduled in the next 30 days, 12 months of leads received and deals
closed (bookings, plus leads marked Booked without a booking record), source performance over 12 months, and
recent bookings. Definitions: `Insights` in `backend/app/schemas/insights.py`; `tests/test_insights.py` checks
them against SQL. Charts on the dashboard are plain SVG (no chart library), with hidden tables for screen readers.

### Bookings

`/api/bookings`: an executive (or manager) books a unit for a lead; the unit row is locked (`SELECT … FOR UPDATE`)
and partial unique indexes allow one live booking per unit and per lead. The unit turns Booked, the lead Booked,
managers and admins are notified. Managers/admins edit details, record commission received, and cancel (reason
required; the unit returns to Available and the lead to Negotiation). Expected commission = agreed price × the
project's commission %. Leads marked Booked without a booking are listed as `missing_details`. CSV export for
managers. The dashboard's commission revenue uses a booking's expected commission where one exists.
Screens: **Bookings** (totals, filters, "details missing", CSV for managers), each booking's page (customer,
flat, deal, commission, history; managers edit, record commission received, cancel), **Book a flat** on a
lead's page (only bookable flats are offered), and **View booking** on booked units in the building grid.

### Business figures (managers and admins, Team view)

- **Leads generated**: leads created in the period. **Leads booked**: leads that moved to Booked in the period.
- **Commission revenue (estimated)**: for each booked lead, deal value (estimated value, else top of budget,
  else bottom) × its project's **Flatons commission %** (set by admins on each project, 0–100).
- **Marketing expense**: expenses dated in the period. **Estimated profit** = revenue − expense (shown as a
  loss in red when negative).
- Booked leads that can't be valued (no project, no commission % on the project, or no value or budget) are
  left out of revenue and counted separately on screen. From Sprint 11, real booking prices replace the
  estimated deal value. Executives, and anyone's "Mine" view, never see these figures.

### Team performance (managers and admins, Team view)

One row per sales person (all executives, plus managers/admins with any activity), following the dashboard
period except **Calls today**, which is always today: calls and connected (%), completed site visits,
**converted** (their leads that moved to Booked in the period), **dead** (moved to Lost or Junk in the period),
**closing rate** = converted ÷ (converted + dead) (N/A when none closed), **open leads** (assigned now and still
in progress) and **overdue** follow-ups. Each name links to that person's Staff report. Definitions are on
`TeamMember` in `backend/app/schemas/dashboard.py`; `tests/test_dashboard.py` checks every figure against SQL.

## Demo data

Clearly marked data for training and testing (users `@demo.example.com`, projects "Demo: …",
leads tagged "DEMO DATA"). `remove-demo` deletes exactly that and nothing else.

```bash
poetry run python -m app.cli seed-demo        # asks for the demo users' password
poetry run python -m app.cli remove-demo
```

On a production server both commands refuse unless you add `--allow-production`.

## Installable app (PWA)

`frontend/public/manifest.webmanifest` plus icons make the CRM installable ("Add to Home Screen").
Android Chrome only offers installation over **HTTPS**; iPhone Safari works via Share → Add to Home
Screen. The icons are placeholders made from the "F" mark; replace the PNGs in `frontend/public/`
with the official logo at the same sizes. Offline support arrives in Sprint 16.

## Projects and inventory (Sprint 6)

- **Developer projects** (a builder's new project) must have a developer; **resale listings** must not.
  This is a database CHECK constraint, not just a form rule. Existing projects from before Sprint 6
  were attached to a placeholder developer, "Developer to be confirmed"; an admin should edit those
  projects and choose the real developer.
- Developer projects: Building → Floor → Unit. Admins generate floors and units in bulk (e.g. floors
  1–4 × 6 units → 101…406; ground floor G01, basements B1-01). Resale units belong to the project
  directly, with an optional "where" note.
- Unit status: Available, On hold, Booked (set by bookings in Sprint 11), Sold, Withdrawn. Admins set
  Available/Withdrawn/Sold by hand; holds and bookings have their own flows.
- **Holds** (admins and managers): up to 14 days, optionally for a lead. Every status change locks the
  unit row first (`SELECT … FOR UPDATE`), so two people can never hold or book the same unit at once;
  `tests/test_inventory.py::test_simultaneous_holds_only_one_wins` fires five requests at the same
  instant to prove it. Expired holds show as expired immediately and are released by the Celery beat job
  `inventory.release_expired_holds` every 5 minutes.
- Everyone can browse inventory; only admins change it.

## Sales pipeline (Sprint 7)

- `GET /api/pipeline`: leads grouped by stage with count, value, weighted value and stale count;
  `GET /api/pipeline/forecast`: weighted value of open deals by project and by person;
  `GET /api/pipeline/aged`: open leads quiet for 7+ days. Same visibility as the leads list.
- **Deal value** = estimated value, else the top of the budget, else the bottom. Leads with none are
  counted as "missing value". **Weighted value** = deal value × the stage's probability.
  **Open** = every stage except Booked, Lost and Junk; Booked value is reported separately.
- **Stage probabilities** live in `pipeline_stages` (defaults in `app/models/pipeline.py`); admins edit
  them on the Pipeline page. Booked is fixed at 100%, Lost and Junk at 0%.
- **Days in stage** comes from `leads.status_changed_at`, which an ORM listener on `Lead.status`
  updates whenever the status changes, by hand, by a site visit or by any future module.
- Moving a card uses the normal status rules (`PATCH /api/leads/{id}/pipeline` is the same action as
  `POST /api/leads/{id}/status`): Lost and Junk need a reason; Booked is for managers and admins.
- The board supports mouse and touch dragging (dnd-kit), keyboard moving (focus a card's grip, Space,
  ←/→, Space; Escape cancels) and a "Move to…" menu on every card. Phones open in list view.
- `tests/test_pipeline.py` checks every board and forecast figure against plain SQL on a 60-lead dataset.

## Marketing and reports (Sprint 8)

- **Campaigns** (name, channel, optional project, dates) and **expenses** (date, amount in whole rupees,
  category, vendor) for admins and managers. A lead can be linked to a campaign when it's created or edited.
- **Receipts** (PDF, JPG or PNG, max 10 MB) are checked by their actual content, stored with a random name
  under `FILE_STORAGE_PATH/receipts/`, and only served through `GET /api/expenses/{id}/receipt` to admins
  and managers. They are never in a public folder.
- **Reports** (`/api/reports/{calls|visits|conversion|campaigns|staff}`, periods today/7d/30d/custom):
  every figure's definition is in `app/services/reports.py` and shown on screen under "How these are
  calculated". **Cost per lead = spend ÷ leads attributed to that campaign** (not all leads). Every rate or
  cost is **N/A when its denominator is zero**, never 0%. Deleted leads, and their calls and visits, never count.
- Executives see their own figures only and no campaign report or marketing spend.
  **CSV export** (`/api/reports/{kind}/export`, UTF-8 with BOM for Excel) is for admins and managers, and
  every export is written to the audit log.
- `tests/test_reports.py` checks every report against plain SQL on the demo dataset (with a deleted lead),
  and covers the Phase 2 gate items on cost per lead, N/A and export permissions.

## Incoming enquiries and the inbox (replaces CSV import)

- **Connections** (admin → Connections): one per source: website form, 99acres, MagicBricks, Housing.com,
  Facebook/Instagram lead ads, Google Ads lead forms. Each has its own address (`/api/inbound/{id}`, or
  `/api/inbound/{id}/facebook`) and a secret key that is shown once (only its SHA-256 is stored; "New key"
  replaces it). Facebook's app secret and page token are stored encrypted (key derived from `SECRET_KEY`;
  changing `SECRET_KEY` means re-entering them).
- Keys: `X-Flatons-Key` header, `?key=` in the address (portals), or `google_key` (Google Ads). Facebook is
  verified by its `X-Hub-Signature-256`; lead details are then fetched from the Graph API by the Celery job
  `inbound.facebook_lead` (retries 3 times).
- Website and portals send JSON or form fields with common names (`name`, `mobile`/`phone`/`contact_number`,
  `email`, `city`, `message`/`query`, `project`/`property_name`, `id`/`lead_id`/`query_id`), one at a time or
  as `{"leads": [...]}`. Every request is logged with its raw contents (Connections → Activity), so a portal
  that names fields differently is quick to adapt.
- Rules: a valid phone number is required (otherwise logged as "Not used"); a phone that matches an existing
  lead adds the enquiry to that lead's timeline and alerts its owner (or managers if unassigned); the same
  enquiry re-sent by a platform is recorded once; `?test=true` (or Google's test data) checks without
  creating a lead. Requests over 64 KB are refused.
- **New enquiries** (managers and admins): unassigned open leads, newest first, refreshed every 15 seconds,
  with a live count in the menu. Assigning hands the lead over and notifies the person.
- Platforms only send to **HTTPS** addresses, so live connections need the domain and certificate in place.

## Habitat, cost sheets and customer details

- **Real projects:** `python -m app.cli load-projects` creates **Habitat** (Avnee Estates, Kharadi, Pune; 214 units
  from the Kharadi area statement: 14 shops and 200 co-living/convention rooms, carpet and saleable (lease) areas;
  3.5% commission; the cost sheet template from the developer's PRINT sheet) and **Optima Heights** (no data yet). The data
  is in `backend/app/data/projects_seed.json`. Safe to run again: it only adds what's missing and never changes
  prices, held or booked units, or anything already entered.
- **Price and area** on each unit: admins and managers enter carpet area, saleable area and rate per sq ft; the price
  is rate x saleable area. Other unit changes stay admin-only.
- **Cost sheet** (`backend/app/services/cost_sheet.py`): cost = rate x chargeable area; GST per stage; furnishing per sq
  ft; stamp duty rounded up to Rs 100; registration % capped; legal and other charges; grand total. The last payment
  stage absorbs rounding so the columns always add up. Admins edit the project template (Projects -> Cost sheet
  settings; stages must total 100%); admins and managers can change any number for one unit (Edit cost sheet).
  **Print cost sheet** opens `/cost-sheet/{unit}` without the menu, ready to print or save as PDF. A booked unit's
  sheet uses the agreed price and shows the customer.
- **Customer details** on a booking (shown in the unit's Customer section and on the booking): name, applicant name,
  mobile, email ID, address, and payment preference: self, or bank payment with bank name, banker contact person and
  phone (bank details only with bank payment, enforced by the database). Editable by managers, admins and the person
  who handled the booking. A unit can be booked straight from its panel (Book this unit, with a lead search).
- **Sources in use:** 99acres, MagicBricks, Housing.com, Meta ads (Facebook / Instagram) and Google Ads, plus offline
  sources (walk-in, referral, channel partner, print, other). "Website" is retired for new leads and connections, and
  website and SMS/email for new campaigns; existing records keep their original value.

### Agreement done and floor plans

- The unit status stored as `sold` is shown everywhere as **Agreement done**. Managers and admins mark a booking's
  agreement done (with its date, not before the booking date or in the future) from the booking page or the unit
  panel: the unit turns Agreement done; **Undo** turns it back to Booked; cancelling the booking still frees the unit.
  The dashboard's project bars show Agreement done and Booked separately.
- **Floor plans** (PDF, JPG, PNG up to 15 MB; checked by content; stored under `FILE_STORAGE_PATH/floor_plans`, served
  only to signed-in staff) are uploaded on the project page by admins and managers, for the whole project, one floor,
  or one unit type. A unit's panel shows the plans for its floor and its type, or the project-wide plans if there
  are none more specific.

## Handover tab: customer & bank documents, parking

- Customer & bank documents: the case's documents in folders 01 Booking, 02 KYC, 03 Agreements, 05 Payments and
  06 Home Loan & Bank (withdrawn and rejected ones hidden), each opening the file; Upload (folder, name, file; the
  folder's usual upload roles); Send to customer / Send to bank (post-sales, CRM managers, finance, legal, admins).
  Sending emails the file as an attachment through the notification engine: to the customer with the "Document sent
  to the customer (attached)" template and their consent rules; to the bank relationship manager on the Loan tab with
  the "Document sent to the customer's bank (attached)" template (`comms.emit(..., to=(email, name))`; kept in the
  customer's communication history). Both templates are installed as drafts and must be approved.
- Parking: parking no. and cost of the customer's flat (`/post-sales/cases/{id}/parking`): the ledger's parking charge
  once the ledger exists, otherwise the flat's cost sheet.

## Agreement as a Word document (ONLYOFFICE)

- Agreement tab -> "Agreement (Word document)": Create draft from template (the project's Word template filled with the
  customer's details), Open in Word editor (ONLYOFFICE, in the browser), Save (every save is a new version in
  `agreement_docs`; nothing is overwritten), Send to customer (emails the latest version as a Word attachment through the
  notification engine, using the "Agreement draft sent" template, which must be approved under Communications).
  Post-sales, CRM managers, legal and admins edit and send; others view.
- Drafts: `backend/app/agreement_templates/default.docx` (the F Building draft) is used for every project; a project can
  have its own draft as `<project-slug>.docx` (+ `.json` with its payment percentages) shipped here or uploaded to
  FILE_STORAGE_PATH/agreement_templates. Filled from the CRM: the 41 mail-merge fields (allottees, flat, floor, areas,
  price and price in words), the payment schedule amounts (from the draft's percentages), the project name (in capitals)
  and the building. Occupation, balcony area and maintenance are left as ______; the land and approval recitals
  (Village Kesnand, Gat Nos., "Phase V") are Optima Heights' and must be corrected in the editor for other projects.
  A second allottee block appears only when there is a co-applicant.
- Each version also gets a PDF, made by ONLYOFFICE's conversion service when the version is created or saved
  (`agreement_docs.pdf_path`; a failure is kept in `pdf_error` and "Make PDF" retries). The customer receives only the
  PDF ("Agreement sent (PDF attached)" email: "Please find attached the agreement for unit ... for your review ...");
  the Word file stays internal. Send is refused until the latest version's PDF exists.
- The editor fetches and saves files server to server through signed, time-limited links (`/api/agreement-doc-files`),
  and every editor request is signed with `ONLYOFFICE_JWT_SECRET`.
- Server setup (one time): run ONLYOFFICE Document Server in Docker on localhost:8085 with JWT enabled, proxy
  `/onlyoffice/` to it (see `nginx/flatons-crm.conf`), and set `ONLYOFFICE_URL` (browser address, e.g.
  `http://35.207.197.25/onlyoffice`), `ONLYOFFICE_INTERNAL_URL` (`http://127.0.0.1:8085`), `ONLYOFFICE_JWT_SECRET` (the
  same secret as the container) and `CRM_INTERNAL_URL` (how the container reaches the CRM: `http://172.17.0.1`).
- The project Optimids was renamed Optima Heights.

## Demand follow-up mails and timeline

- Demands tab: each issued demand shows its timeline (demand date -> today -> due date, a progress bar, days passed and
  days remaining or overdue). "Send follow-up mail" (post-sales, CRM managers, finance, admins) emails the customer the
  demand date, today, days passed, days remaining or overdue, the stage, amount and due date, using the "Demand
  follow-up" template (`demand_follow_up`; a starting draft is installed and must be approved under Communications).
  Refused for unissued or fully paid demands, or when the customer has no email or consent (nothing is recorded then).
  Each follow-up is kept (`demand_followups`) and listed under the demand with its delivery status.
- The follow-up mail is also sent automatically by the daily job (`demand_followup.auto`) on the demand's timeline:
  3 days before the due date, on the due date, and 1, 7, 15 and 30 days overdue, while money is outstanding; once
  per day (deduplicated), only with an approved "Demand follow-up" template and the customer's consent. It replaces
  the older "payment due soon" mail that day. The day's reminder to admins and the owner (bell and email) says whether
  the mail went, and why not. Automatic follow-ups appear in the demand's history as "sent automatically".
- Admins and the case owner get a bell notification and an email for every follow-up sent. Admins also get the daily
  demand reminders (due in 3 days, due today, overdue), by bell and email. Staff emails go through the background
  worker (`comms.staff_email`) and are not part of a customer's communication history.
- Staff emails carry a full link to the case when `APP_URL` is set on the server (e.g. `http://35.207.197.25`), and
  amounts in Indian format (Rs 3,25,725).

## Ledger: paid and balance per charge

- Ledger tab: payments are deducted from the agreement cost. The Balances box opens with Agreement cost | Paid |
  Balance (`agreement_value`, `agreement_paid`, `agreement_balance`). The Charges table shows Amount, Paid and Balance
  for each charge: stage payments come off the base price first, then the other agreement items (parking, floor rise,
  ...), and only once the agreement cost is fully paid does anything go to GST; stamp duty, registration and the other
  charges take the payments matched to them (`ledger.paid_breakdown`, shared by the Ledger and OCR tabs). The Payment
  schedule shows Paid and Balance per stage. Only confirmed receipts count.
- OCR tab: the same Charges table (paid and balance).

## Lead 30-day window and demand due dates

- Each open lead (not booked, lost or junk) has 30 days from creation to convert: leads carry `days_left` and
  `conversion_due_on`; the list and lead page show a badge (green, amber in the last 7 days, red "Over 30 days"); the
  leads filter has a "30-day window" (7 days or fewer left / over 30 days). The daily job tells the owner (or managers,
  if unassigned) once when a lead passes 30 days, only for leads that crossed in the last 3 days.
- A demand is due the project's payment period (15 days by default) after it is issued: issuing sets the demand's due
  date, its frozen letter and the matching ledger stage to issue date + period.
- Demands tab: each issued demand not fully paid shows a countdown (`days_left` on each demand: green, amber in the
  last 3 days, "Due today", red "Overdue N days"; nothing once paid), and a Show filter (overdue / due in 3 days or less /
  not fully paid).

## Bookings: payment references, no customer block

- The "Book this flat" form no longer shows the Customer block (customer details and payment preference); the
  customer's name, mobile and email are still taken from the lead and saved with the booking. The booking page no longer
  shows the "Customer and payment" card. (The flat panel's "Customer and payment" dialog is unchanged.)
- Any payment mode except cash needs its reference: "Cheque number" for cheques, "Payment reference (UTR / transaction
  ID)" for bank transfer, UPI, card or other. Checked on the form, in Edit booking and on the server (for edits, on the
  result: switching to a non-cash mode or blanking the reference is refused).

## New leads: required fields and returning customers

- Required fields show a red star everywhere in the CRM (drawn by CSS on the label of any required field).
- New leads need name, mobile, email and source (the server refuses a new lead without an email; older leads without
  one can still be edited). Create lead stays disabled until all four are filled.
- When the mobile or email matches an existing lead the person may see, the new-lead form fills the empty customer
  fields from it (name, mobiles, email, city, source, project, configuration, budget, purpose, timeline; never remarks,
  assignee or the old enquiry's sub-source), with a note linking to that lead and Undo. Leads the person may not see are
  never used: only the existing duplicate warning appears.

## Parking and booking costs on a flat

- Projects -> click a flat -> side panel, below "Price and area": **Parking and booking costs**. Parking number and
  price are per-flat cost-sheet values (`parking_no`, `parking_charges`, edited by admins and sales managers). The
  parking price is part of the agreement value: the payment stages, GST, stamp duty and registration include it, and the
  ledger shows it as its own "Parking" charge beside the base price. The section also shows agreement cost, GST, stamp
  duty, registration, legal charges, furnishing and the total payable, with exact amounts.
- **Files for this flat** (`unit_files`): an "Upload file" button at the bottom of the panel, below "Edit unit" (PDF or image, up to 15 MB; admins and sales managers; named after the file); listed in the section with download and
  remove (logged). Visible to everyone who can see the flat.

## OCR (own contribution required) and the loan sanction letter

- OCR is worked out automatically as agreement cost - bank loan (sanctioned amount, else the amount applied for; no loan:
  the whole agreement cost), shown as the OCR amount; GST, stamp duty and other charges are the customer's own and
  shown separately. A manually set amount (below) overrides it.
- **OCR tab** (before Loan; `funding_plans`): the customer's own contribution as a fixed amount, entered by post-sales,
  CRM or finance and approved by a finance approver who didn't enter it; changing an approved amount needs a reason
  and keeps the earlier amount in its history. Loan needed = agreement value + GST - own contribution. Stamp duty,
  registration and other charges are shown separately as the customer's own (not funded by the loan). If the bank
  sanctions less than the loan needed, the shortfall is added to the own contribution required, with a warning. Own
  receipts (confirmed / awaiting confirmation), own share due now and overdue, and a stage-by-stage own/loan split
  (own share first, from the earliest stages).
- **Loan sanction letter** (Loan tab; `loans.sanction_letter_document_id`): the bank's letter with the approved loan
  amount, date and validity, filed in folder 06 through the normal document upload (review, versioning: a new letter
  becomes version 2).

## Customer portal, part 1 (Stage 8)

- Separate customer app at `/portal` (own sign-in, no staff menus): emailed 6-digit code (hashed; 10 minutes, 5 tries,
  3 requests per 15 minutes; the same reply for any email), sessions (`portal_sessions`; 60 minutes idle, 8 hours,
  HttpOnly, SameSite=Strict, path /api/portal; sign out everywhere else). Access only to accepted cases whose profile
  has the customer's email and portal consent; anything else is "not found".
- Home, My Payments (the specification's customer-facing statuses; "overdue" only after the due date), My Documents
  (released, customer-visible; signed-in downloads, logged), My Agreement, My Property, Project Updates, Notifications,
  My Profile (changes become a request for staff), Help Centre, Security.
- Off by default: set `PORTAL_ENABLED=true`; in production it also needs HTTPS (secure cookies).

## Customer notification engine (Stage 17)

- **Templates** (`comm_templates`; Communications menu: admins and CRM managers edit, management and auditors view):
  one per event and channel (email / SMS / WhatsApp), optional project override, version, language, subject, body with
  fields, mandatory flag, immediate or delayed sending. Drafts are approved by someone other than the author; approving
  a version retires the previous one. Templates may not contain links (documents go through the customer portal) or
  unknown fields. 16 starting drafts are installed; nothing is sent until they are approved.
- **Events** wired into the modules: onboarding pending (case accepted), KYC clarification (KYC rejected), agreement
  draft ready (shared) and registered, demand issued, payment due in 3 days (daily job), payment received (receipt
  confirmed), document released to the customer, complaint registered (ticket raised), possession appointment
  confirmed, defect rectified (quality checked), refund processed. Staff events stay in the in-app bell.
- **Consent** comes from the customer profile: no electronic-communication consent -> not sent (send by letter); a
  channel opt-out stops non-mandatory messages; WhatsApp needs opt-in.
- **Delivery** (`comm_messages`; Celery beat `comms.dispatch` every 2 minutes): email through SMTP (`SMTP_HOST`,
  `SMTP_PORT`, `SMTP_USER`, `SMTP_PASS`, `SMTP_FROM`, `SMTP_TLS`); messages for a channel that isn't set up are held, not
  lost. Failures retry after 5 min, 30 min and 2 h, then stop with the reason; failed or held messages can be retried.
  Duplicates for the same event and reference are ignored. History on each case's Communications tab and in the outbox.

## Management dashboard and MIS reports (Section 6)

- **MIS** menu (`/mis`; admin, management, CRM manager, finance, finance approver, auditor). Filters: project, tower,
  CRM owner, booking date range, period (from-to). Figures reuse the case-tab functions, so they always agree.
- **Dashboard**: active accounts, agreements pending, overdue receivables, open tickets; contract value, outstanding,
  collected, awaiting confirmation, collection efficiency; an exceptions list (each opens its report); dues falling in
  7/15/30 days; overdue ageing (1-30, 31-60, 61-90, 90+).
- **Finance**: by project (contract value, demanded, collected, efficiency), ageing, upcoming dues, customer-wise
  outstanding, own contribution, bank disbursement pending, unallocated receipts, failed/reversed payments, refunds
  pending, adjustments (cancellation deductions). Not available (shown with reasons): unmatched bank transactions,
  waivers, tax/TDS reconciliation.
- **Operations**: handovers not accepted, incomplete KYC, agreements by stage, documents awaiting approval / not released,
  overdue follow-ups, missed promises, open tickets by team/priority/age, SLA breaches, requests awaiting approval,
  possession-ready units, possession delays (what's pending), open snags and defects, cancellations, workload.
- **CSV export** of any list (logged). **History**: nightly snapshots (`mis_snapshots`, Celery beat `mis.snapshot`
  at 23:30) per project and overall; current = live, period = from-to, historical = snapshots.

## Post-sales (Phase 1, sprint 12): defect liability and after-sales (Stage 15)

- **Transfer**: completing the possession handover moves the customer to the after-sales team
  (`possession_files.after_sales_since`, after-sales staff notified); all history stays on the case.
- **Warranty terms per project** (`warranty_items`): name, category, provider, months, runs from possession /
  completion / purchase, basis (clause, warranty card, law). No single default. Terms used by a defect are deactivated,
  never deleted. Each customer's coverage is worked out from their actual possession date.
- **Defect register** (`defects`, `defect_files`; DEF-00001; per unit or common area): the specification's fields and
  workflow (raised, acknowledged, inspection scheduled with the customer's availability, diagnosis after the actual
  visit, responsibility, rectification with contractor and target, work done with materials, quality check by someone
  else, customer accepted -> closed / disputed -> reopened). Not covered: reason, estimate and supporting evidence
  required, and work starts only after the customer approves (declined -> closed with that reason). Overdue defects are
  reminded daily.
- **Facility-management handover** per project (`facility_handovers`): maintenance start, contacts, facilities,
  manuals, utilities, records handed to the society / FM and when, customer guidance (shown on each customer's
  After-sales tab), pending common-area defects. Kept apart from society accounting.

## Post-sales (Phase 1, sprint 11): cancellation, termination and refund (Stage 16)

- **Cancellation** (`cancellations`, CXL-00001; one live per case; withdrawn/rejected ones kept as history): who
  initiated it (customer / developer), reason, request and effective dates, supporting documents from the folder.
- **Reviews**: legal (cites the contract clause) and commercial (CRM manager), both required.
- **Settlement** (finance): checked against confirmed receipts (unconfirmed receipts block it), outstanding demands and
  open tickets; deductions each with their basis; refund = received - deductions (or the balance the customer owes).
- **Approvals**: a finance approver's check and management's approval, from two different people, neither the
  preparer (admins included). Either can reject with a reason.
- **After approval**: cancellation letter (`/cancellation-letter/{case}`, DRAFT until approved) recorded as sent;
  refund account stored encrypted and verified by a second person; refund paid (must equal the approved amount) and
  reconciled by someone else; **unit release** (CRM manager/admin) runs the booking cancellation (unit available, case
  cancelled); close once the letter is sent, the unit released and any refund reconciled.
- Nothing is erased: demands, receipts, agreements, documents and history stay traceable. The sales-side booking
  cancel is refused once post-sales has accepted the case.

## Post-sales (Phase 1, sprint 10): customer inspection, snag register, registration and handover (Stages 13 and 14)

- **Customer inspections** (`possession_inspections`): date, attendees, notes, report shared (date, how); printable
  inspection report `/inspection-report/{case}/{inspection}`.
- **Snag register** (`possession_snags` + `possession_snag_evidence`): SNG id, location, category, severity (minor /
  major / critical), source (internal / customer), owner, target date, issue and completion photos, rectification,
  verification, customer acceptance or dispute, reopen reason and count, closure date. Fixed needs rectification
  details; major/critical need a completion photo; verified by someone other than the fixer; internal snags close on
  verification, customer snags close only on the customer's acceptance (a dispute reopens). New snags withdraw readiness
  approval. Overdue snags are reminded daily (critical ones to CRM managers too).
- **Gate condition 7**: customer inspection done and no open major/critical snag (minor ones may stay open).
- **Possession status** (not ready ... handover completed) with parallel pending items; the four dates kept apart:
  construction completed (milestone verified), possession offered (letter released), legally eligible (gate first
  open), actual possession (handover).
- **Handover checklist** (identity and authorisation, keys, access cards, remotes, parking, meters, utilities, FM and
  emergency contacts, manuals, house rules, acknowledgement, signed checklist from folder 09, photos note); completing it
  needs the open gate, a possession appointment and the required items; locked afterwards.
- **Registration details** on the agreement: signatories, documents produced, receipt reference, original deed custody,
  delivery and the customer's acknowledgement.

## Post-sales (Phase 1, sprint 9): pre-possession and the possession gate (Stage 12)

- **Trigger**: a possession file (`possession_files`) opens once the project's possession milestone is verified
  (Cost sheet settings > Possession; default the last payment stage, e.g. OC); an admin can open it early with a reason.
- **A. Finance**: worked out from the ledger (outstanding, overdue vs demanded-not-yet-due, other charges, unallocated
  payments, loan not disbursed, unconfirmed receipts, open payment/receipt/demand/refund tickets, final stage demanded)
  plus finance's confirmations (authorised charges, adjustments, taxes/deposits/statutory, payment confirmation).
  **Clearance is maker-checker**: finance requests (figures frozen), a finance approver who didn't request it clears it;
  clearing with money outstanding needs a written reason (e.g. payable at possession under the agreement).
- **B. Documents** and **C. Unit readiness**: project-specific checklists (defaults from the specification); N/A and
  issues need a reason; meter readings; snags (`possession_snags`) with rectification owner and due date, verified by
  someone other than the fixer; inspection evidence from folder 09; readiness approved by a project manager/admin only
  when nothing is pending; a new snag withdraws the approval.
- **D. Gate**: legal readiness (project details + registered agreement), documents, finance clearance, unit readiness,
  CRM manager's internal approval, customer informed (possession letter released in folder 09). A "Possession handover"
  appointment can't be scheduled until these are met or covered by an exception (CRM manager/admin: reason, date,
  scope = the conditions it covers).

## Post-sales (Phase 1, sprint 8, part 2): escalation engine, service settings, service reports (Stage 11)

- **Escalation engine** (Celery beat `service.escalations`, every 15 minutes; `services/tickets.run_escalations`):
  level 1 at risk or first response overdue (owner, or CRM managers if unassigned); level 2 resolution breached
  (configured roles, default CRM managers); level 3 breached by more than N hours (default 24; admins and management).
  Each level fires once (reopening starts again); paused and resolution-proposed tickets don't escalate. Each escalation
  is kept (`ticket_escalations`: level, rule, recipients, time) and shown on the ticket.
- **Service settings** (`/service/settings`; `service_settings`; admins edit, others view): response/resolution hours
  per priority, at-risk %, reopen days, each category's team and confirmation rule, escalation recipients. Each ticket
  keeps the window and confirmation rule it was raised under (settings apply to new tickets only).
- **Service reports** (`/service/reports`, `GET /api/service/reports?start=&end=`): raised/closed/open, first response
  and resolution (average, median; resolution excludes paused time), paused time (customer / third party), response and
  resolution breaches, at risk now, escalations by level, reopened, satisfaction (average, responses, 1-5 split); overall,
  by category and by team.

## Post-sales (Phase 1, sprint 8, part 1): customer service tickets (Stage 11)

- **Tickets** (`tickets`, `ticket_events`, `ticket_attachments`; TKT-00001) raised from a case (customer and unit
  linked automatically): the specification's 15 categories, subcategory, title, description, attachments, channel,
  priority. The team comes from the category (e.g. payment -> Finance, defect -> After-sales); CRM managers/admins assign
  an owner. Workflow: raised -> assigned -> acknowledged (first response) -> in progress -> waiting for customer /
  internal team / third party -> resolution proposed -> customer confirmation -> closed (closure reason required).
- **Internal notes** never reach the customer; **messages** (to/from the customer, by channel) are the customer log.
- **Closure rules**: "resolved" needs a proposed resolution; demand, modification, snagging, defect, refund and grievance
  tickets also need the customer's confirmation (with a 1-5 satisfaction score); other reasons need a note. "Not
  satisfied" sends it back to in progress. **Reopen** within 14 days (anyone on the team) or later by a CRM manager/
  admin; the previous closure is kept.
- **SLA** (`services/tickets.py`): response and resolution targets by priority (urgent 2 h / 1 day ... low 2 days /
  15 days); paused while waiting for the customer or a third party (resolution target moves out by exactly the paused
  time; paused hours kept separately); at risk (under 25% of the window left) and breached flags.
- **Service** menu (`/service`, views: open, mine, at risk, breached, closed; category and team filters); ticket page
  (`/service/{id}`); Service tab on each case. Part 2: escalation engine, configurable SLA/category rules, reports.

## Post-sales (Phase 1, sprint 7): construction progress and project communication (Stage 10)

- **Construction progress** on each milestone (`milestone_progress` history; new milestone fields): percentage,
  planned date, phase, tower/building (information only for now), responsible project manager (the first PM to report
  progress, unless set), delay reason + revised expected date (always together), optional photos. A delay notifies CRM
  managers. **Progress never raises a demand**; only verified completion does (the specification's "Important" rule).
- **Schedule impact** (on demands or possession): recorded by a PM/CRM/admin, approved by a CRM manager or admin who
  didn't record it.
- **Customer-facing project updates** (`project_updates`, photos, corrections): written by PM/CRM/post-sales/admin,
  waiting for approval; published by a CRM manager or admin other than the author (or returned with a reason);
  published updates are never edited or deleted: corrections keep the earlier wording, who, when and why. For the
  customer portal when it opens.
- Per-tower milestones and demands for multi-tower projects are left until a multi-tower project's structure is known.
- `nginx/flatons-crm.conf`: upload limit 25 MB (the API allows up to 20 MB); index.html is never cached.

## Post-sales (Phase 1, sprint 6, part 2): the appointment calendar

- **Appointments** (`appointments`; APT-00001) per case: agreement signing, registration, site visit, customer
  inspection, possession handover, defect inspection, document collection, other. Owner (defaults to the case owner),
  date/time, duration, location, documents to bring, notes, customer confirmation (date and how), reschedules (the old
  one kept with its reason; confirmation needed again), cancellation (reason), attendance (outcome) or no-show.
- **Double booking**: an owner with an overlapping appointment gets a 409 unless the booking is confirmed (`allow_clash`).
- **No-show** sets a follow-up for the next day; it shows in Follow-ups due ("Missed appointment") until rescheduled.
- **Calendar** (`/calendar`, `GET /api/calendar?start=&days=&mine=`): appointments, registration appointments from
  agreements (not entered twice) and, for sales roles, sales site visits (executives see their own). Week view; on
  phones a day list, and the Calendar sits in post-sales staff's bottom bar.
- **Daily (09:00)**, to the owner (CRM managers if none): tomorrow's and today's appointments (today's flags unconfirmed
  ones), attendance not recorded, missed-appointment follow-ups. Customer-facing reminders come with the portal.

## Post-sales (Phase 1, sprint 6, part 1): home loan coordination

- **Loans** (`loans`, `loan_doc_requests`, `loan_disbursements`; one open loan per case, closed ones kept with a reason),
  per the specification's Stage 9: lender, application no., customer consent (required before any coordination),
  applied/sanctioned amounts, sanction date and validity, bank RM contact, technical/legal verification, pending
  conditions, follow-up owner and next follow-up date.
- **Workflow** worked out from what's recorded (`services/loans.stage`): details captured -> documents requested ->
  documents submitted -> bank review -> disbursement requested -> awaited -> funds received -> reconciled.
- **Disbursements**: request (never beyond the sanction), acknowledge with an expected date / delay reason, cancel with a
  reason, record funds received (finance: date, amount, UTR) which creates a **loan receipt** in Receipts. It counts
  only when a finance approver confirms it, and demands are never marked paid automatically.
- **Daily (09:00)**: delayed disbursements (owner; CRM managers too from 7 days), loan follow-ups due, sanctions
  expiring in 15/7/1 days. Warnings when the ledger's loan differs from the sanction.
- **Access**: only ledger viewers see loan data; post-sales, CRM, finance and admin edit; finance/admin record funds.

## Post-sales (Phase 1, sprint 5, part 2): the sale agreement workflow

- **Agreements** (`agreements`; AGR-00001; one live per case, cancelled ones kept with a reason), following the
  specification's Stage 4: initiated -> data verified -> drafted (versioned) -> internal review -> (changes requested)
  -> customer review -> execution preparation -> signed & registered -> final uploaded -> released ("completed").
- **Starting conditions are per project** (Cost sheet settings > Agreement): minimum % of the agreement value received
  (confirmed receipts; default 10), KYC approved (on/off), plus an approved ledger.
- **Data checks / discrepancies** (`services/agreements.checks`): legal name and PAN, ownership structure, co-applicant
  PANs, unit areas, booking price = ledger base price, schedule = agreement value and GST, developer legal details.
- **Draft** from the project's clauses (placeholders until Legal supplies approved wording; `{project}`, `{unit_no}`,
  `{agreement_value}` (Indian grouping), `{agreement_no}`): parties, unit, consideration, schedule. `/agreement-draft/{case}`
  prints it, DRAFT-marked until registered. Each new draft is a version; approvals start over.
- **Internal review**: legal and finance (finance approver) both approve; never the drafter; an admin can give one
  side only. Customer review is recorded by staff (portal later). Execution: stamp duty (from the ledger), registration
  fee, appointment, sub-registrar office, ID documents, signing note; registration needs those first.
- **Final upload** goes into folder 03 (linked to the agreement, registration number as document number) for the
  folder's review and release; the agreement shows "Released to customer" once released.

## Post-sales (Phase 1, sprint 5, part 1): the customer document folder

- **Customer folder** (`case_documents`; DOC-00001; files under `FILE_STORAGE_PATH/case_docs`): the specification's 11
  categories (01 Booking & Application ... 11 Other Project Documents). Mandatory metadata: category, type, title,
  number, date, validity, linked reference, uploader and time, verification (pending/verified/rejected/expired),
  approval (under approval/approved/released/withdrawn/rejected), version, visibility (internal/customer), SHA-256.
- **Process**: upload (type/size checked by content; duplicate file or live duplicate number in the category refused)
  -> review by someone other than the uploader (approve or reject with a reason; rejected files stay in the history)
  -> release to the customer (CRM manager/admin) or withdraw (with a reason). A new version needs a reason; a
  released old version is withdrawn automatically. Uploads, reviews, releases, withdrawals and downloads are audited.
- **Who** (`services/case_documents.py`): view by category (KYC: KYC viewers; demands/payments/loan: ledger viewers;
  others: all post-sales roles); upload and review by category (e.g. legal for agreements, finance approver for
  payments/loan/demands, site for construction/possession/warranties).
- Generated documents appear in their folder without being stored twice: KYC files (02), issued/cancelled demand
  letters (04), confirmed receipts and the statement of account (05).
- Not yet: malware scanning (needs a scanner such as ClamAV on the server; planned for hardening).

## Post-sales (Phase 1, sprint 4, part 2): follow-ups, promises to pay, reminders

- **Payment follow-ups** (`payment_follow_ups`): how (call, email, SMS, WhatsApp, visit, letter, note), outcome
  (reached, not reachable, promised to pay, disputed, says already paid, other), note, optional demand, contact date
  (last 30 days), optional next follow-up (next 60 days). Logged by post-sales, CRM, finance or admin; visible to
  ledger viewers. A promise needs an amount and a date in the next 90 days.
- A promise is **kept** when confirmed receipts recorded after it was made, dated by the promise date, reach the
  amount; **broken** once the date passes without that; **open** until then.
- **Daily reminders** (Celery beat `postsales.payment_reminders`, 09:00 India time; `services/followups.run_reminders`)
  to the case owner (or CRM managers if none): issued demands due in 3 days / today / overdue 1, 7, 15, 30 days
  (CRM managers too from 15); broken promises (owner, whoever logged it, CRM managers; once); follow-ups due today.
  The same reminder isn't repeated within 20 hours. Customer-facing SMS/email/WhatsApp come with the portal phase.
- Post-sales home: **Follow-ups due** (follow-ups due, promises due today or broken) via `/api/post-sales/follow-ups/due`.

## Post-sales (Phase 1, sprint 4, part 1): milestones and demands

- **Construction milestones** (`project_milestones`, `milestone_evidence`; files under `FILE_STORAGE_PATH/milestones`):
  the project's payment stages after Booking. Project managers, site staff or admins report one complete with a date
  and 1-10 evidence files; a CRM manager or admin who didn't report it verifies or returns it (with a reason).
- **Verifying** a milestone marks that stage **demanded** today and **due** after the project's "days to pay a
  demand" (cost sheet settings, default 15) in every live booking's ledger, and drafts a demand where the ledger is
  approved. Stages now have `demanded_on` (counts in "currently demanded") and `due_date` (counts as overdue after it).
  Ledger schedule edits keep these dates.
- **Demands** (`demands`; DMD-00001): this stage still unpaid (incl. GST) + earlier demanded stages still unpaid,
  due date. Finance submits (needs the project's legal and bank details complete); a finance approver who didn't
  submit approves or returns. Approval **freezes the letter** (the bank account number kept encrypted). Post-sales,
  CRM, finance or admin record how it was issued. A correction = cancel with a reason (+ a new version); one live
  demand per stage. Payment status (unpaid / part paid / paid / overdue) comes from confirmed receipts.
- **Demand letter**: `/demand-letter/{case}/{demand}` (print or save as PDF); DRAFT-marked until approved.
- Floor plans are now visible to post-sales staff too.

## Post-sales (Phase 1, sprint 3): receipts and reconciliation

- **Receipts** (`receipts`, `receipt_allocations`; RCT-00001): amount, date, mode (cheque, DD, NEFT, RTGS, IMPS,
  UPI, card, cash, other), source (own funds or loan disbursement), payer, reference, bank. Rules: a reference for
  everything but cash; no cash of Rs 2,00,000 or more (Income-tax Act s.269ST; also a database rule); no future
  dates; a live reference can't be recorded twice (a bounced cheque may be presented again); loan disbursements need
  a sanctioned loan on the ledger.
- **Matching**: oldest unpaid stages first by default, or by hand to stages (by stage number) and to statutory/other
  charges. Nothing can be matched beyond what's unpaid (live receipts reserve their matches); the rest is an advance.
  Ledger schedule/charge edits that would fall below matched amounts are refused.
- **Maker-checker**: finance records and matches; a finance approver (never the recorder) confirms. Only confirmed
  receipts count. Approvers mark cheques/DDs **bounced** or confirmed receipts **reversed**, with a reason; nothing is
  deleted. Every step is in the case history and audit log.
- The booking amount becomes a receipt waiting for confirmation when the ledger is generated (and, by migration, for
  ledgers that already existed), using the booking's payment mode and reference.
- Balances now come from confirmed, matched receipts (`services/payments.position`), plus "waiting for confirmation"
  and "advance". **Statement of account**: `/statement/{case}` (print or save as PDF).

## Post-sales (Phase 1, sprint 2): the financial ledger

- One ledger per accepted case (`ledgers`, `ledger_charges`, `ledger_schedule_items`). **Generate** builds a draft
  from the unit's cost sheet at the agreed price: base price, GST, stamp duty, registration, legal, furnishing and
  other charges, plus the project's payment stages (Booking due on the booking date; later stages due on their
  construction milestone). The lender comes from the booking's bank payment details.
- Charge groups: agreement value (base, floor rise, PLC, parking, amenities, discounts as negative amounts), GST,
  statutory (stamp duty, registration), other charges (outside the payment plan).
- Rules before submitting/approving (`services/ledger.problems`): schedule amounts = agreement value; schedule GST =
  GST charge = GST rate x agreement value; loan <= total payable and needs a lender; milestone stages need a name.
- **Maker-checker**: finance executives (and admins) prepare and submit; finance approvers (and admins) approve or
  return with a reason, never their own submission. Approved ledgers are locked; an approver reopens with a reason
  (new version). Every step is in the case history and the audit log; approvers are notified.
- Seven balances (`services/ledger.balances`): total outstanding, currently demanded, overdue (due date passed),
  own contribution still required, loan not yet disbursed, under dispute, other charges. Until receipts arrive the
  booking amount counts as received (own funds); disbursements and disputes are 0 until their modules exist.
- Viewers: admin, CRM manager, post-sales executive, finance, finance approver, management, auditor.

## Post-sales (Phase 1, sprint 1): handover, customer master and KYC

- **Roles** (`app/models/user.py`): besides admin, manager, executive and docs, there are post-sales roles:
  `postsales_exec`, `crm_manager`, `finance`, `finance_approver`, `legal`, `project_manager`, `site`, `service`,
  `after_sales`, `management`, `auditor`. Post-sales roles never see pre-sales leads (API and pages); sales see only a
  booking's post-sales status, never KYC or the customer master. KYC files: admin, CRM manager, post-sales executive,
  legal and auditor only; every view is logged.
- **Case per booking** (`postsales_cases`, PSC-00001): created when a booking is recorded (existing live bookings got
  one in the migration). Post-sales accepts the handover (required: customer name, mobile, unit, agreed price,
  payment plan) or returns it to sales with a reason; sales resends after fixing. Cancelling the booking cancels
  the case.
- **Customer master** (`customer_profiles`, `co_applicants`): ownership type, legal name, PAN, DOB, co-applicants
  with ownership shares (joint: must total 100%), nominee, addresses, language, contact preferences, consents
  (timestamped). Changing identity details after approval sends onboarding back to review.
- **KYC** (`kyc_documents`, files under `FILE_STORAGE_PATH/kyc`): requirements per applicant (PAN, identity,
  address, photo; entity documents for companies, firms, HUFs, trusts). Files checked by content, SHA-256
  fingerprinted, duplicates refused, replacements keep history. The uploader can't verify their own document
  (admins excepted). Onboarding: Not started -> Documents pending -> Under review <-> Clarification required ->
  Approved (OTP verification arrives with the customer portal). Every decision is in `case_events` and the audit log.
- **Project legal and bank details** (admins): legal name, RERA, registered address, signatory, GSTIN, CIN (optional);
  bank account number encrypted (Fernet), shown masked, reveal logged. `GET /api/projects/{id}/doc-readiness` lists
  what's missing; document generation will call `services/doc_readiness.require_ready`.
- Note: PostgreSQL can't remove enum values, so downgrading leaves the added `user_role` values in place (unused).

## Channel partners

- **Channel partners** (left menu): name, company name, contact (mobile, email) and RERA number. Everyone in sales
  can add partners; managers and admins edit or mark them inactive. Mobile and RERA numbers are unique (database
  indexes); RERA numbers are stored in capitals.
- A lead whose source is **Channel partner** can name the partner who brought it (only with that source; switching
  the lead to another source clears it). A booking takes the partner from its lead.
- Each partner's page has two sub-tabs: **Partner details** and **Customers** (every customer they brought, with
  status, project, owner and, once booked, the booking, unit and price). Executives see only their own customers.
- API: `/api/channel-partners` (list with `q` = name, company or RERA), `/{id}`, `/{id}/customers`.

## Frontend notes

- **Left menu (desktop):** the arrow button beside the logo collapses the menu to icons only (names show on hover and
  stay available to screen readers) and expands it again. The choice is remembered in the browser
  (`localStorage` key `flatons.sidebar.collapsed`); when collapsed the page content may grow a little wider. On short
  screens the menu scrolls inside the dark panel. Phones use the bottom bar instead.


- Design tokens (forest green, gold, paper, ink) live in `frontend/src/index.css` under `@theme`.
  Tailwind v4 reads them from CSS, so there is no `tailwind.config.ts`; use them as `bg-forest-900`,
  `text-gold-500`, etc.
- All API calls go through `src/lib/api.ts`. It sends cookies, renews an expired session once
  automatically, and turns API errors into readable messages (`errorMessage()`).
- Pages other than sign-in, the dashboard and "not found" load on first visit (`lazy()` in
  `src/App.tsx`), which keeps the first download small on phones.
- Navigation items and which roles see them are defined in `src/lib/nav.ts`. Pages restricted to
  certain roles are wrapped in `<RequireRole>` in `src/App.tsx`. The API enforces the same rules.

## Environment variables

All configuration is in `backend/.env` (never committed). See `backend/.env.example`
for every variable and its meaning.

## Deployment

The server pulls from GitHub using a read-only deploy key. To deploy the latest `main`:

```bash
sudo -iu crm bash /home/crm/flatons-crm/scripts/deploy.sh
```

This pulls the code, installs backend dependencies, runs migrations, builds the frontend
into `/var/www/flatons-crm`, restarts the services and checks `/api/health`.

Useful commands on the server:

```bash
sudo systemctl status flatons-api flatons-worker flatons-beat
sudo journalctl -u flatons-api -f        # live API logs
sudo nginx -t && sudo systemctl reload nginx
```

### Interest formulae (Interest_formulae.xlsx, Dec 2026)
Per late stage: interest on agreement value = AV due × (highest MCLR + 2%) ÷ 365 × days late; interest on GST = GST due × 18% ÷ 365 × days late;
GST on interest = 18% of (interest on AV + interest on GST), a flat 18% (changed 18 Dec 2026 to match the manual working). Total dues towards interest = the sum of the three.
Interest receipts settle these totals, oldest stage first. Example: 24,75,000 + GST 24,750, 1 day late at 8.85% + 2% → 735.72 + 12.21 + 134.63 = 882.56 (Rs 883).

### Interest starts at the agreement registration (Dec 2026, revised 18 Dec)
No interest until the agreement is registered (Post-sales > Agreement, registration date: the same date demand
letters can first be sent). After that every unpaid stage past its due date carries interest from its due date, or
from the registration date if that is later, so an amount that fell due before the agreement and is still unpaid
carries interest from the registration date. The emailed letter is filled after the stages take the letter's due
date. To see how a demand's interest was worked out, on the server:
`cd /home/crm/flatons-crm/backend && poetry run python -m app.services.interest_check DMD-00058`

### Corrected letters keep their interest; Interest in Centralize (Dec 2026)
A corrected or revised letter no longer moves the due date of stages the customer already had in the letter it
replaces, so interest keeps running from the first due date. Migration 7c2e9d4a1b3f puts back due dates that earlier
corrections moved. An issued demand with no interest says why (not yet due, due before the agreement, paid on time,
waived, interest paid). Centralize has an Interest column (till today, incl. GST on it, less interest paid), also in
its CSV export.

### A sent demand letter updated with today's interest (18 Dec 2026)
The Word/PDF letter is filled on the day it's sent, so section (C) shows only the interest due then (usually 0.00).
Once its due date passes: Demands > Letter > "Update with today's interest" fills a new version as of today (interest
on agreement value, on GST, GST on interest), and "Email to customer" sends that PDF (event demand_interest_update,
template seeded approved by migration 8d3a5e6f2c10). The version first sent stays as it was.

### Interest base rate 8.85% (18 Dec 2026)
The built-in base rate (SBI highest MCLR, as in the manual working) is 8.85% + 2% = 10.85%; migration 9e4b6a7c3d21 sets
it on projects that had no rate or 8.95%. Change it per project in Cost sheet settings › Interest on late payment.

### Interest letters for every customer (21 Dec 2026)
Centralize › Interest letters lists each customer with interest on delayed payment due today and their latest sent
demand; "Update N letter(s)" fills each of those letters again as of today (a new version, source "interest"), with
an option to email them. It runs in the background (Celery task postsales.interest_letters) and notifies whoever
started it. One letter per customer, since the latest letter already carries the earlier dues and all the interest.
From the server: `poetry run python -m app.services.interest_letters` (add `--email` to email them).

### A demand's interest covers only its own stages (21 Dec 2026)
A letter's interest section (C) now covers the same stages as its (A) and (B): every stage up to the demand's last
one. Before, an overdue stage after the demand was also charged in it (DMD-00062: Rs 449.31 too much).

### A demand charges interest only on the slabs it demands (22 Dec 2026)
As in the manager's working: a demand's interest covers only its own slabs (demand_interest.block(..., only=...)),
not other instalments, even if they were paid late or are still unpaid (those carry interest on their own demand).
DMD-00062: 4th + 5th + 6th Slab, Rs 6,01,800, 4 days late → 715.57 (Rs 716). Centralize › Interest letters now
updates every sent demand with interest due on its own slabs. Centralize's Interest column still totals all stages.

### Interest counts from each letter's own due date (22 Dec 2026)
Manager's working (DMD-00057: sent 16 Dec, due 17 Dec, 5 days late on 22 Dec): every slab in a sent letter is due on
that letter's due date, so a revised (part payment) or corrected letter restarts the count. Migration a1f5c3e7b9d2
puts each slab of a sent demand on its live letter's due date. A demand's interest is limited to its own slabs, with
the customer's interest receipts applied oldest slab first across all their slabs.

### Check every demand's interest (22 Dec 2026)
`poetry run python -m app.services.interest_check --all` lists every sent demand with its interest worked out two
ways: the CRM's and straight from the formula (unpaid agreement value x 10.85% + unpaid GST x 18%, / 365 x days since
the letter's due date, + 18% GST on that). MATCH / EXPLAINED (part paid during the delay, interest paid, waiver) /
CHECK. Read-only.

### Interest counts from the due date printed on the sent letter (22 Dec 2026)
The letter says "within N days, i.e. by DD-MM-YYYY (calculated from the demand date)". A letter edited in Word goes
out as it is, with the date it was made, so when sending, the CRM reads that printed date (demand_doc.printed_due)
and makes it the demand's and its slabs' due date. Migration b7d2e4f6a8c1 does the same for demands already sent.

### Days count from the due date printed on the demand letter (23 Dec 2026)
Manager's working: "Please make the following payments within 1 days, i.e. by 15-12-2026" -- interest on a sent
demand counts from that printed date to today (7 days on 22-12-2026), for the demand's own slabs, whatever their
dates in the schedule or the agreement registration date (demand_interest.for_demand). Receipts' "Interest due" and
Centralize's Interest column are the total of the customer's sent demands' own interest.

### A letter's interest covers everything unpaid on it (23 Dec 2026)
Manager's working (Priya Singh, DMD-00047, by 15-12-2026, 7 days): interest on DMD-00047's Rs 4,00,000 and the
Rs 2,65,346 still unpaid from DMD-00046 that its letter carries (GST 4,000 + 2,654): Rs 1,384 + Rs 23. A sent demand's
interest = everything unpaid on its letter (its slabs and earlier dues), from the date printed on it
(demand_interest.for_demand / letter_stages). A customer's total (Centralize, Receipts) counts each unpaid slab once,
from the first letter that asked for it (for_case). Centralize › Interest letters updates every letter with interest.

### Interest counts from the demand date once the due date has passed (24 Dec 2026)
Manager's working: interest is calculated from the date the demand was generated (the "Demand date" on the card, the
day it was sent), but only shows once the letter's due date has passed; nothing on what was paid by the due date
(demand_interest.stage_interest count_from / demand_date).
After a part payment, interest on what is left starts the next day (a part payment made by the due date restarts
the count from the day after it; one made after the due date already did).

### Demand date and part payments (24 Dec 2026)
Manager's working: a sent demand's interest counts from its demand date (the day it was sent) and shows only once its
due date has passed. If it was part paid on or after the demand date, interest on what is left starts the day after
the last such payment (DMD-00057: part paid 16-12, Rs 48,000 left, 22-12 -> 5 days -> Rs 71.34). Payments before the
demand date only reduce what is unpaid. (demand_interest._from_demand_date)

### Interest carried into the next letter (28 Dec 2026)
Manager's working (Harsh, DMD-00063): interest already built up on a letter's unpaid amounts under earlier letters
(including one it replaced) is carried into it, up to its demand date (demand_interest.carried_before), and once its
due date passes, each day adds interest on the unpaid amounts and on the carried interest too, at 10.85%
(4,414.30 + 1 day on 9,89,250 = 294.06 -> 4,708, plus the GST lines). A customer's total is their latest letter's.
Carried interest is worked out day by day from the earlier letter's demand date (once its due date had passed) to
the new letter's: a part payment reduces what is unpaid from that day, and what was built up before it is kept
(DMD-00063 showed Rs 3,980 because the "next day" rule had wiped it).

Carried interest = what the previous letter showed the day before this one (DMD-00058: Rs 24,75,000, 16-12 to 22-12 =
6 days = Rs 4,414.30); a part payment's day isn't charged. After a part payment on anything on a letter, the whole
letter's own interest (and interest on the carried amount) counts from the next day (DMD-00063: from 24-12, so on
25-12: 4,414.30 + 294.06 = 4,708).

### Cancelling a registered agreement (29 Dec 2026)
Agreement tab › "Cancel registered agreement" (once the agreement is registered): total received (confirmed, excluding
interest receipts), less the cancellation charge (Cost sheet settings › "Cancellation charge, registered agreement",
Rs 3,00,000 by default), = refundable amount. "Start cancellation…" opens the Cancellation tab; its settlement step
deducts the charge automatically ("Cancellation charge (registered agreement)"), on top of any other deductions.

### Cancellation: the finance approval is enough (30 Dec 2026)
Manager's instruction: the finance approver checks the settlement and that approves the cancellation; no separate
management approval. Whoever prepared the settlement still can't approve it. Migration c4e8a2b6d1f3 moves settlements
already checked by finance to Approved. Refund: Finance records the account and the payment; the finance approver
verifies the account and reconciles the payment.
