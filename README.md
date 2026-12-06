# Megalodons catalogue website

Static catalogue site for megalodons.eu. No database, no PHP: every page is generated from plain files.

## Where things are
- `content/products/` – one file per product: title, price, old price (crossed out), in stock, categories, photos, short text, specs, description.
- `content/categories/` – one file per category (title, address, parent, order, description).
- `content/pages/` – About, Contacts and other information pages.
- `content/settings.yml` – shop name, tagline, phone, currency, `hero_image` (home page banner photo). Contact is by phone only; there are no e-mail addresses on the site.
- `static/images/` – product and category photos (originals, max 1600 px). `static/uploads/` – pictures used inside texts.
- `redirects.txt` – old Magento addresses and where they now point.

Set `published: false` in a product or page to hide it without deleting it.

## Build and preview
```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt   # once
.venv/bin/python build.py --serve                                    # then open http://localhost:8000
```
The finished site is written to `dist/`; that folder is what gets hosted.
