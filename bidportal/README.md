# Bid Portal – Federal Research & Bid Management for VA product buys

(Formerly called fedbid. See "Moving from fedbid" below if you used the old version.)

A local tool for a Service-Disabled Veteran-Owned Small Business (SDVOSB) reselling products to the
Department of Veterans Affairs. It focuses on micro-purchases (under $15,000) and simplified
acquisitions (up to $350,000).

Every morning it:

1. **Searches SAM.gov** for new VA notices. It covers sources sought, combined synopsis/solicitations
   and solicitations, and puts SDVOSB set-asides first.
2. **Filters** the notices by your NAICS codes, Product Service Codes (PSC) and keywords. Only notices
   that pass the filter get their full description fetched, which saves your daily API calls.
3. **Looks up price history on USAspending.gov.** For each notice it finds what the VA paid before for
   the same NAICS and PSC, preferring the same contracting office. It shows who won and an estimated
   unit price.
4. **Analyses sourcing:**
   - finds line items, part numbers, NSNs and brand names;
   - flags nonmanufacturer rule (NMR) issues;
   - ranks distributors (Grainger, McKesson, Ingram Micro and others);
   - drafts the RFQ email to the distributor's government desk.
5. **Writes a briefing** to `briefings/YYYY-MM-DD_briefing.md` and `.html`, and shows it on the
   dashboard.

The dashboard also tracks your pipeline (New → Sourcing → Quoted → Submitted → Won / Lost). It has a
pricing and margin calculator and a place to save supplier quotes.

> Compliance notes are reminders, not legal advice. Always read the solicitation and its clauses.

---

## Moving from fedbid

The app was renamed from fedbid to Bid Portal. Nothing about how it works changed.

1. Extract the new zip. The folder is now `bidportal`.
2. Copy your `.env` file and your `data` folder from the old `fedbid` folder into the new `bidportal`
   folder. Your saved opportunities, quotes and estimates are in `data`.
3. Set up Python in the new folder (step 1 below). The old `.venv` does not move.
4. If you made a Task Scheduler job, point its Program and Start in at the new folder.

Bid Portal keeps using `data/fedbid.db` if that is the file you have, so you don't need to rename it.

## 1. Install (Windows, macOS or Linux)

You need **Python 3.11 or newer** ([python.org/downloads](https://www.python.org/downloads/)). On
Windows, tick **"Add python.exe to PATH"** in the installer.

```bash
cd bidportal
python -m venv .venv
# Windows:      .venv\Scripts\activate
# macOS/Linux:  source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # Windows: copy .env.example .env
```

Open `.env` in a text editor and fill in the **Your company** section. Those details sign your RFQ
emails.

## 2. Try it now with sample data (no SAM.gov key needed)

```bash
python main.py scan --mock --brief    # sample SAM notices + REAL USAspending price history
python main.py serve                  # open http://127.0.0.1:8000
```

The scan modes:

| Mode | SAM.gov | USAspending.gov | Use it when |
|---|---|---|---|
| `scan` (live) | real API, needs `SAM_API_KEY` | real | your key is active |
| `scan --mock` | 9 built-in sample VA notices | real (falls back to samples if unreachable) | waiting for your key |
| `scan --offline` | samples | samples | no internet, or a quick demo |

Sample notices are labelled "sample" everywhere and have IDs that start with `MOCK-`. Once your real
key works, remove them:

```bash
python main.py purge-mock
```

## 3. Get your free SAM.gov API key

1. **Sign in.** Go to [sam.gov](https://sam.gov) and choose **Sign In**. You sign in through
   **Login.gov**; create a Login.gov account first if you don't have one. Use the same account as your
   entity registration.
2. **Open Account Details.** Click your name or profile icon in the top-right corner, then choose
   **Account Details**. It may sit under **Workspace → Profile**.
3. **Generate the key.** Scroll to the **API Key** section, type your SAM.gov password when asked, and
   click **Request API Key** (some versions say **Generate**).
4. **Copy it now.** Copy the key right away; SAM.gov may only show it once. Paste it into `.env`:
   ```
   SAM_API_KEY=your-key-here
   ```
5. **Check it:**
   ```bash
   python main.py quota      # shows "SAM.gov key: set"
   python main.py scan --brief
   ```

**Limits you need to know:**
- **Daily calls.** A personal key with no role in SAM.gov gets about **10 calls a day**. Once your
  entity registration is active and your account has a role on it, the limit is about **1,000 a day**.
  Set `SAM_DAILY_CALL_LIMIT` to match. The tool stops before it goes over, and treats an HTTP 429 from
  SAM.gov as "done for today".
- **Expiry.** Keys expire after **90 days**. Generate a new one in the same place, and SAM.gov emails
  you before it expires.
- **Activation.** A new key can take a little while to start working. Use `--mock` until then.

**How the tool saves calls:**
- **Searches.** One scan usually takes **1 call** for the search (all notice types and up to 1,000
  notices per call). A search is cached in `cache/` for `SAM_SEARCH_CACHE_HOURS`.
- **Descriptions.** In SAM.gov the `description` field is a link, and following it costs a call. The
  tool follows it only for notices that pass your filter, at most `SAM_MAX_DESC_FETCH` per scan, and
  never twice for the same notice.
- **Repeats.** Notices are de-duplicated by `noticeId`. A new notice with an existing
  `solicitationNumber` is treated as an amendment of that solicitation, so it is never processed twice.
- **Attachments.** Downloads are off by default. Set `SAM_DOWNLOAD_ATTACHMENTS=true` to save PDFs and
  Word files to `cache/attachments/` for notices that pass the filter.
- **Your key stays private.** It is removed from logs and error messages and is never written to the
  cache.

**If the search returns nothing or the wrong agency:** the SAM.gov agency filter parameter is
configurable. The default is `SAM_AGENCY_PARAM=organizationName`; try `deptname`. Non-VA notices are
dropped locally anyway, using `SAM_AGENCY_MATCH`.

## 4. Daily use

```bash
python main.py serve            # dashboard + automatic scan every morning at SCHEDULE_TIME
python main.py scan             # scan now (add --days 7 to look back further)
python main.py brief            # rebuild today's briefing
python main.py daily            # scan + brief once, then exit (for cron/Task Scheduler)
python main.py schedule         # no dashboard, just the morning scan
python main.py quota            # SAM.gov calls used today
python main.py estimate 12 --cost 1=4.85 --cost 2=31.20   # price opportunity 12 by the fixed rules
```

On the dashboard, open an opportunity to work it. The page has:
- **Line items** and **compliance flags**.
- **Where to source:** ranked distributors, with drop-ship notes.
- **What the VA paid before:** past VA awards, with links to USAspending.
- **RFQ email:** a **Copy** button copies it to paste into your email.
- **Pricing and margin:** enter the distributor's unit cost, quantity, shipping and markup. You see the
  unit price, quote total, net profit, margin and break-even price as you type, then **Save quote**.
- **Status and notes:** move the opportunity through the pipeline. Each change is logged with the date.

### Estimate: fixed pricing rules

Open an opportunity and click **Estimate**. The line items found in the notice are filled in; check
them against the solicitation's schedule, then type each line's supplier unit cost. The price is
worked out by fixed rules, the same way every time:

1. **Cost** = supplier unit cost × quantity, plus freight, plus any other costs.
   - Freight: a quoted freight total is split across lines by cost. A per-line freight overrides it.
     With neither, freight is `FREIGHT_DEFAULT_PCT` of goods (default 8%), at least
     `FREIGHT_MIN_DOLLARS` ($25), and the page says it is an estimate.
2. **Markup** by product type (`MARKUP_<TYPE>` in `.env`): janitorial 12%, paper and toiletries 12%,
   HVAC filters 18%, electrical and lighting 12%, furniture 12%, general MRO 15%, medical 10%, IT 6%.
3. **Market low.** Type the lowest price you can see for the item (GSA Advantage, Grainger, Amazon
   Business, or a public past award price for the same item) in **Market low / unit**. The target is
   `MARKET_UNDERCUT_PCT` (1%) under it.
   - Micro-purchase (at or under $15,000): the line is priced at the target, even when that is above
     the markup price, so a cheap source keeps the extra margin.
   - Above $15,000 (competitive RFQ): the line is priced at the lower of the markup price and the target.
   - With no market low, the markup price is used and the page reminds you to look one up.
4. **Card fee.** If the bid is at or under the micro-purchase threshold, the price is grossed up by
   `CARD_FEE_PCT` (3%) to cover the government purchase-card fee.
5. **Unit prices round up** to the cent, never down (market-based prices round down, so they stay under).
6. **Verdict.** The floor is `MARGIN_FLOOR_PCT` (8%), or `MARGIN_FLOOR_<TYPE>` for a type (medical
   and IT 5%), weighted by each line's share of the bid, and net profit must be at least
   `MIN_PROFIT_DOLLARS` ($75).
   - **PASS:** clears both.
   - **REVIEW:** misses one, but every line that misses is a `REVIEW_TYPES` type (medical, IT) and
     the bid still makes money. Nothing is blocked; the page says why it was flagged so you decide.
   - **REJECT:** misses one on any other type, or loses money (always). The page shows how much the
     supplier cost must drop, or the lowest bid total that would pass.
   - **INCOMPLETE:** a line has no quantity or no supplier cost.

PASS and REVIEW unlock the **quote sheet** (CSV in CLIN order) and let the opportunity move to
Quoted or Submitted. A REJECT or INCOMPLETE estimate blocks both. Opportunities with no estimate can
still be moved.

Because markup is fixed per type, each type has a set margin, about m(1−fee)/(1+m). With the default
markups every type clears its floor even with the 3% card fee (IT 6% gives about 5.5%). If you lower
a markup below its floor, the Estimate page warns you.

Other warnings: AbilityOne for janitorial and paper items (check the Procurement List first), and
furniture freight (usually over 8%, so get a freight quote).

From the terminal (line numbers are the `#` column):

```bash
python main.py estimate 12                       # show the estimate (created from the notice if new)
python main.py estimate 12 --cost 1=4.85 --qty 1=40 --type 1=janitorial
python main.py estimate 12 --freight 2=18 --freight-total 60   # per-line freight / quoted total (-1 clears)
python main.py estimate 12 --market 1=14.99       # market low per unit for line 1 (1= clears it)
python main.py estimate 12 --csv quote.csv       # writes the quote sheet if the verdict is PASS or REVIEW
```

The command exits 0 on PASS, 4 on REVIEW and 3 on REJECT or INCOMPLETE, so scripts can tell.

The API docs are at `http://127.0.0.1:8000/docs`. Every page action also has a JSON endpoint under
`/api`.

### Service estimate: labor, subs, materials, equipment

For janitorial, grounds, roofing, repairs and other jobs where you supply the work rather than a
product, open the opportunity and choose **Service estimate**. The button that fits the notice
(by its PSC, or NAICS when there is no PSC) comes first.

1. **Contract:** work type (services, specialty trade construction, general construction), wage
   determination (SCA, Davis-Bacon or none), option years, escalation, set-aside, and an optional
   **price to beat** (the incumbent's last annual award from the USAspending history on the page).
2. **Cost lines** (base year):
   - **Labor:** hours per year, wage and fringe (SCA: health & welfare) per hour. Take both from the
     wage determination attached to the solicitation. One full-time person is about 2,080 hours.
   - **Subcontractor quote**, **Materials / supplies**, **Equipment / rental**, **Other direct cost:**
     the base-year amount. Tick **SDVOSB sub** when the sub is also an SDVOSB (similarly situated).

The fixed rules:

| Step | Rule (defaults, all in `.env`) |
|---|---|
| Labor cost / hour | wage × (1 + 6% paid leave, SCA only) × (1 + 15% payroll burden) + fringe × (1 + leave) |
| Overhead | 15% of labor |
| Subs, materials, equipment, other | at cost |
| G&A | 8% of everything above |
| Profit | 12% of total cost, so the margin is about 10.7% |
| Bond | construction with a contract total (all years) of $150,000 or more adds a 2.5% bond premium, priced so the margin stays the same |
| Option years | each year is the base year plus 3% compounding |
| Price to beat | if `MARKET_UNDERCUT_PCT` (1%) under it is below the rules price, the bid is priced there instead |

Verdicts:
- **PASS:** profit is at least 10% of the contract and at least `MIN_PROFIT_DOLLARS`.
- **REVIEW:** under that floor but still profitable (usually when pricing to beat an incumbent). The
  page shows the base-year price that would pass.
- **REJECT:** the bid loses money, or on a set-aside the subs that are not SDVOSBs get more than the
  limit on subcontracting (services 50%, specialty trade 75%, general construction 85%, materials and
  equipment left out, 13 CFR 125.6). Off a set-aside, the limit is only a warning.
- **INCOMPLETE:** a labor line is missing hours, wage or fringe (fringe is optional when the wage rule
  is none), another line has no amount, or there is no cost at all.

Warnings cover the SCA ($2,500) and Davis-Bacon ($2,000) micro-purchase limits, an SCA line with 0
health & welfare, services over $2,500 with no wage determination, bonds (Miller Act, the SBA Surety
Bond Guarantee program) and payment protection on construction over $35,000.

No wage rates are built in: they change by county and by revision, so always use the determination
in the solicitation.

The opportunity's status gate uses the estimate you saved last, product or service. If you opened the
service page on a product buy by mistake, use **Delete service estimate** so it doesn't block the
move to Quoted.

From the terminal:

```bash
python main.py service-estimate 12                                 # show it (created if new)
python main.py service-estimate 12 --work-type services --wage-rule SCA --set-aside yes --options 4
python main.py service-estimate 12 --hours 1=2080 --wage 1=15.40 --fringe 1=5.36 --amount 2=1200
python main.py service-estimate 12 --add "subcontractor:Floor stripping (ABC Co)" --amount 3=4500 --ss 3=no
python main.py service-estimate 12 --beat 98000                    # price to beat (0 clears it)
python main.py service-estimate 12 --csv service_quote.csv         # only on PASS or REVIEW
```

Same exit codes as `estimate`: 0 PASS, 4 REVIEW, 3 REJECT or INCOMPLETE.

### Run the morning scan without leaving the dashboard open

The `serve` command schedules the scan itself. If your computer sleeps or the dashboard isn't running,
use the operating system instead.

**Windows Task Scheduler**
1. Open **Task Scheduler** and choose **Create Basic Task**. Name it "Bid Portal daily".
2. Set the trigger to **Daily**, at **6:30 AM**.
3. For the action, choose **Start a program**:
   - Program: `C:\path\to\bidportal\.venv\Scripts\python.exe`
   - Arguments: `main.py daily`
   - Start in: `C:\path\to\bidportal`
4. In the task's **Properties**, tick **Run task as soon as possible after a scheduled start is
   missed**.

**macOS / Linux (cron)**: run `crontab -e` and add:
```
30 6 * * 1-5 cd /path/to/bidportal && .venv/bin/python main.py daily >> data/daily.log 2>&1
```

If you use the operating system's scheduler, set `SCHEDULER_ENABLED=false` in `.env` so the dashboard
doesn't scan a second time.

## 5. Settings worth tuning (`.env`)

| Setting | What it does |
|---|---|
| `NAICS_CODES`, `PSC_PREFIXES`, `KEYWORDS` | What counts as a match. Leave blank for the built-in VA product lists (MRO, janitorial, HVAC filters, medical/surgical, IT). |
| `EXCLUDE_KEYWORDS` | Titles to drop: construction, A-E, elevator maintenance, leases and so on. |
| `MIN_RELEVANCE_SCORE` | Raise it for fewer, better matches. SDVOSB set-asides score highest. |
| `SAM_SET_ASIDES` | For example `SDVOSBC,SDVOSBS` to search only those. Each code costs a call per scan. |
| `DEFAULT_MARKUP_PCT`, `DEFAULT_CARD_FEE_PCT` | Calculator defaults. 12–25% is typical on micro-purchases. |
| `MARKUP_<TYPE>`, `MARGIN_FLOOR_PCT`, `MARGIN_FLOOR_<TYPE>`, `MIN_PROFIT_DOLLARS` | Estimator rules: markup per product type, and the floor a bid must clear. |
| `MARKET_UNDERCUT_PCT`, `REVIEW_TYPES` | Quote this % under the market low; types flagged REVIEW instead of rejected. |
| `FREIGHT_DEFAULT_PCT`, `FREIGHT_MIN_DOLLARS`, `CARD_FEE_PCT` | Estimator freight when none is quoted, and the purchase-card fee. |
| `SERVICE_PAYROLL_BURDEN_PCT`, `SERVICE_PAID_LEAVE_PCT`, `SERVICE_OVERHEAD_PCT`, `SERVICE_GA_PCT`, `SERVICE_PROFIT_PCT` | Service estimator cost and profit rates. Set burden and overhead from your real costs once you have payroll. |
| `SERVICE_MARGIN_FLOOR_PCT`, `SERVICE_ESCALATION_PCT` | Service floor (REVIEW under it) and the option-year increase. |
| `BOND_RATE_PCT`, `BOND_THRESHOLD` | Bond premium your surety quotes, and the construction size that needs bonds. |
| `MICRO_PURCHASE_THRESHOLD`, `SIMPLIFIED_ACQUISITION_THRESHOLD` | $15,000 and $350,000 (FAR thresholds effective Oct 1, 2025). |
| `SCHEDULE_TIME`, `TIMEZONE` | When the morning scan runs. |

## 6. How the analysis works

**Price history.**
- **The search.** USAspending is queried for VA contract awards in the last `USASPENDING_YEARS`. It
  tries NAICS + PSC first, then the PSC alone, then the NAICS alone.
- **Ranking.** Awards from the same contracting office come first (matched on the Award ID prefix,
  e.g. `36C257` = VISN 17), then awards performed in the same state.
- **Unit prices** are estimated only when the award description states a quantity.
- **Politeness.** Requests are spaced at least 1.5 s apart, retried with exponential backoff, and
  cached for a day.

**Nonmanufacturer rule (13 CFR 121.406).** On a small-business or SDVOSB set-aside for supplies, a
reseller must normally supply a product made by a small business in the U.S.
- **Large brand named:** the tool flags brand names from large manufacturers (3M, Kimberly-Clark,
  Medline, Dell, HP and others). When it does, look for a small-business "equal" or an SBA class
  waiver. A "brand name only" requirement may need an individual waiver from the contracting officer.
- **Small-business set-asides:** these are exempt from the rule between the micro-purchase and
  simplified acquisition thresholds.
- **SDVOSB and other socioeconomic set-asides:** the exemption does not apply to these, so the
  brief flags it.

**Distributor ranking.**
- **How it decides:** by product category, by keywords (for example "filter" or "glove"), and by
  which distributors carry the named brands.
- **Industrial/MRO:** Grainger Government, Fastenal, McMaster-Carr, MSC Industrial, HD Supply.
- **Medical:** McKesson, Medline, Henry Schein, Owens & Minor, Cardinal Health.
- **IT:** Ingram Micro Public Sector, TD SYNNEX Public Sector, D&H.

## 7. Project layout

```
main.py                     CLI (scan, brief, serve, daily, schedule, estimate, service-estimate, init-db, quota, purge-mock)
app/config.py               settings from .env (Pydantic)
app/schemas.py              Pydantic models for every record and API payload
app/db.py                   SQLite connection + numbered migrations (STRICT tables)
app/repository.py           all SQL
app/clients/sam_client.py   SAM.gov Opportunities v2: quota, cache, dedup, descriptions, attachments
app/clients/usaspending_client.py  award history with rate limit + backoff
app/clients/mock_data.py    sample notices and award history for --mock/--offline
app/services/filters.py     NAICS/PSC/keyword relevance scoring
app/services/sourcing_engine.py    line items, NMR flags, distributor ranking
app/services/pricing.py     margin calculator
app/services/estimator.py   fixed-rule estimator: markups, freight, card fee, margin floor, quote sheet
app/services/service_estimator.py  service/construction estimator: labor, overhead, G&A, bonds, option years
app/services/scanner.py     the scan pipeline
app/services/daily_brief.py Markdown/HTML briefing + RFQ email
app/services/scheduler.py   APScheduler morning job
app/web/                    FastAPI app, Jinja2/HTMX templates, CSS
tests/                      pytest suite (no network needed)
```

Data lives in `data/bidportal.db` (or `data/fedbid.db` from older installs), `cache/` and `briefings/`, all ignored by git. Run the tests with:

```bash
python -m pytest -q
```

## Sources

- SAM.gov Get Opportunities Public API: https://open.gsa.gov/api/get-opportunities-public-api/
- USAspending API, spending_by_award: https://api.usaspending.gov/docs/endpoints
- 13 CFR 121.406 (nonmanufacturer rule): https://www.ecfr.gov/current/title-13/chapter-I/part-121/subpart-A/subject-group-ECFR3d7e6ebb84e4d0c/section-121.406
- FAR threshold inflation adjustment (2025): https://www.federalregister.gov/documents/2025/08/27/2025-16412/federal-acquisition-regulation-inflation-adjustment-of-acquisition-related-thresholds
