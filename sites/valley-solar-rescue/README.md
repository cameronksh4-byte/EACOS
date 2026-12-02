# Valley Solar Rescue website

Static bilingual (English/Spanish) site. No framework, no build dependencies beyond Python 3.

- Edit content and `CONFIG` (domain, phone, email, licensed partner) in `src/build.py`.
- Build: `python3 sites/valley-solar-rescue/src/build.py` → writes `public/`.
- Deploy on Netlify: base directory `sites/valley-solar-rescue`, publish directory `public`, no build command.
  The contact forms use Netlify Forms (`data-netlify="true"`); turn on form detection and email notifications in the Netlify site settings.

The site never names a licensed contractor until `partner_name` and `partner_tecl` are filled in, and it doesn't advertise electrical work as something Valley Solar Rescue performs.
