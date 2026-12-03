# South Texas Field & Facility Assurance: solar help site

Consumer help pages for the company's solar PV O&M line, meant for `solar.stxfieldassurance.com`. The main company site (stxfieldassurance.com) lives in the VAW repository.

Static bilingual (English/Spanish) site. No framework, no build dependencies beyond Python 3.

- Edit content and `CONFIG` (domain, phone, email, licensed partner) in `src/build.py`.
- Build: `python3 sites/stffa-solar/src/build.py` → writes `public/`.
- Deploy on Netlify: base directory `sites/stffa-solar`, publish directory `public`, no build command.
  The contact forms use Netlify Forms (`data-netlify="true"`); turn on form detection and email notifications in the Netlify site settings.

The site never names a licensed contractor until `partner_name` and `partner_tecl` are filled in, and it doesn't advertise electrical work as something South Texas Field & Facility Assurance performs.
