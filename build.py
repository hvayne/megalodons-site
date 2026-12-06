#!/usr/bin/env python3
"""Build the Megalodons catalogue site from content/ and static/ into dist/.

    pip install -r requirements.txt
    python build.py            # writes dist/
    python build.py --serve    # build, then preview on http://localhost:8000

content/products/*.md    one file per product (YAML front matter + description in Markdown)
content/categories/*.md  one file per category
content/pages/*.md       information pages (About, Contacts, ...)
content/settings.yml     shop name, contacts, currency
static/                  logo, favicon, product/category photos, uploads (copied as-is)
redirects.txt            old addresses -> new ones
"""
import argparse, datetime as dt, html, json, os, random, re, shutil, sys
from concurrent.futures import ThreadPoolExecutor

import markdown
import yaml
from PIL import Image

ROOT = os.path.dirname(os.path.abspath(__file__))
CONTENT, STATIC = os.path.join(ROOT, "content"), os.path.join(ROOT, "static")
DIST, CACHE = os.path.join(ROOT, "dist"), os.path.join(ROOT, ".cache", "img")
SIZES = {"s": 160, "m": 480, "l": 1400}
EXTRA_SIZES = {"xl": 2400}  # only for site pictures (home banner)
RANDOM_COUNT = 10
REDIRECT_LIMIT = 2000  # Cloudflare Pages reads at most 2000 static lines of _redirects

e = lambda s: html.escape(str(s) if s is not None else "", quote=True)

# ------------------------------------------------------------------ loading
def read_md(path):
    text = open(path, encoding="utf-8").read()
    meta, body = {}, text
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", text, re.S)
    if m:
        meta, body = yaml.safe_load(m.group(1)) or {}, m.group(2)
    meta["slug"] = os.path.splitext(os.path.basename(path))[0]
    meta["body"] = body.strip()
    return meta

def read_dir(name):
    d = os.path.join(CONTENT, name)
    return [read_md(os.path.join(d, f)) for f in sorted(os.listdir(d)) if f.endswith(".md")] if os.path.isdir(d) else []

def md(text):
    if not text:
        return ""
    out = markdown.markdown(str(text), extensions=["extra", "sane_lists"], output_format="html")
    out = re.sub(r"(<iframe\b[^>]*>.*?</iframe>)", r'<div class="video">\1</div>', out, flags=re.S)
    out = out.replace("<table>", '<div class="table-wrap"><table>').replace("</table>", "</table></div>")
    out = re.sub(r'src="(/images/[^"]+)"', lambda m: f'src="{img_url(m.group(1), "l")}"', out)
    return out.replace("<img ", '<img loading="lazy" ')

def plain(text, n=300):
    t = re.sub(r"<[^>]+>|[*_#>`\[\]]|\(https?://[^)]*\)|!\([^)]*\)", " ", str(text or ""))
    t = re.sub(r"\s+", " ", t).strip()
    return t if len(t) <= n else t[: n - 1].rsplit(" ", 1)[0] + "…"

def money(v, cur):
    if v is None or v == "":
        return ""
    v = float(v)
    s = f"{v:,.0f}" if v.is_integer() else f"{v:,.2f}"
    s = s.replace(",", " ").replace(".", ",")
    return f"{s} { {'EUR': '€', 'USD': '$', 'RUB': '₽'}.get(cur, cur) }"

def write(rel, text):
    path = os.path.join(DIST, rel.lstrip("/"))
    if rel.endswith("/"):
        path = os.path.join(path, "index.html")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)

# ------------------------------------------------------------------ images
def img_url(src, size):
    """/images/products/x-1.jpg -> /img/m/products/x-1.jpg (resized at build time)."""
    if not src:
        return "/assets/no-photo.svg"
    if not src.startswith("/images/"):
        return src
    return f"/img/{size}/" + os.path.splitext(src[len("/images/"):])[0] + ".jpg"

def make_images(srcs, extra=()):
    jobs = [(s, k) for s in sorted(srcs) for k in SIZES] + [(s, k) for s in extra for k in ("m", "xl")]
    dims = {**SIZES, **EXTRA_SIZES}

    def job(j):
        src, k = j
        rel = os.path.splitext(src[len("/images/"):])[0] + ".jpg"
        full = STATIC + src
        cached = os.path.join(CACHE, k, rel)
        out = os.path.join(DIST, "img", k, rel)
        if not os.path.exists(full):
            return src
        if not os.path.exists(cached) or os.path.getmtime(cached) < os.path.getmtime(full):
            os.makedirs(os.path.dirname(cached), exist_ok=True)
            with Image.open(full) as im:
                im = im.convert("RGB")
                im.thumbnail((dims[k], dims[k]), Image.LANCZOS)
                im.save(cached, "JPEG", quality=82 if k != "s" else 78, optimize=True, progressive=True)
        os.makedirs(os.path.dirname(out), exist_ok=True)
        shutil.copy2(cached, out)

    with ThreadPoolExecutor(max_workers=os.cpu_count() or 4) as ex:
        missing = [m for m in ex.map(job, jobs) if m]
    return sorted(set(missing))

# ------------------------------------------------------------------ build
def build():
    S = yaml.safe_load(open(os.path.join(CONTENT, "settings.yml"), encoding="utf-8"))
    cur, base = S.get("currency", "EUR"), S.get("base_url", "").rstrip("/")
    products = [p for p in read_dir("products") if p.get("published", True)]
    cats = {c["slug"]: c for c in read_dir("categories")}
    pages = [p for p in read_dir("pages") if p.get("published", True)]
    year = dt.date.today().year

    for p in products:
        p["url"] = p.get("url") or f"/{p['slug']}.html"
        p["images"] = [x for x in (p.get("images") or []) if x]
        p["date"] = str(p.get("date") or "")
    for c in cats.values():
        c["url"] = c.get("url") or f"/{c['slug']}.html"
        c["children"], c["items"] = [], []
    for c in cats.values():
        if c.get("parent") in cats:
            cats[c["parent"]]["children"].append(c["slug"])
    order = lambda s: (int(cats[s].get("order") or 0), cats[s]["title"])
    for c in cats.values():
        c["children"].sort(key=order)
    top = sorted((s for s, c in cats.items() if c.get("parent") not in cats), key=order)

    def ancestors(slug):
        out = []
        while slug in cats and slug not in out:
            out.append(slug); slug = cats[slug].get("parent")
        return out
    for p in products:
        p["cats"] = [c for c in (p.get("categories") or []) if c in cats]
        for c in {a for s in p["cats"] for a in ancestors(s)}:
            cats[c]["items"].append(p)
    newest_first = lambda p: (p["date"], p["title"])
    for c in cats.values():
        c["items"].sort(key=newest_first, reverse=True)
    by_slug = {p["slug"]: p for p in products}

    if os.path.exists(DIST):
        shutil.rmtree(DIST)
    shutil.copytree(STATIC, DIST, ignore=shutil.ignore_patterns("images", ".*"))
    in_texts = {m for x in products + list(cats.values()) + pages for m in re.findall(r"/images/[^\s)\"']+", x["body"] or "")}
    missing = make_images({x for p in products for x in p["images"]} | {c["image"] for c in cats.values() if c.get("image")} | in_texts,
                          [S["hero_image"]] if S.get("hero_image") else [])
    write("/assets/site.css", CSS)
    write("/assets/site.js", JS)
    write("/assets/no-photo.svg", NO_PHOTO)

    # ---------------- shared pieces
    visible_cats = lambda slugs: [s for s in slugs if cats[s]["items"] and cats[s].get("in_menu", True)]
    about_url = next((p["url"] for p in pages if p["slug"] == "o-nas"), pages[0]["url"] if pages else "/")
    menu_pages = sorted((p for p in pages if p.get("in_menu")), key=lambda p: int(p.get("order") or 0))
    footer_pages = sorted((p for p in pages if p.get("in_footer", True)), key=lambda p: int(p.get("order") or 0))

    def nav_html():
        items = []
        for s in visible_cats(top):
            c, kids = cats[s], visible_cats(cats[s]["children"])
            sub = "".join(f'<li><a href="{e(cats[k]["url"])}">{e(cats[k]["title"])}</a></li>' for k in kids)
            items.append(f'<li class="{"has-sub" if kids else ""}"><a href="{e(c["url"])}">{e(c["title"])}</a>'
                         + (f'<div class="sub"><ul>{sub}</ul></div>' if kids else "") + "</li>")
        items += [f'<li><a href="{e(p["url"])}">{e(p["title"])}</a></li>' for p in menu_pages]
        return "<ul>" + "".join(items) + "</ul>"
    NAV = nav_html()
    FOOT_CATS = "".join(f'<li><a href="{e(cats[s]["url"])}">{e(cats[s]["title"])}</a></li>' for s in visible_cats(top))
    FOOT_PAGES = "".join(f'<li><a href="{e(p["url"])}">{e(p["title"])}</a></li>' for p in footer_pages)
    phone_href = re.sub(r"[^+\d]", "", S.get("phone", ""))

    def layout(path, title, body, desc="", image=None, jsonld=None, cls=""):
        full_title = title if title == S.get("title") else f"{title} | {S.get('name', '')}"
        canon = base + path if base else ""
        og_img = (base + img_url(image, "l")) if (image and base and image.startswith("/")) else (base + S.get("logo", "") if base else "")
        ld = "".join(f'<script type="application/ld+json">{json.dumps(x, ensure_ascii=False)}</script>' for x in (jsonld or []))
        return f"""<!doctype html>
<html lang="{e(S.get('locale', 'ru'))}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{e(full_title)}</title>
<meta name="description" content="{e(plain(desc, 300))}">
{f'<link rel="canonical" href="{e(canon)}">' if canon else ''}
<meta property="og:type" content="website"><meta property="og:site_name" content="{e(S.get('name'))}">
<meta property="og:title" content="{e(title)}"><meta property="og:description" content="{e(plain(desc, 200))}">
{f'<meta property="og:url" content="{e(canon)}">' if canon else ''}{f'<meta property="og:image" content="{e(og_img)}">' if og_img else ''}
<meta name="twitter:card" content="summary_large_image">
<link rel="icon" href="/favicon.ico"><link rel="stylesheet" href="/assets/site.css">{ld}
</head><body class="{cls}">
<div class="topbar"><div class="wrap">
<span>{e(S.get('tagline') or '')}</span>
<span class="topbar-contacts">Заказ по телефону: <a href="tel:{e(phone_href)}">{e(S.get('phone'))}</a></span>
</div></div>
<header class="header"><div class="wrap header-in">
<button class="burger" aria-label="Меню" aria-expanded="false"><span></span><span></span><span></span></button>
<a class="logo" href="/"><img src="{e(S.get('logo'))}" alt="{e(S.get('name'))}" width="230" height="54"></a>
<form class="search" action="/search.html" role="search"><input name="q" type="search" placeholder="Поиск по каталогу" aria-label="Поиск по каталогу"><button aria-label="Найти">{ICON_SEARCH}</button></form>
<a class="header-cta" href="tel:{e(phone_href)}">{ICON_PHONE}<span>{e(S.get('phone'))}</span></a>
</div>
<nav class="nav" aria-label="Каталог"><div class="wrap">{NAV}</div></nav></header>
<main class="wrap main">{body}</main>
<footer class="footer"><div class="wrap footer-in">
<div><img class="footer-logo" src="{e(S.get('logo'))}" alt="{e(S.get('name'))}" width="180" height="42"><p>{e(S.get('description') or '')}</p></div>
<div><h3>Каталог</h3><ul>{FOOT_CATS}</ul></div>
<div><h3>Информация</h3><ul>{FOOT_PAGES}</ul></div>
<div><h3>Контакты</h3><ul><li><a href="tel:{e(phone_href)}">{e(S.get('phone'))}</a></li><li>Розница и опт, заказы по телефону</li><li><a href="{e(about_url)}">О компании</a></li></ul></div>
</div><div class="wrap copy">© {year} {e(S.get('company') or S.get('name'))}</div></footer>
<div class="lightbox" hidden><button class="lb-close" aria-label="Закрыть">×</button><button class="lb-prev" aria-label="Назад">‹</button><img alt=""><button class="lb-next" aria-label="Вперёд">›</button></div>
<script src="/assets/site.js" defer></script>
</body></html>"""

    def price_block(p, big=False):
        if p.get("price") in (None, ""):
            return '<span class="price ask">Цена по запросу</span>'
        old = p.get("old_price")
        if old not in (None, "") and float(old) > float(p["price"]):
            pct = round(100 - float(p["price"]) * 100 / float(old))
            return (f'<span class="price sale">{money(p["price"], cur)}</span> <s class="old">{money(old, cur)}</s>'
                    + (f' <span class="badge sale-badge">−{pct}%</span>' if big else ""))
        return f'<span class="price">{money(p["price"], cur)}</span>'

    def card(p):
        im = p["images"][0] if p["images"] else None
        badges = ""
        if p.get("old_price") not in (None, "") and p.get("price") not in (None, "") and float(p["old_price"]) > float(p["price"]):
            badges += '<span class="badge sale-badge">Скидка</span>'
        if p.get("in_stock") is False:
            badges += '<span class="badge oos-badge">Нет в наличии</span>'
        return (f'<a class="card" href="{e(p["url"])}" data-price="{e(p.get("price") or 0)}" data-name="{e(p["title"].lower())}" data-date="{e(p["date"])}" data-stock="{0 if p.get("in_stock") is False else 1}">'
                f'<span class="card-img"><img loading="lazy" src="{img_url(im, "m")}" alt="{e(p["title"])}" width="480" height="480">{f"<span class=badges>{badges}</span>" if badges else ""}</span>'
                f'<span class="card-body"><span class="card-title">{e(p["title"])}</span><span class="card-price">{price_block(p)}</span></span></a>')

    def crumbs(trail):
        items = [("/", "Главная")] + trail
        ld = {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
            {"@type": "ListItem", "position": n + 1, "name": t, "item": base + u} for n, (u, t) in enumerate(items)]}
        links = " <span>/</span> ".join(f'<a href="{e(u)}">{e(t)}</a>' for u, t in items[:-1]) + f' <span>/</span> <span aria-current="page">{e(items[-1][1])}</span>'
        return f'<nav class="crumbs" aria-label="Навигация">{links}</nav>', ld

    def cat_trail(slug):
        return [(cats[s]["url"], cats[s]["title"]) for s in reversed(ancestors(slug))]

    # ---------------- product pages
    for p in products:
        prim = max(p["cats"], key=lambda s: len(ancestors(s)), default=None)
        trail = (cat_trail(prim) if prim else []) + [(p["url"], p["title"])]
        bc, bc_ld = crumbs(trail)
        imgs = p["images"]
        thumbs = "".join(f'<button class="thumb{" on" if n == 0 else ""}" data-i="{n}" data-src="{img_url(x, "l")}" aria-label="Фото {n + 1}"><img src="{img_url(x, "s")}" alt="" loading="lazy" width="80" height="80"></button>' for n, x in enumerate(imgs)) if len(imgs) > 1 else ""
        gallery_data = e(json.dumps([img_url(x, "l") for x in imgs]))
        specs = [s for s in (p.get("specs") or []) if s.get("value")]
        spec_rows = "".join(
            f'<tr><th>{e(s.get("name"))}</th><td>{e(s.get("value"))}</td></tr>' for s in specs)
        stock = ('<p class="stock out">Нет в наличии, уточните сроки поставки</p>' if p.get("in_stock") is False
                 else '<p class="stock in">В наличии</p>')
        subject = f"Запрос: {p['title']}" + (f" ({p['sku']})" if p.get("sku") else "")
        rel = [by_slug[s] for s in (p.get("related") or []) if s in by_slug]
        if len(rel) < 4 and prim:
            rel += [x for x in cats[prim]["items"] if x is not p and x not in rel][: 4 - len(rel)]
        desc = p.get("seo_description") or p.get("summary") or p["body"]
        ld = {"@context": "https://schema.org", "@type": "Product", "name": p["title"], "sku": p.get("sku"),
              "image": [base + img_url(x, "l") for x in imgs], "description": plain(p.get("summary") or p["body"], 500),
              "url": base + p["url"]}
        if p.get("price") not in (None, ""):
            ld["offers"] = {"@type": "Offer", "price": f'{float(p["price"]):.2f}', "priceCurrency": cur, "url": base + p["url"],
                            "availability": "https://schema.org/" + ("OutOfStock" if p.get("in_stock") is False else "InStock")}
        body = f"""{bc}
<article class="product">
<div class="gallery" data-images="{gallery_data}">
<button class="main-img" data-i="0" aria-label="Увеличить фото"><img src="{img_url(imgs[0] if imgs else None, 'l')}" alt="{e(p['title'])}" width="700" height="700"></button>
{f'<div class="thumbs">{thumbs}</div>' if thumbs else ''}</div>
<div class="buy">
<h1>{e(p['title'])}</h1>
<div class="price-line">{price_block(p, True)}</div>
{stock}
{f'<div class="summary">{md(p.get("summary"))}</div>' if p.get('summary') else ''}
<div class="order-box"><p><b>Как купить:</b> позвоните нам, назовите товар, и мы подтвердим наличие, цену и доставку.</p>
<div class="order-btns"><a class="btn primary" href="tel:{e(phone_href)}">{ICON_PHONE} Позвонить {e(S.get('phone'))}</a></div></div>
</div></article>
{f'<section class="block"><h2>Описание</h2><div class="prose">{md(p["body"])}</div></section>' if p['body'] else ''}
{f'<section class="block"><h2>Характеристики</h2><table class="specs">{spec_rows}</table></section>' if spec_rows else ''}
{f'<section class="block"><h2>Похожие товары</h2><div class="grid">{"".join(card(r) for r in rel[:8])}</div></section>' if rel else ''}"""
        write(p["url"], layout(p["url"], p.get("seo_title") or p["title"], body, desc, imgs[0] if imgs else None, [ld, bc_ld], "page-product"))

    # ---------------- category pages
    for c in cats.values():
        bc, bc_ld = crumbs(cat_trail(c["slug"]))
        kids = visible_cats(c["children"])
        chips = "".join(f'<a class="chip" href="{e(cats[k]["url"])}">{e(cats[k]["title"])} <small>{len(cats[k]["items"])}</small></a>' for k in kids)
        n = len(c["items"])
        grid = "".join(card(p) for p in c["items"]) or f'<p class="empty">В этой категории пока нет товаров. Загляните в <a href="/">каталог</a> или <a href="{e(about_url)}">спросите нас</a>.</p>'
        body = f"""{bc}
<div class="cat-head"><div><h1>{e(c['title'])}</h1><p class="muted">{n} {plural(n, 'товар', 'товара', 'товаров')}</p></div>
{f'<img class="cat-img" src="{img_url(c["image"], "m")}" alt="">' if c.get('image') else ''}</div>
{f'<div class="prose cat-desc">{md(c["body"])}</div>' if c['body'] else ''}
{f'<div class="chips">{chips}</div>' if chips else ''}
{f'''<div class="toolbar"><label class="check"><input type="checkbox" class="only-stock"> Только в наличии</label>
<label>Сортировка <select class="sort"><option value="new">Сначала новые</option><option value="price">Сначала дешевле</option><option value="-price">Сначала дороже</option><option value="name">По названию</option></select></label></div>''' if n > 1 else ''}
<div class="grid sortable">{grid}</div>"""
        write(c["url"], layout(c["url"], c.get("seo_title") or c["title"], body, c.get("seo_description") or c["body"] or f"{c['title']}: каталог Megalodons", c["items"][0]["images"][0] if c["items"] and c["items"][0]["images"] else None, [bc_ld], "page-category"))

    # ---------------- information pages
    for pg in pages:
        bc, bc_ld = crumbs([(pg["url"], pg["title"])])
        write(pg["url"], layout(pg["url"], pg.get("seo_title") or pg["title"], f'{bc}<article class="page"><h1>{e(pg["title"])}</h1><div class="prose">{md(pg["body"])}</div></article>',
                                pg.get("seo_description") or pg["body"], None, [bc_ld], "page-info"))

    # ---------------- home
    def tile(s):
        c = cats[s]
        pool = [p for k in visible_cats(c["children"]) for p in cats[k]["items"]] + c["items"]
        pics = [p["images"][0] for p in pool if p["images"]][:1]
        im = img_url(c.get("image") or (pics[0] if pics else None), "m")
        kids = visible_cats(c["children"])[:6]
        links = "".join(f'<a href="{e(cats[k]["url"])}">{e(cats[k]["title"])}</a>' for k in kids)
        return (f'<div class="tile"><a class="tile-img" href="{e(c["url"])}"><img src="{im}" alt="" loading="lazy"></a>'
                f'<div class="tile-body"><h3><a href="{e(c["url"])}">{e(c["title"])}</a></h3><p class="muted">{len(c["items"])} {plural(len(c["items"]), "товар", "товара", "товаров")}</p>'
                f'<div class="tile-links">{links}</div></div></div>')
    sale = [p for p in products if p.get("old_price") not in (None, "") and p.get("price") not in (None, "") and float(p["old_price"]) > float(p["price"])][:8]
    org = {"@context": "https://schema.org", "@type": "Organization", "name": S.get("name"), "url": base or None, "logo": (base + S.get("logo")) if base else None,
           "telephone": S.get("phone")}
    hero_img = S.get("hero_image")
    hero_style = f' style="--hero:url({img_url(hero_img, "xl")})"' if hero_img else ""
    with_photos = [p for p in products if p["images"]]
    picks = random.sample(with_photos, min(RANDOM_COUNT, len(with_photos)))
    body = f"""<section class="hero{' has-photo' if hero_img else ''}"{hero_style}><div class="hero-text"><h1>{e(S.get('tagline') or S.get('name'))}</h1>
<p>{e(S.get('description') or '')}</p>
<div class="hero-btns"><a class="btn primary" href="{e(cats[top[0]]['url']) if top else '/'}">Смотреть каталог</a><a class="btn ghost" href="tel:{e(phone_href)}">{ICON_PHONE} {e(S.get('phone'))}</a></div></div></section>
<section class="block"><h2>Каталог</h2><div class="tiles">{''.join(tile(s) for s in visible_cats(top))}</div></section>
{f'<section class="block"><h2>Скидки</h2><div class="grid">{"".join(card(p) for p in sale)}</div></section>' if sale else ''}
<section class="block"><div class="block-head"><h2>Из нашего каталога</h2><button class="btn small shuffle" type="button">Показать другие</button></div><div class="grid random-grid" data-count="{RANDOM_COUNT}">{''.join(card(p) for p in picks)}</div></section>
<section class="how"><div><h3>Как заказать</h3><p>Выберите товар и позвоните нам: <a href="tel:{e(phone_href)}">{e(S.get('phone'))}</a>. Мы подтвердим наличие, цену и доставку.</p></div>
<div><h3>Оптовым покупателям</h3><p>Постоянные клиенты получают скидки. Звоните по тому же номеру: <a href="tel:{e(phone_href)}">{e(S.get('phone'))}</a>.</p></div></section>"""
    write("/", layout("/", S.get("title") or S.get("name"), body, S.get("description"), None, [org], "page-home"))

    write("/search.html", layout("/search.html", "Поиск", '<h1>Поиск</h1><p class="muted" id="sr-count"></p><div class="grid" id="sr"></div>', "Поиск по каталогу", cls="page-search"))
    write("/404.html", layout("/404.html", "Страница не найдена", '<div class="notfound"><h1>Страница не найдена</h1><p>Такой страницы больше нет. Воспользуйтесь поиском или перейдите в <a href="/">каталог</a>.</p></div>'
                              '<script>fetch("/redirects.json").then(r=>r.json()).then(m=>{const t=m[decodeURI(location.pathname)]||m[decodeURI(location.pathname).replace(/\\/$/,"")];if(t)location.replace(t)}).catch(()=>{})</script>', cls="page-404"))

    # ---------------- search index
    idx = [{"t": p["title"], "s": p.get("sku") or "", "u": p["url"], "i": img_url(p["images"][0] if p["images"] else None, "m"),
            "p": money(p.get("price"), cur), "c": " ".join(cats[c]["title"] for c in p["cats"]), "d": plain(p.get("summary"), 160)} for p in products]
    write("/search.json", json.dumps(idx, ensure_ascii=False, separators=(",", ":")))

    # ---------------- redirects
    built = {p["url"] for p in products} | {c["url"] for c in cats.values()} | {p["url"] for p in pages} | {"/"}
    rd = {}
    path = os.path.join(ROOT, "redirects.txt")
    if os.path.exists(path):
        for line in open(path, encoding="utf-8"):
            parts = line.split()
            if len(parts) >= 2 and not line.startswith("#") and parts[0] not in built:
                rd[parts[0]] = parts[1]
    for _ in range(5):  # follow chains
        rd = {k: rd.get(v, v) for k, v in rd.items()}
    rd = {k: v for k, v in rd.items() if v in built or v.startswith("http")}
    ordered = sorted(rd.items(), key=lambda kv: (bool(re.search(r"-\d+\.html$", kv[0])), kv[0].count("/"), kv[0]))
    write("/_redirects", "".join(f"{k} {v} 301\n" for k, v in ordered[:REDIRECT_LIMIT]))
    write("/redirects.json", json.dumps(dict(ordered), ensure_ascii=False, separators=(",", ":")))
    write("/_headers", "/assets/*\n  Cache-Control: public, max-age=86400\n/img/*\n  Cache-Control: public, max-age=2592000\n")

    # ---------------- sitemap, robots
    if base:
        urls = ["/"] + [c["url"] for c in cats.values() if c["items"]] + [p["url"] for p in products] + [p["url"] for p in pages]
        write("/sitemap.xml", '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
              + "".join(f"<url><loc>{e(base + u)}</loc></url>\n" for u in urls) + "</urlset>\n")
        write("/robots.txt", f"User-agent: *\nDisallow: /admin/\nSitemap: {base}/sitemap.xml\n")

    files = sum(len(f) for _, _, f in os.walk(DIST))
    print(f"built {len(products)} products, {len(cats)} categories, {len(pages)} pages, {len(rd)} redirects -> {files} files in dist/")
    if missing:
        print(f"warning: {len(missing)} photos listed in products are missing from static/: {missing[:5]}")

def plural(n, one, few, many):
    n = abs(n) % 100
    if 10 < n < 20:
        return many
    return one if n % 10 == 1 else few if 2 <= n % 10 <= 4 else many

# ------------------------------------------------------------------ assets
ICON_SEARCH = '<svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true"><path fill="currentColor" d="M10 2a8 8 0 0 1 6.32 12.9l5.39 5.4-1.41 1.4-5.4-5.38A8 8 0 1 1 10 2zm0 2a6 6 0 1 0 0 12 6 6 0 0 0 0-12z"/></svg>'
ICON_PHONE = '<svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><path fill="currentColor" d="M6.6 10.8a15.1 15.1 0 0 0 6.6 6.6l2.2-2.2a1 1 0 0 1 1-.25 11.4 11.4 0 0 0 3.6.57 1 1 0 0 1 1 1V20a1 1 0 0 1-1 1A17 17 0 0 1 3 4a1 1 0 0 1 1-1h3.5a1 1 0 0 1 1 1c0 1.25.2 2.45.57 3.57a1 1 0 0 1-.25 1z"/></svg>'
ICON_MAIL = '<svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><path fill="currentColor" d="M4 4h16a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2zm8 7L4 6v12h16V6z"/></svg>'
NO_PHOTO = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 120"><rect width="120" height="120" fill="#eef3f7"/><path d="M30 78c10-14 22-22 36-22 9 0 17 4 24 10l-6 4c-5-4-11-7-18-7-11 0-20 6-28 17z" fill="#c4d3df"/><circle cx="82" cy="44" r="6" fill="#c4d3df"/><text x="60" y="102" font-size="9" text-anchor="middle" fill="#8aa0b2" font-family="sans-serif">Нет фото</text></svg>'

CSS = r"""
:root{--ink:#0e1b26;--muted:#5b6b78;--line:#e3e9ee;--bg:#f5f8fa;--navy:#06233a;--navy2:#0b3557;--accent:#0a8fb8;--accent2:#08769a;--sale:#d1352b;--ok:#1d8a4e;--r:12px}
*{box-sizing:border-box}html{-webkit-text-size-adjust:100%}
body{margin:0;font:16px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif;color:var(--ink);background:#fff}
a{color:var(--accent2);text-decoration:none}a:hover{color:var(--accent);text-decoration:underline}
img{max-width:100%;height:auto;display:block}h1,h2,h3{line-height:1.2;letter-spacing:-.01em}
h1{font-size:clamp(24px,3vw,34px);margin:6px 0 10px}h2{font-size:22px;margin:0 0 16px}h3{font-size:18px;margin:0 0 8px}
.wrap{max-width:1240px;margin:0 auto;padding:0 20px}.muted{color:var(--muted)}
.btn{display:inline-flex;align-items:center;gap:8px;padding:11px 18px;border-radius:999px;border:1px solid var(--line);background:#fff;color:var(--ink);font-weight:600;font-size:15px;cursor:pointer}
.btn:hover{text-decoration:none;border-color:var(--accent);color:var(--accent2)}.btn.primary{background:var(--accent);border-color:var(--accent);color:#fff}.btn.primary:hover{background:var(--accent2);color:#fff}
.btn.ghost{background:transparent;color:#fff;border-color:rgba(255,255,255,.5)}.btn.ghost:hover{border-color:#fff;color:#fff}
/* header */
.topbar{background:var(--navy);color:#b8cad8;font-size:13px}.topbar .wrap{display:flex;justify-content:space-between;gap:16px;padding-top:6px;padding-bottom:6px}
.topbar a{color:#e3eef6;margin-left:18px}.header{position:sticky;top:0;z-index:20;background:#fff;box-shadow:0 1px 0 var(--line)}
.header-in{display:flex;align-items:center;gap:20px;padding-top:10px;padding-bottom:10px}.logo img{height:54px;width:auto}
.search{flex:1;max-width:520px;margin-left:auto;display:flex;border:1px solid var(--line);border-radius:999px;background:var(--bg);overflow:hidden}
.search:focus-within{border-color:var(--accent);background:#fff}.search input{flex:1;border:0;background:transparent;padding:10px 16px;font:inherit;outline:0;min-width:0}
.search button{border:0;background:transparent;padding:0 14px;color:var(--muted);cursor:pointer}
.header-cta{display:flex;align-items:center;gap:6px;font-weight:600;color:var(--ink);white-space:nowrap}.burger{display:none}
.nav{background:var(--navy2)}.nav ul{list-style:none;margin:0;padding:0}.nav>.wrap>ul{display:flex;flex-wrap:wrap}
.nav li{position:relative}.nav>.wrap>ul>li>a{display:block;padding:12px 16px;color:#fff;font-weight:600;font-size:15px}
.nav>.wrap>ul>li>a:hover{background:rgba(255,255,255,.08);text-decoration:none}
.nav .sub{display:none;position:absolute;left:0;top:100%;background:#fff;border-radius:0 0 var(--r) var(--r);box-shadow:0 14px 30px rgba(6,35,58,.18);padding:10px 0;min-width:260px;z-index:30}
.nav .sub ul{columns:2;column-gap:0;min-width:480px}.nav .sub a{display:block;padding:7px 18px;color:var(--ink);font-size:15px;break-inside:avoid}
.nav .sub a:hover{background:var(--bg);color:var(--accent2);text-decoration:none}.nav li:hover>.sub,.nav li:focus-within>.sub{display:block}
/* main */
.main{padding-top:18px;padding-bottom:56px;min-height:60vh}.crumbs{font-size:14px;color:var(--muted);margin-bottom:6px}.crumbs span{margin:0 2px}.crumbs a{color:var(--muted)}
.block{margin-top:44px}.block-head{display:flex;justify-content:space-between;align-items:baseline}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:20px}
.card{display:flex;flex-direction:column;background:#fff;border:1px solid var(--line);border-radius:var(--r);overflow:hidden;color:var(--ink);transition:box-shadow .15s,transform .15s}
.card:hover{box-shadow:0 10px 28px rgba(6,35,58,.12);transform:translateY(-2px);text-decoration:none;color:var(--ink)}
.card-img{position:relative;aspect-ratio:1;background:#fff;padding:14px;display:flex;align-items:center;justify-content:center;border-bottom:1px solid var(--line)}
.card-img img{position:absolute;inset:14px;width:calc(100% - 28px);height:calc(100% - 28px);object-fit:contain}.card-body{display:flex;flex-direction:column;gap:8px;padding:12px 14px 16px;flex:1}
.card-title{font-size:15px;line-height:1.35;display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden}.card-price{margin-top:auto}
.price{font-weight:700;font-size:17px;white-space:nowrap}.price.sale{color:var(--sale)}.price.ask{font-weight:600;color:var(--muted);font-size:15px}.old{color:var(--muted);font-size:14px;margin-left:4px}
.badges{position:absolute;top:10px;left:10px;display:flex;flex-direction:column;gap:4px;align-items:flex-start}
.badge{display:inline-block;font-size:12px;font-weight:700;padding:3px 8px;border-radius:6px;background:var(--ink);color:#fff}.sale-badge{background:var(--sale)}.oos-badge{background:#66737e}
/* home */
.hero{border-radius:20px;overflow:hidden;background:radial-gradient(circle at 80% 20%,rgba(10,143,184,.55),transparent 55%),linear-gradient(135deg,var(--navy) 0%,var(--navy2) 60%,#0a5a7f 100%);color:#fff;padding:clamp(28px,6vw,64px)}
.hero.has-photo{background:linear-gradient(90deg,var(--navy) 0%,var(--navy) 22%,rgba(6,35,58,.75) 34%,rgba(6,35,58,0) 56%),var(--hero) right 38%/max(78%,700px) auto no-repeat,var(--navy);min-height:440px;display:flex;align-items:center}
.hero-text{max-width:560px}.hero .btn svg{margin-right:2px}
@media(max-width:760px){.hero.has-photo{background:linear-gradient(180deg,rgba(6,35,58,0) 0,rgba(6,35,58,0) 200px,var(--navy) 300px),var(--hero) 58% 0/auto 310px no-repeat,var(--navy);min-height:0;padding-top:250px;align-items:flex-end}}
.block-head{gap:12px}.btn.small{padding:7px 14px;font-size:14px}
.hero h1{font-size:clamp(26px,4vw,42px);max-width:760px;margin:0 0 12px}.hero p{max-width:640px;color:#cfe2ee;font-size:17px;margin:0 0 24px}.hero-btns{display:flex;gap:12px;flex-wrap:wrap}
.tiles{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:20px}.tile{display:flex;gap:16px;border:1px solid var(--line);border-radius:var(--r);padding:16px;background:#fff}
.tile-img{flex:0 0 120px;height:120px;display:flex;align-items:center;justify-content:center;background:#fff}.tile-img img{max-height:120px;width:auto;object-fit:contain}
.tile h3 a{color:var(--ink)}.tile-links{display:flex;flex-wrap:wrap;gap:4px 12px;font-size:14px;margin-top:6px}
.how{margin-top:48px;display:grid;grid-template-columns:1fr 1fr;gap:20px}.how>div{background:var(--bg);border-radius:var(--r);padding:22px 24px}.how p{margin:0;color:var(--muted)}
/* category */
.cat-head{display:flex;justify-content:space-between;gap:20px;align-items:flex-start}.cat-head p{margin:0}.cat-img{max-height:120px;width:auto}
.cat-desc{margin:10px 0 0;max-width:900px}.chips{display:flex;flex-wrap:wrap;gap:8px;margin:18px 0 4px}
.chip{border:1px solid var(--line);border-radius:999px;padding:6px 14px;font-size:14px;color:var(--ink);background:#fff}.chip small{color:var(--muted);margin-left:4px}
.chip:hover{border-color:var(--accent);text-decoration:none}
.toolbar{display:flex;justify-content:flex-end;align-items:center;gap:20px;margin:18px 0;font-size:14px;color:var(--muted)}.toolbar select{font:inherit;padding:6px 10px;border:1px solid var(--line);border-radius:8px;margin-left:6px;background:#fff;color:var(--ink)}
.check{display:flex;align-items:center;gap:6px;cursor:pointer}.empty{color:var(--muted)}
/* product */
.product{display:grid;grid-template-columns:minmax(0,1.1fr) minmax(0,1fr);gap:40px;margin-top:6px}
.main-img{display:flex;align-items:center;justify-content:center;width:100%;aspect-ratio:1;border:1px solid var(--line);border-radius:var(--r);background:#fff;padding:20px;cursor:zoom-in}
.main-img img{max-height:100%;width:auto;object-fit:contain}.thumbs{display:flex;flex-wrap:wrap;gap:10px;margin-top:12px}
.thumb{width:76px;height:76px;padding:4px;border:1px solid var(--line);border-radius:10px;background:#fff;cursor:pointer}.thumb.on{border-color:var(--accent);box-shadow:0 0 0 1px var(--accent)}
.thumb img{width:100%;height:100%;object-fit:contain}.buy h1{margin-top:0}.sku{color:var(--muted);font-size:14px;margin:0 0 14px}
.price-line{display:flex;align-items:center;gap:8px;flex-wrap:wrap}.price-line .price{font-size:30px}.price-line .old{font-size:18px}
.stock{font-weight:600;font-size:15px;margin:10px 0}.stock.in{color:var(--ok)}.stock.out{color:#8a5a00}.stock:before{content:"●";margin-right:6px}
.summary{color:#2b3a46}.order-box{margin-top:20px;background:var(--bg);border-radius:var(--r);padding:18px 20px}.order-box p{margin:0 0 12px}
.order-btns{display:flex;gap:10px;flex-wrap:wrap}
.prose{max-width:880px}.prose p{margin:0 0 12px}.prose img{margin:10px 0;border-radius:8px}.prose ul{padding-left:22px}
.video{position:relative;aspect-ratio:16/9;max-width:760px;margin:16px 0}.video iframe{position:absolute;inset:0;width:100%;height:100%;border:0;border-radius:10px}
.table-wrap{overflow-x:auto}.prose table{border-collapse:collapse}.prose td,.prose th{border:1px solid var(--line);padding:6px 10px}
.specs{border-collapse:collapse;width:100%;max-width:760px}.specs th,.specs td{text-align:left;padding:10px 12px;border-bottom:1px solid var(--line);vertical-align:top}
.specs th{width:40%;color:var(--muted);font-weight:500}.specs tr:nth-child(odd){background:var(--bg)}
.page{max-width:880px}.notfound{text-align:center;padding:60px 0}
/* lightbox */
.lightbox{position:fixed;inset:0;background:rgba(4,16,26,.92);z-index:100;display:flex;align-items:center;justify-content:center}.lightbox[hidden]{display:none}
.lightbox img{max-width:92vw;max-height:88vh;object-fit:contain;background:#fff;border-radius:8px}
.lightbox button{position:absolute;background:none;border:0;color:#fff;font-size:44px;cursor:pointer;padding:10px 18px;line-height:1}
.lb-close{top:8px;right:8px}.lb-prev{left:8px}.lb-next{right:8px}
/* footer */
.footer{background:var(--navy);color:#a9bccb;font-size:14px}.footer-in{display:grid;grid-template-columns:1.4fr 1fr 1fr 1.2fr;gap:30px;padding-top:40px;padding-bottom:30px}
.footer h3{color:#fff;font-size:15px;text-transform:uppercase;letter-spacing:.05em}.footer ul{list-style:none;margin:0;padding:0}.footer li{margin:6px 0}.footer a{color:#dbe8f1}
.footer-logo{background:#fff;border-radius:8px;padding:6px 10px;height:auto;width:180px;margin-bottom:12px}.copy{border-top:1px solid rgba(255,255,255,.1);padding-top:16px;padding-bottom:20px;font-size:13px}
/* mobile */
@media(max-width:900px){.product{grid-template-columns:1fr;gap:24px}.footer-in{grid-template-columns:1fr 1fr}.how{grid-template-columns:1fr}.topbar span:first-child{display:none}.topbar .wrap{justify-content:flex-end}}
@media(max-width:760px){
.header-in{flex-wrap:wrap;gap:10px 14px}.logo img{height:42px}.header-cta span{display:none}.header-cta{margin-left:auto;padding:8px}
.search{order:5;flex-basis:100%;max-width:none}.burger{display:flex;flex-direction:column;gap:5px;background:none;border:0;padding:8px;cursor:pointer}
.burger span{display:block;width:22px;height:2px;background:var(--ink);border-radius:2px}
.nav{display:none;max-height:calc(100vh - 120px);overflow:auto}body.menu-open .nav{display:block}.nav>.wrap>ul{flex-direction:column}
.nav .sub{display:block;position:static;box-shadow:none;background:transparent;padding:0 0 8px 12px}.nav .sub ul{columns:1;min-width:0}.nav .sub a{color:#cfe2ee;padding:6px 16px}
.grid{grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}.card-img img{inset:8px;width:calc(100% - 16px);height:calc(100% - 16px)}.card-body{padding:10px}.card-title{font-size:14px}.price{font-size:15px}
.tiles{grid-template-columns:1fr}.toolbar{justify-content:space-between;flex-wrap:wrap;gap:10px}.cat-img{display:none}.footer-in{grid-template-columns:1fr}
.topbar a{margin-left:12px}}
"""

JS = r"""
(function(){
const $=(s,r=document)=>r.querySelector(s),$$=(s,r=document)=>[...r.querySelectorAll(s)];
const burger=$('.burger');if(burger)burger.addEventListener('click',()=>{const o=document.body.classList.toggle('menu-open');burger.setAttribute('aria-expanded',o)});
// gallery + lightbox
const g=$('.gallery');if(g){const imgs=JSON.parse(g.dataset.images||'[]'),main=$('.main-img',g),lb=$('.lightbox'),lbImg=$('img',lb);let cur=0;
 const show=i=>{cur=(i+imgs.length)%imgs.length;if(!lb.hidden)lbImg.src=imgs[cur];};
 $$('.thumb',g).forEach(t=>t.addEventListener('click',()=>{cur=+t.dataset.i;$('img',main).src=t.dataset.src;main.dataset.i=cur;$$('.thumb',g).forEach(x=>x.classList.toggle('on',x===t))}));
 if(imgs.length){main.addEventListener('click',()=>{lb.hidden=false;lbImg.src=imgs[cur];document.body.style.overflow='hidden'});
 const close=()=>{lb.hidden=true;document.body.style.overflow=''};$('.lb-close',lb).onclick=close;lb.addEventListener('click',e=>{if(e.target===lb)close()});
 $('.lb-prev',lb).onclick=()=>show(cur-1);$('.lb-next',lb).onclick=()=>show(cur+1);if(imgs.length<2){$('.lb-prev',lb).hidden=$('.lb-next',lb).hidden=true}
 document.addEventListener('keydown',e=>{if(lb.hidden)return;if(e.key==='Escape')close();if(e.key==='ArrowLeft')show(cur-1);if(e.key==='ArrowRight')show(cur+1)})}}
// category sort + stock filter
const grid=$('.grid.sortable'),sel=$('select.sort'),only=$('.only-stock');
if(grid&&sel){const cards=$$('.card',grid);const apply=()=>{const v=sel.value;const a=[...cards];
 if(v==='price')a.sort((x,y)=>(+x.dataset.price||1e12)-(+y.dataset.price||1e12));if(v==='-price')a.sort((x,y)=>(+y.dataset.price)-(+x.dataset.price));
 if(v==='name')a.sort((x,y)=>x.dataset.name.localeCompare(y.dataset.name,'ru'));if(v==='new')a.sort((x,y)=>y.dataset.date.localeCompare(x.dataset.date));
 a.forEach(c=>{c.hidden=only&&only.checked&&c.dataset.stock==='0';grid.appendChild(c)})};sel.addEventListener('change',apply);if(only)only.addEventListener('change',apply)}
// home: random products from the whole catalogue
const rg=$('.random-grid');if(rg){const n=+rg.dataset.count||10;let pool=null;const esc=s=>String(s||'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
 const draw=()=>{const a=pool.filter(x=>!/no-photo/.test(x.i));for(let i=a.length-1;i>0;i--){const j=Math.floor(Math.random()*(i+1));[a[i],a[j]]=[a[j],a[i]]}
  rg.innerHTML=a.slice(0,n).map(it=>'<a class="card" href="'+esc(it.u)+'"><span class="card-img"><img loading="lazy" src="'+esc(it.i)+'" alt="'+esc(it.t)+'" width="480" height="480"></span><span class="card-body"><span class="card-title">'+esc(it.t)+'</span><span class="card-price">'+(it.p?'<span class="price">'+esc(it.p)+'</span>':'<span class="price ask">Цена по запросу</span>')+'</span></span></a>').join('')};
 const load=()=>pool?Promise.resolve():fetch('/search.json').then(r=>r.json()).then(d=>{pool=d});
 load().then(draw).catch(()=>{});const sb=$('.shuffle');if(sb)sb.addEventListener('click',()=>load().then(draw))}
// search
const out=$('#sr');if(out){const q=(new URLSearchParams(location.search).get('q')||'').trim();const input=$('.search input');if(input)input.value=q;
 const cnt=$('#sr-count');if(!q){cnt.textContent='Введите название товара, бренд или артикул.';return}
 fetch('/search.json').then(r=>r.json()).then(items=>{const words=q.toLowerCase().split(/\s+/).filter(Boolean);
  const hits=items.map(it=>{const t=it.t.toLowerCase(),h=(t+' '+it.s+' '+it.c+' '+it.d).toLowerCase();if(!words.every(w=>h.includes(w)))return null;
   return [words.reduce((s,w)=>s+(t.includes(w)?2:0)+(it.s.toLowerCase()===w?5:0),0),it]}).filter(Boolean).sort((a,b)=>b[0]-a[0]).map(x=>x[1]);
  const esc=s=>String(s||'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
  cnt.textContent=hits.length?('Найдено: '+hits.length):'Ничего не найдено по запросу «'+q+'». Попробуйте другое слово или посмотрите каталог.';
  out.innerHTML=hits.slice(0,120).map(it=>'<a class="card" href="'+esc(it.u)+'"><span class="card-img"><img loading="lazy" src="'+esc(it.i)+'" alt=""></span><span class="card-body"><span class="card-title">'+esc(it.t)+'</span><span class="card-price">'+(it.p?'<span class="price">'+esc(it.p)+'</span>':'')+'</span></span></a>').join('')})}
})();
"""

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--serve", action="store_true", help="preview on http://localhost:8000 after building")
    args = ap.parse_args()
    build()
    if args.serve:
        import functools, http.server
        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=DIST)
        print("preview: http://localhost:8000  (Ctrl+C to stop)")
        http.server.ThreadingHTTPServer(("", 8000), handler).serve_forever()
