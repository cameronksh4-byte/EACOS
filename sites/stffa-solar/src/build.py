#!/usr/bin/env python3
"""Build the South Texas Field & Facility Assurance solar help site into ../public.

Edit CONFIG below (domain, phone, email, partner) and run:
    python3 sites/stffa-solar/src/build.py
Deploy the generated `public/` folder (Netlify: base dir = sites/stffa-solar,
publish dir = public, no build command needed).
"""
import html
import json
import pathlib
import shutil

CONFIG = {
    "domain": "https://solar.stxfieldassurance.com",  # subdomain of the company site; the main site is stxfieldassurance.com
    "phone_display": "(956) 000-0000",               # placeholder: Google Voice number
    "phone_e164": "+19560000000",
    "email": "info@stxfieldassurance.com",            # placeholder until the mailbox exists
    # Fill these two only after a licensed partner signs. While empty, the site
    # never names a contractor or a license number.
    "partner_name": "",
    "partner_tecl": "",
}

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "public"
SRC = pathlib.Path(__file__).resolve().parent

CITIES = ["McAllen", "Edinburg", "Pharr", "Mission", "Weslaco", "Mercedes", "Harlingen",
          "San Benito", "Brownsville", "Rio Grande City", "Raymondville", "Port Isabel"]

def licensed_line(lang):
    p, n = CONFIG["partner_name"], CONFIG["partner_tecl"]
    if p and n:
        return (f"Electrical repairs are performed by {p}, Texas Electrical Contractor License #{n}." if lang == "en"
                else f"Las reparaciones eléctricas las realiza {p}, Licencia de Contratista Eléctrico de Texas #{n}.")
    return ("If your system needs electrical repair, a Texas-licensed electrical contractor does the work and we coordinate it." if lang == "en"
            else "Si su sistema necesita reparación eléctrica, un contratista eléctrico con licencia de Texas hace el trabajo y nosotros lo coordinamos.")

NAV = {
    "en": [("/", "Home"), ("/solar-health-check/", "Health Check"), ("/solar-company-out-of-business/", "Installer gone?"),
           ("/guides/", "Help guides"), ("/contact/", "Contact"), ("/es/", "Español")],
    "es": [("/es/", "Inicio"), ("/es/paneles-solares-no-funcionan/", "Revisión solar"), ("/es/compania-solar-cerro/", "¿Su compañía cerró?"),
           ("/es/contacto/", "Contacto"), ("/", "English")],
}

def schema():
    data = {
        "@context": "https://schema.org",
        "@type": "LocalBusiness",
        "name": "South Texas Field & Facility Assurance",
        "url": CONFIG["domain"] + "/",
        "telephone": CONFIG["phone_e164"],
        "email": CONFIG["email"],
        "description": "Veteran-owned help for Rio Grande Valley homeowners whose solar installer went out of business: production checks, monitoring app recovery and manufacturer warranty help, in English and Spanish.",
        "address": {"@type": "PostalAddress", "addressLocality": "Pharr", "addressRegion": "TX", "postalCode": "78577", "addressCountry": "US"},
        "areaServed": [{"@type": "City", "name": c + ", TX"} for c in CITIES],
        "knowsLanguage": ["en", "es"],
        "makesOffer": [
            {"@type": "Offer", "price": "169", "priceCurrency": "USD", "itemOffered": {"@type": "Service", "name": "Solar Health Check"}},
            {"@type": "Offer", "price": "12", "priceCurrency": "USD", "itemOffered": {"@type": "Service", "name": "Solar monitoring plan (monthly)"}},
            {"@type": "Offer", "price": "200", "priceCurrency": "USD", "itemOffered": {"@type": "Service", "name": "Solar warranty and records help"}},
        ],
    }
    return '<script type="application/ld+json">' + json.dumps(data, ensure_ascii=False).replace("<", "\\u003c") + "</script>"

def faq_schema(faqs):
    data = {"@context": "https://schema.org", "@type": "FAQPage",
            "mainEntity": [{"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in faqs]}
    return '<script type="application/ld+json">' + json.dumps(data, ensure_ascii=False).replace("<", "\\u003c") + "</script>"

def page(path, lang, title, description, body, alt=None, faqs=None, h1=None):
    url = CONFIG["domain"] + path
    alt_links = ""
    if alt:
        other = "es" if lang == "en" else "en"
        alt_links = (f'<link rel="alternate" hreflang="{lang}" href="{url}">'
                     f'<link rel="alternate" hreflang="{other}" href="{CONFIG["domain"] + alt}">')
        if lang == "en":
            alt_links += f'<link rel="alternate" hreflang="x-default" href="{url}">'
    nav = "".join(f'<a href="{h}"{" aria-current=\"page\"" if h == path else ""}>{html.escape(t)}</a>' for h, t in NAV[lang])
    call = "Call or text" if lang == "en" else "Llame o mande texto"
    foot = FOOT[lang]
    return f"""<!doctype html>
<html lang="{lang}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)}</title>
<meta name="description" content="{html.escape(description)}">
<link rel="canonical" href="{url}">
{alt_links}
<meta property="og:title" content="{html.escape(title)}">
<meta property="og:description" content="{html.escape(description)}">
<meta property="og:type" content="website">
<meta property="og:url" content="{url}">
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Archivo:wght@600;800&family=Source+Sans+3:wght@400;600&family=IBM+Plex+Mono:wght@500&display=swap">
<link rel="stylesheet" href="/assets/site.css">
{schema()}
{faq_schema(faqs) if faqs else ""}
</head>
<body>
<header class="top"><div class="wrap bar">
<a class="brand" href="{"/" if lang == "en" else "/es/"}">South Texas Field & Facility Assurance<small>{"Veteran-owned · Pharr, Texas" if lang == "en" else "De un veterano · Pharr, Texas"}</small></a>
<a class="callbtn" href="tel:{CONFIG["phone_e164"]}">{call}: {CONFIG["phone_display"]}</a>
</div><nav class="wrap nav" aria-label="Main">{nav}</nav></header>
<main class="wrap">
{f"<h1>{html.escape(h1)}</h1>" if h1 else ""}
{body}
</main>
<footer><div class="wrap">{foot}<p class="small">{html.escape(licensed_line(lang))}</p>
<p class="small">{"Serving" if lang == "en" else "Atendemos"}: {", ".join(CITIES)}. <a href="/privacy/">{"Privacy" if lang == "en" else "Privacidad"}</a></p>
<p class="small">{CONFIG["phone_display"]} · {CONFIG["email"]}</p></div></footer>
</body></html>
"""

FOOT = {
    "en": "<p>We don't sell new solar systems or negotiate loans. For a solar loan or lease dispute, Texas RioGrande Legal Aid or a consumer attorney can advise you. You can file a solar complaint with the Texas Department of Licensing and Regulation (tdlr.texas.gov) or the Texas Attorney General.</p>",
    "es": "<p>No vendemos sistemas solares nuevos ni negociamos préstamos. Para disputas de préstamos o arrendamientos solares, Texas RioGrande Legal Aid o un abogado del consumidor puede orientarle. Puede presentar una queja solar ante el Departamento de Licencias y Regulación de Texas (tdlr.texas.gov) o la Procuraduría General de Texas.</p>",
}

def cta(lang, text=None):
    if lang == "en":
        t = text or "Not sure where to start? Text us a photo of your inverter or monitoring app. We'll tell you what we see, free."
        return f'<aside class="cta"><p>{t}</p><p><a class="btn primary" href="sms:{CONFIG["phone_e164"]}">Text {CONFIG["phone_display"]}</a> <a class="btn" href="/contact/">Send a message</a></p></aside>'
    t = text or "¿No sabe por dónde empezar? Mándenos una foto de su inversor o de su app de monitoreo. Le decimos lo que vemos, gratis."
    return f'<aside class="cta"><p>{t}</p><p><a class="btn primary" href="sms:{CONFIG["phone_e164"]}">Texto al {CONFIG["phone_display"]}</a> <a class="btn" href="/es/contacto/">Enviar mensaje</a></p></aside>'

def faq_html(faqs):
    return '<section class="faq"><h2>Questions</h2>' + "".join(
        f"<details><summary>{html.escape(q)}</summary><p>{html.escape(a)}</p></details>" for q, a in faqs) + "</section>"

def faq_html_es(faqs):
    return '<section class="faq"><h2>Preguntas</h2>' + "".join(
        f"<details><summary>{html.escape(q)}</summary><p>{html.escape(a)}</p></details>" for q, a in faqs) + "</section>"

PAGES = []

def add(path, lang, title, desc, body, alt=None, faqs=None, h1=None):
    PAGES.append((path, lang, title, desc, body, alt, faqs, h1))

# ---------------------------------------------------------------- Home (EN)
add("/", "en", "South Texas Field & Facility Assurance | Help when your solar company is gone",
    "Veteran-owned help for Rio Grande Valley homeowners whose solar installer went out of business. Production checks, monitoring app recovery and warranty help. English and Spanish.",
    f"""<section class="hero"><div>
<p class="eyebrow">McAllen · Edinburg · Pharr · Mission · Weslaco · Harlingen · Brownsville</p>
<h1>Solar company gone? Your system isn't orphaned.</h1>
<p class="lede">If the company that installed your panels went out of business, we help you find out whether your system is still producing, get back into your monitoring app, and file the manufacturer warranty claims you're still owed.</p>
<p><a class="btn primary" href="sms:{CONFIG["phone_e164"]}">Text us a photo of your inverter</a> <a class="btn" href="/solar-health-check/">See the Health Check</a></p>
</div>
<div class="display" aria-label="Example monitoring readout">
<div class="row"><span>SYSTEM</span><span>7.2 kW</span></div>
<div class="row"><span>EXPECTED · NOV</span><span>~720 kWh</span></div>
<div class="row"><span>ACTUAL · NOV</span><span class="warn">311 kWh</span></div>
<div class="row"><span>MICROINVERTERS</span><span class="warn">6 of 20 not reporting</span></div>
<div class="row"><span>INSTALLER</span><span class="warn">OUT OF BUSINESS</span></div>
<p class="cap">Example readout, not a real customer.</p></div></section>

<section><h2>What we do</h2>
<div class="cards3">
<a class="card" href="/solar-health-check/"><h3>Solar Health Check</h3><p>Actual vs. expected production for your roof, a ground or drone inspection, and a written report: fix it, watch it, or not worth it.</p><p class="price">$169, credited toward any repair</p></a>
<a class="card" href="/solar-monitoring-help/"><h3>Monitoring app recovery</h3><p>Back into Enphase, SolarEdge or Tesla monitoring, with alerts when production drops.</p><p class="price">Optional plan: $12/month</p></a>
<a class="card" href="/solar-warranty-help/"><h3>Warranty and records help</h3><p>Manufacturer warranties usually outlive the installer. We gather the paperwork and file the claim with you.</p><p class="price">$200, or included with a Health Check</p></a>
</div>
<p class="note">{html.escape(licensed_line("en"))}</p></section>

<section><h2>Find your situation</h2><ul class="links">
<li><a href="/solar-company-out-of-business/">My solar company went out of business. What now?</a></li>
<li><a href="/sunnova-customers/">Sunnova customers in the Rio Grande Valley</a></li>
<li><a href="/sunpower-customers/">SunPower customers in the Rio Grande Valley</a></li>
<li><a href="/enphase-not-reporting/">Enphase microinverters not reporting</a></li>
<li><a href="/solaredge-inverter-error/">SolarEdge inverter showing an error</a></li>
<li><a href="/es/paneles-solares-no-funcionan/">Mis paneles solares no funcionan (en español)</a></li>
</ul></section>

<section><h2>How we work</h2><ul class="promise">
<li><b>Honest answers.</b> If a system isn't worth fixing, we tell you.</li>
<li><b>No deposit for a check.</b> You pay after you get your report.</li>
<li><b>Published prices.</b> No door-to-door sales pitch.</li>
<li><b>Veteran-owned and local.</b> Founded by a Marine Corps veteran and former solar installer and foreman, based in Pharr.</li>
</ul></section>
{cta("en")}""", alt="/es/")

# ---------------------------------------------------------------- Out of business (EN)
OOB_FAQ = [
    ("Who services my solar panels if the company went out of business?",
     "If you own the system (paid cash or with a loan), you can hire any qualified company, and the panel and inverter manufacturers' warranties usually still apply. If the system is leased or under a power purchase agreement, the company that owns the lease or a successor servicer is usually responsible for repairs; check your latest bill or statement for who that is now."),
    ("Do my solar warranties still count if the installer is bankrupt?",
     "The installer's workmanship warranty usually ends with the installer. Manufacturer warranties on panels, microinverters, inverters and optimizers come from the manufacturer and often still apply. You need serial numbers and proof of installation to claim them."),
    ("Should I stop paying my solar loan?",
     "Don't stop payments without legal advice. Your loan is usually with a separate lender, not the installer. Texas RioGrande Legal Aid or a consumer attorney can advise you on your contract."),
    ("Can I file a complaint?",
     "Yes. You can file a complaint about a solar company with the Texas Department of Licensing and Regulation and with the Texas Attorney General's consumer protection division."),
]
add("/solar-company-out-of-business/", "en", "Solar company went out of business? What to do (Rio Grande Valley)",
    "Your solar installer went out of business. Step-by-step help for McAllen, Edinburg, Brownsville and Valley homeowners: who owns the system, warranties, monitoring and repairs.",
    f"""<p class="lede">Sunnova, SunPower, PosiGen, Freedom Forever and several local installers have gone bankrupt or closed since 2024. If yours was one of them, your system still has value and you still have options. Here is what to do, in order.</p>
<ol class="steps">
<li><h3>Find your paperwork</h3><p>Your contract, any loan or lease documents, the city permit, the utility interconnection agreement, and the serial numbers on your inverter or monitoring app. Take photos of the labels on your inverter and meter.</p></li>
<li><h3>Figure out who owns the system</h3><p>If you paid cash or have a solar loan, you own it. If you pay a monthly lease or power purchase agreement (PPA), a finance company owns it and is usually responsible for repairs. Check your most recent statement for who services the contract now.</p></li>
<li><h3>Check whether it's producing</h3><p>Look at your monitoring app and your electric bill. If the app stopped working, that doesn't always mean the panels stopped. See <a href="/solar-monitoring-help/">monitoring app help</a>. You can also use our <a href="/solar-health-check/">production self-check</a>.</p></li>
<li><h3>Use the manufacturer warranties</h3><p>Panels, microinverters, inverters and optimizers usually carry warranties from the manufacturer, not the installer. Those often survive the installer's bankruptcy. See <a href="/solar-warranty-help/">warranty help</a>.</p></li>
<li><h3>Get electrical problems fixed by a licensed contractor</h3><p>In Texas, repairs and maintenance on solar electrical equipment must be done by a TDLR-licensed electrical contractor. {html.escape(licensed_line("en"))}</p></li>
<li><h3>Protect yourself</h3><p>Don't stop loan payments without legal advice. Be careful with door-to-door offers to "take over" your system. You can file complaints with TDLR and the Texas Attorney General.</p></li>
</ol>
<h2>Brand pages</h2><ul class="links">
<li><a href="/sunnova-customers/">Sunnova customers</a></li><li><a href="/sunpower-customers/">SunPower customers</a></li>
<li>PosiGen and Freedom Forever customers: the steps above apply. Start with step 2, because many of these systems are leases.</li></ul>
{faq_html(OOB_FAQ)}
{cta("en")}""", alt="/es/compania-solar-cerro/", faqs=OOB_FAQ, h1="My solar company went out of business. What now?")

# ---------------------------------------------------------------- Sunnova
SUN_FAQ = [
    ("Who do I call about my Sunnova system now?",
     "Check your most recent statement, email or the account portal for the company servicing your contract now. If your system is a lease or PPA, that servicer is usually responsible for repairs. If you bought the system, you can hire any qualified company."),
    ("Is my Sunnova system still under warranty?",
     "Manufacturer warranties on your panels and inverters come from the equipment makers and often still apply. We can look up your equipment by serial number."),
]
add("/sunnova-customers/", "en", "Sunnova customers in McAllen and the Rio Grande Valley: what to do now",
    "Sunnova filed for Chapter 11 bankruptcy in June 2025. Help for Rio Grande Valley Sunnova customers: who services your system, warranties, monitoring and repairs.",
    f"""<p class="lede">Sunnova filed for Chapter 11 bankruptcy in June 2025. Many Valley homeowners have Sunnova leases, power purchase agreements or loans and aren't sure who to call when something stops working.</p>
<h2>What to do</h2><ol class="steps">
<li><h3>Find out who services your contract today</h3><p>Look at your latest statement, emails and the account portal. If you have a lease or PPA, the company now servicing it is usually responsible for repairs.</p></li>
<li><h3>Check production</h3><p>Compare your monitoring app and your electric bills with our <a href="/solar-health-check/">self-check</a>. A sudden drop usually points to a specific problem we can identify.</p></li>
<li><h3>Write it down</h3><p>Keep dated photos of the app, inverter and bills. If the servicer doesn't respond, that record helps with a complaint or legal advice.</p></li>
<li><h3>If you own the system</h3><p>You can hire any qualified company. Manufacturer warranties often still apply. {html.escape(licensed_line("en"))}</p></li>
</ol>
{faq_html(SUN_FAQ)}{cta("en")}""", faqs=SUN_FAQ, h1="Sunnova customers in the Rio Grande Valley")

# ---------------------------------------------------------------- SunPower
SP_FAQ = [
    ("My SunPower monitoring stopped working. Are my panels dead?",
     "Not necessarily. Monitoring depends on a small communication device and your internet. Your electric bill shows whether the system is still sending power. We can help you check."),
    ("Who fixes SunPower systems now?",
     "If you own the system, any qualified licensed electrical contractor can work on it, and panel warranties come from the manufacturer. If you lease, check your statement for who services the lease now."),
]
add("/sunpower-customers/", "en", "SunPower customers in McAllen and the Rio Grande Valley: what to do now",
    "SunPower filed for Chapter 11 bankruptcy in August 2024. Help for Valley SunPower owners: monitoring, warranties, production checks and repairs.",
    f"""<p class="lede">SunPower filed for Chapter 11 bankruptcy in August 2024 and sold off parts of its business. If you have a SunPower system in the Valley, your panels may be fine even if your monitoring or support disappeared.</p>
<h2>What to do</h2><ol class="steps">
<li><h3>Check your bill, not just the app</h3><p>If your electric bill still shows solar credits or lower usage, the system is producing. Compare it with our <a href="/solar-health-check/">self-check</a>.</p></li>
<li><h3>Collect your serial numbers</h3><p>Panel and inverter serial numbers let us check manufacturer warranties.</p></li>
<li><h3>Get monitoring back</h3><p>See <a href="/solar-monitoring-help/">monitoring app help</a>.</p></li>
<li><h3>Repairs</h3><p>{html.escape(licensed_line("en"))}</p></li>
</ol>{faq_html(SP_FAQ)}{cta("en")}""", faqs=SP_FAQ, h1="SunPower customers in the Rio Grande Valley")

# ---------------------------------------------------------------- Enphase
EN_FAQ = [
    ("Why does my Enphase app say microinverters are not reporting?",
     "If every microinverter stopped reporting at once, the usual cause is the gateway (Envoy or IQ Gateway) losing its internet connection, often after a new router or Wi-Fi password. If only some stopped, those microinverters or their wiring may have a problem that needs a licensed electrician to diagnose and replace."),
    ("Are Enphase microinverters under warranty?",
     "Many Enphase microinverters carry a long manufacturer warranty. We can check yours by serial number and file the claim with you."),
]
add("/enphase-not-reporting/", "en", "Enphase microinverters not reporting? What it means (McAllen, RGV)",
    "Enphase app showing microinverters not reporting or the Envoy / IQ Gateway offline? What it usually means, what you can safely check, and when you need a licensed electrician.",
    f"""<p class="lede">"Not reporting" in the Enphase app means the system isn't hearing from some or all of your microinverters. Sometimes the panels are still producing and only the communication is broken.</p>
<h2>What you can safely check</h2><ol class="steps">
<li><h3>All of them or some of them?</h3><p>All microinverters not reporting usually means the gateway (Envoy or IQ Gateway) is offline. A few not reporting usually means those units or their connections have a problem.</p></li>
<li><h3>Did your internet change?</h3><p>A new router, new provider or new Wi-Fi password disconnects the gateway. Reconnecting it to Wi-Fi is often all it takes, and we can help.</p></li>
<li><h3>Check your bill</h3><p>If your electric bill still shows solar production, the panels are working and the problem is monitoring.</p></li>
<li><h3>Check the solar breaker</h3><p>In your main electrical panel, the breaker labeled solar or PV should be ON. Don't open any panel covers or touch wiring.</p></li>
</ol>
<h2>When it needs a licensed electrician</h2><p>Replacing a microinverter, fixing roof wiring or connectors, or anything inside an electrical panel is licensed electrical work in Texas. {html.escape(licensed_line("en"))} If the units are under the Enphase warranty, we gather the serial numbers and help file the claim.</p>
{faq_html(EN_FAQ)}{cta("en", "Text us a screenshot of your Enphase app. We'll tell you whether it looks like a communication problem or a hardware problem.")}""", faqs=EN_FAQ, h1="Enphase microinverters not reporting")

# ---------------------------------------------------------------- SolarEdge
SE_FAQ = [
    ("What should I do when my SolarEdge inverter shows an error?",
     "Write down or photograph the exact error code and the lights on the inverter, check that the solar breaker in your main panel is on, and check your monitoring app. Don't open the inverter. Send us the photo and we'll tell you what it likely means."),
    ("Is my SolarEdge inverter under warranty?",
     "SolarEdge inverters and power optimizers carry manufacturer warranties. We can check yours by serial number and help file the claim."),
]
add("/solaredge-inverter-error/", "en", "SolarEdge inverter error code? What to do (McAllen, RGV)",
    "SolarEdge inverter showing an error code or a red light? What it usually means, what Valley homeowners can safely check, and how to get it diagnosed and fixed.",
    f"""<p class="lede">A SolarEdge inverter shows problems with lights, a code on its screen or a message in the app. The code tells a technician where to look, so the first step is to record it exactly.</p>
<h2>What you can safely do</h2><ol class="steps">
<li><h3>Photograph the inverter</h3><p>Take a clear photo of the screen or lights and the label with the serial number.</p></li>
<li><h3>Check the app and your bill</h3><p>Note when production stopped or dropped.</p></li>
<li><h3>Check the solar breaker</h3><p>The breaker labeled solar or PV in your main panel should be ON. Don't open the inverter or any panel cover.</p></li>
<li><h3>Send us the photo</h3><p>We'll tell you what the code usually means and whether it's likely covered by the manufacturer warranty.</p></li>
</ol>
<h2>Repairs</h2><p>Inverter and optimizer replacement is licensed electrical work in Texas. {html.escape(licensed_line("en"))}</p>
{faq_html(SE_FAQ)}{cta("en", "Text us a photo of your SolarEdge inverter screen.")}""", faqs=SE_FAQ, h1="SolarEdge inverter showing an error")

# ---------------------------------------------------------------- Health check
HC_FAQ = [
    ("How do I know if my solar panels are not working?",
     "Compare what your system produced with what it should produce. Your monitoring app or electric bill shows production; our self-check on this page gives a rough expected range for your system size."),
    ("What does the Solar Health Check include?",
     "We review your monitoring data and electric bills, compare production with what your roof should make, inspect from the ground or by drone, and give you a written report with a plain recommendation."),
]
add("/solar-health-check/", "en", "Solar Health Check in McAllen and the RGV | Solar panels not working?",
    "Solar panels not producing? Our $169 Solar Health Check compares actual vs. expected production, inspects your system and gives you a written report. Rio Grande Valley.",
    f"""<p class="lede">Most solar problems show up first as lower production. The Health Check tells you how much you're losing and why, before you spend money on repairs.</p>
<div class="cards3">
<div class="card"><h3>What we review</h3><p>Monitoring data, 12 months of electric bills, system size and layout, equipment and serial numbers.</p></div>
<div class="card"><h3>What we inspect</h3><p>Visual inspection from the ground or by drone: shading, soiling, damage, missing panels, critter nests.</p></div>
<div class="card"><h3>What you get</h3><p>A written report in English or Spanish: fix it, monitor it, or not worth fixing, with warranty status.</p></div>
</div>
<p class="price big">$169 · You pay after you get your report · Credited toward any repair</p>
<h2>Quick self-check</h2>
<p>Enter your system size in kW (on your contract or the inverter label) for a rough monthly range on a sunny Valley roof with little shade.</p>
<div class="calc"><label for="kw">System size (kW)</label><input id="kw" type="number" min="1" max="30" step="0.1" value="7.2" inputmode="decimal"><output id="out" class="out" aria-live="polite"></output></div>
<p class="note">Winter months run lower, and shade, roof angle and panel age matter. A real check uses your own data.</p>
<script src="/assets/calc.js" defer></script>
<p class="note">{html.escape(licensed_line("en"))}</p>
{faq_html(HC_FAQ)}{cta("en")}""", alt="/es/paneles-solares-no-funcionan/", faqs=HC_FAQ, h1="Solar Health Check")

# ---------------------------------------------------------------- Monitoring
add("/solar-monitoring-help/", "en", "Solar monitoring app not working? Get back into Enphase, SolarEdge or Tesla (RGV)",
    "Lost access to your solar monitoring app after your installer closed? We help Valley homeowners get back into Enphase, SolarEdge and Tesla monitoring and set up alerts.",
    f"""<p class="lede">When an installer closes, homeowners often lose access to monitoring because the account was in the installer's name or the gateway lost its internet connection.</p>
<h2>What we do</h2><ul class="promise">
<li>Help you create or recover your homeowner account with the manufacturer.</li>
<li>Reconnect the monitoring gateway to your home Wi-Fi from its app or settings. No electrical work.</li>
<li>Set up alerts so you know when production drops.</li>
<li>Optional monitoring plan, $12/month: we watch your production and call you when something changes.</li></ul>
<p class="note">If the gateway itself or its wiring needs replacement, that is licensed electrical work. {html.escape(licensed_line("en"))}</p>
{cta("en")}""", h1="Solar monitoring app help")

# ---------------------------------------------------------------- Warranty
add("/solar-warranty-help/", "en", "Solar panel warranty claim when the installer is out of business (RGV)",
    "Your installer is gone but the manufacturer warranty may not be. We help Rio Grande Valley homeowners gather records and file solar panel and inverter warranty claims.",
    f"""<p class="lede">The installer's workmanship warranty usually ends with the installer. Warranties on panels, microinverters, inverters and optimizers come from the manufacturer and often still apply.</p>
<h2>What we do</h2><ol class="steps">
<li><h3>Gather the records</h3><p>Serial numbers, the city permit, the interconnection agreement, your contract and photos.</p></li>
<li><h3>Check coverage</h3><p>We look up each component's warranty terms with the manufacturer.</p></li>
<li><h3>File the claim with you</h3><p>We prepare the claim and follow up. Any replacement work is done by a licensed electrical contractor.</p></li></ol>
<p class="price big">$200 flat, or included with a Health Check</p>
<p class="note">We can't promise a manufacturer will approve a claim. {html.escape(licensed_line("en"))}</p>
{cta("en")}""", h1="Solar warranty help")

# ---------------------------------------------------------------- Guides index
add("/guides/", "en", "Solar help guides for Rio Grande Valley homeowners",
    "Free guides for Valley homeowners whose solar installer went out of business: Sunnova, SunPower, Enphase, SolarEdge, warranties and monitoring.",
    """<ul class="links">
<li><a href="/solar-company-out-of-business/">My solar company went out of business. What now?</a></li>
<li><a href="/sunnova-customers/">Sunnova customers</a></li><li><a href="/sunpower-customers/">SunPower customers</a></li>
<li><a href="/enphase-not-reporting/">Enphase microinverters not reporting</a></li><li><a href="/solaredge-inverter-error/">SolarEdge inverter error</a></li>
<li><a href="/solar-monitoring-help/">Monitoring app help</a></li><li><a href="/solar-warranty-help/">Warranty help</a></li>
<li><a href="/es/compania-solar-cerro/">¿Su compañía solar cerró? (español)</a></li><li><a href="/es/paneles-solares-no-funcionan/">Mis paneles solares no funcionan (español)</a></li></ul>""",
    h1="Help guides")

# ---------------------------------------------------------------- Contact (EN) with Netlify form
def contact_form(lang):
    L = {
        "en": dict(name="Your name", phone="Phone", email="Email (optional)", city="City", brand="Equipment brand (if you know it)",
                   installer="Who installed it?", msg="What's going on?", photo="Photo of your inverter or app (optional)", send="Send",
                   unknown="Not sure", note="We reply within one business day. We'll never share your information.", action="/thanks/"),
        "es": dict(name="Su nombre", phone="Teléfono", email="Correo (opcional)", city="Ciudad", brand="Marca del equipo (si la sabe)",
                   installer="¿Quién lo instaló?", msg="¿Qué está pasando?", photo="Foto de su inversor o app (opcional)", send="Enviar",
                   unknown="No sé", note="Respondemos en un día hábil. Nunca compartimos su información.", action="/es/gracias/"),
    }[lang]
    brands = ["Enphase", "SolarEdge", "Tesla", "SunPower", "Other / Otra", L["unknown"]]
    opts = "".join(f"<option>{html.escape(b)}</option>" for b in brands)
    city_opts = "".join(f"<option>{c}</option>" for c in CITIES) + "<option>Other / Otra</option>"
    return f"""<form name="contact-{lang}" method="POST" action="{L["action"]}" data-netlify="true" netlify-honeypot="bot-field" enctype="multipart/form-data" class="form">
<input type="hidden" name="form-name" value="contact-{lang}">
<p class="hp"><label>Leave empty <input name="bot-field"></label></p>
<label for="f-name-{lang}">{L["name"]}</label><input id="f-name-{lang}" name="name" required autocomplete="name">
<label for="f-phone-{lang}">{L["phone"]}</label><input id="f-phone-{lang}" name="phone" type="tel" required autocomplete="tel">
<label for="f-email-{lang}">{L["email"]}</label><input id="f-email-{lang}" name="email" type="email" autocomplete="email">
<label for="f-city-{lang}">{L["city"]}</label><select id="f-city-{lang}" name="city">{city_opts}</select>
<label for="f-brand-{lang}">{L["brand"]}</label><select id="f-brand-{lang}" name="brand">{opts}</select>
<label for="f-inst-{lang}">{L["installer"]}</label><input id="f-inst-{lang}" name="installer">
<label for="f-msg-{lang}">{L["msg"]}</label><textarea id="f-msg-{lang}" name="message" rows="4"></textarea>
<label for="f-photo-{lang}">{L["photo"]}</label><input id="f-photo-{lang}" name="photo" type="file" accept="image/*">
<button class="btn primary" type="submit">{L["send"]}</button>
<p class="note">{L["note"]}</p></form>"""

add("/contact/", "en", "Contact South Texas Field & Facility Assurance | Pharr, TX",
    "Call, text or send a message to South Texas Field & Facility Assurance. Serving McAllen, Edinburg, Pharr, Mission, Weslaco, Harlingen, Brownsville and the Rio Grande Valley.",
    f"""<p class="lede">Call or text <b>{CONFIG["phone_display"]}</b>, or send the form. A photo of your inverter or monitoring app helps us answer faster.</p>{contact_form("en")}""",
    alt="/es/contacto/", h1="Contact")
add("/thanks/", "en", "Thanks | South Texas Field & Facility Assurance", "Message received.",
    '<p class="lede">Thanks, we got your message and will reply within one business day.</p><p><a href="/guides/">Read our help guides</a></p>', h1="Message received")

# ---------------------------------------------------------------- Privacy
add("/privacy/", "en", "Privacy | South Texas Field & Facility Assurance", "How South Texas Field & Facility Assurance handles your information.",
    """<p>We collect the information you send us (name, phone, email, city, equipment details, photos and messages) only to answer you and serve you. We don't sell or rent it. We share it only with a licensed electrical contractor or an equipment manufacturer when needed to serve you, and only with your permission. Form messages are processed by our website host. You can ask us to delete your information at any time by calling, texting or emailing us.</p>
<p>Usamos su información solo para atenderle. No la vendemos. Puede pedirnos que la borremos en cualquier momento.</p>""", h1="Privacy")

# ---------------------------------------------------------------- Spanish pages
add("/es/", "es", "South Texas Field & Facility Assurance | Ayuda cuando su compañía solar desapareció",
    "Ayuda para dueños de casa en el Valle del Río Grande cuya compañía solar cerró. Revisión de producción, app de monitoreo y garantías. En español e inglés.",
    f"""<section class="hero"><div>
<p class="eyebrow">McAllen · Edinburg · Pharr · Mission · Weslaco · Harlingen · Brownsville</p>
<h1>¿Su compañía solar desapareció? Su sistema no está solo.</h1>
<p class="lede">Si la compañía que instaló sus paneles cerró, le ayudamos a saber si su sistema sigue produciendo, a recuperar su app de monitoreo y a presentar los reclamos de garantía del fabricante.</p>
<p><a class="btn primary" href="sms:{CONFIG["phone_e164"]}">Mándenos foto de su inversor</a> <a class="btn" href="/es/paneles-solares-no-funcionan/">Revisión solar</a></p></div></section>
<section><h2>Lo que hacemos</h2><div class="cards3">
<div class="card"><h3>Revisión de salud solar</h3><p>Comparamos lo que produce su sistema con lo que debería producir, inspeccionamos y le damos un reporte por escrito.</p><p class="price">$169, se acredita a cualquier reparación</p></div>
<div class="card"><h3>App de monitoreo</h3><p>Le ayudamos a entrar de nuevo a Enphase, SolarEdge o Tesla y activamos alertas.</p><p class="price">Plan opcional: $12 al mes</p></div>
<div class="card"><h3>Garantías y documentos</h3><p>Las garantías del fabricante normalmente siguen vigentes. Presentamos el reclamo con usted.</p><p class="price">$200, o incluido con la revisión</p></div>
</div><p class="note">{html.escape(licensed_line("es"))}</p></section>
<section><h2>Guías</h2><ul class="links"><li><a href="/es/compania-solar-cerro/">Mi compañía solar cerró. ¿Qué hago?</a></li><li><a href="/es/paneles-solares-no-funcionan/">Mis paneles solares no funcionan</a></li></ul></section>
{cta("es")}""", alt="/")

CER_FAQ = [
    ("¿Quién le da servicio a mis paneles si la compañía cerró?",
     "Si el sistema es suyo (lo pagó al contado o con préstamo), puede contratar a cualquier compañía calificada y las garantías del fabricante normalmente siguen vigentes. Si es arrendado o tiene un contrato de compra de energía (PPA), la compañía dueña del contrato o quien lo administra ahora normalmente es responsable de las reparaciones. Revise su último estado de cuenta."),
    ("¿Debo dejar de pagar mi préstamo solar?",
     "No deje de pagar sin consejo legal. Su préstamo normalmente es con otra compañía, no con el instalador. Texas RioGrande Legal Aid o un abogado del consumidor puede orientarle."),
    ("¿Siguen vigentes las garantías?",
     "La garantía de mano de obra del instalador normalmente termina con el instalador. Las garantías de paneles, microinversores, inversores y optimizadores son del fabricante y muchas veces siguen vigentes."),
]
add("/es/compania-solar-cerro/", "es", "¿Su compañía solar cerró o quebró? Qué hacer (Valle del Río Grande)",
    "Su compañía de paneles solares cerró o quebró. Guía paso a paso para dueños de casa en McAllen, Edinburg, Brownsville y el Valle: garantías, monitoreo y reparaciones.",
    f"""<p class="lede">Sunnova, SunPower, PosiGen, Freedom Forever y varias compañías locales han quebrado o cerrado desde 2024. Si la suya fue una de ellas, su sistema todavía tiene valor y usted tiene opciones.</p>
<ol class="steps">
<li><h3>Reúna sus documentos</h3><p>Contrato, préstamo o arrendamiento, permiso de la ciudad, acuerdo con la compañía de luz y los números de serie del inversor. Tome fotos de las etiquetas.</p></li>
<li><h3>Averigüe quién es el dueño del sistema</h3><p>Si pagó al contado o con préstamo, el sistema es suyo. Si paga un arrendamiento o PPA, una compañía financiera es la dueña y normalmente debe hacer las reparaciones.</p></li>
<li><h3>Revise si está produciendo</h3><p>Vea su app de monitoreo y su recibo de luz. Si la app dejó de funcionar, no siempre significa que los paneles dejaron de producir.</p></li>
<li><h3>Use las garantías del fabricante</h3><p>Muchas siguen vigentes aunque el instalador haya quebrado. Le ayudamos a presentar el reclamo.</p></li>
<li><h3>Reparaciones eléctricas con licencia</h3><p>En Texas, las reparaciones al equipo eléctrico solar las debe hacer un contratista eléctrico con licencia de TDLR. {html.escape(licensed_line("es"))}</p></li>
<li><h3>Protéjase</h3><p>No deje de pagar su préstamo sin consejo legal. Tenga cuidado con ofertas de puerta en puerta. Puede presentar quejas ante TDLR y la Procuraduría General de Texas.</p></li>
</ol>
{faq_html_es(CER_FAQ)}{cta("es")}""", alt="/solar-company-out-of-business/", faqs=CER_FAQ, h1="Mi compañía solar cerró. ¿Qué hago?")

NF_FAQ = [
    ("¿Cómo sé si mis paneles solares no están funcionando?",
     "Compare lo que produjo su sistema con lo que debería producir. Su app de monitoreo o su recibo de luz muestran la producción. La calculadora en esta página le da un rango aproximado."),
    ("¿Qué incluye la revisión de salud solar?",
     "Revisamos su monitoreo y recibos, comparamos la producción con lo esperado, inspeccionamos desde el suelo o con dron y le damos un reporte por escrito en español."),
]
add("/es/paneles-solares-no-funcionan/", "es", "¿Sus paneles solares no funcionan? Revisión solar en McAllen y el Valle",
    "¿Sus paneles solares no producen? Revisión de salud solar por $169: comparamos producción real y esperada, inspeccionamos y le damos un reporte por escrito. Valle del Río Grande.",
    f"""<p class="lede">La mayoría de los problemas solares aparecen primero como menor producción. La revisión le dice cuánto está perdiendo y por qué, antes de gastar en reparaciones.</p>
<h2>Lo que puede revisar usted</h2><ol class="steps">
<li><h3>Su recibo de luz</h3><p>Si todavía muestra créditos solares o menor consumo, el sistema está produciendo.</p></li>
<li><h3>La app de monitoreo</h3><p>Si dejó de mostrar datos después de cambiar su internet o contraseña de Wi-Fi, puede ser solo un problema de conexión.</p></li>
<li><h3>El breaker solar</h3><p>En su panel eléctrico principal, el breaker marcado "solar" o "PV" debe estar encendido. No abra ningún panel ni toque cables.</p></li>
</ol>
<h2>Calculadora rápida</h2><p>Escriba el tamaño de su sistema en kW para ver un rango mensual aproximado en un techo del Valle con buen sol.</p>
<div class="calc" data-lang="es"><label for="kw">Tamaño del sistema (kW)</label><input id="kw" type="number" min="1" max="30" step="0.1" value="7.2" inputmode="decimal"><output id="out" class="out" aria-live="polite"></output></div>
<script src="/assets/calc.js" defer></script>
<p class="price big">Revisión de salud solar: $169 · Paga después de recibir su reporte</p>
<p class="note">{html.escape(licensed_line("es"))}</p>
{faq_html_es(NF_FAQ)}{cta("es")}""", alt="/solar-health-check/", faqs=NF_FAQ, h1="Mis paneles solares no funcionan")

add("/es/contacto/", "es", "Contacto | South Texas Field & Facility Assurance", "Llame, mande texto o envíe un mensaje a South Texas Field & Facility Assurance. Atendemos todo el Valle del Río Grande.",
    f"""<p class="lede">Llame o mande texto al <b>{CONFIG["phone_display"]}</b>, o envíe el formulario. Una foto de su inversor o app nos ayuda a responder más rápido.</p>{contact_form("es")}""",
    alt="/contact/", h1="Contacto")
add("/es/gracias/", "es", "Gracias | South Texas Field & Facility Assurance", "Mensaje recibido.",
    '<p class="lede">Gracias, recibimos su mensaje y le respondemos en un día hábil.</p>', h1="Mensaje recibido")


def build():
    if OUT.exists():
        shutil.rmtree(OUT)
    (OUT / "assets").mkdir(parents=True)
    shutil.copy(SRC / "site.css", OUT / "assets" / "site.css")
    shutil.copy(SRC / "calc.js", OUT / "assets" / "calc.js")
    urls = []
    for path, lang, title, desc, body, alt, faqs, h1 in PAGES:
        target = OUT / path.strip("/") / "index.html" if path != "/" else OUT / "index.html"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(page(path, lang, title, desc, body, alt, faqs, h1), encoding="utf-8")
        if path not in ("/thanks/", "/es/gracias/"):
            urls.append(CONFIG["domain"] + path)
    (OUT / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        + "".join(f"  <url><loc>{u}</loc></url>\n" for u in urls) + "</urlset>\n", encoding="utf-8")
    (OUT / "robots.txt").write_text(f"User-agent: *\nAllow: /\nSitemap: {CONFIG['domain']}/sitemap.xml\n", encoding="utf-8")
    (OUT / "404.html").write_text(page("/404/", "en", "Page not found | South Texas Field & Facility Assurance", "Page not found.",
                                       '<p class="lede">That page doesn\'t exist. <a href="/">Go to the home page</a>.</p>', h1="Page not found"), encoding="utf-8")
    print(f"Built {len(PAGES)} pages into {OUT}")


if __name__ == "__main__":
    build()
