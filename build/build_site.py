#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Kouta Deals — shop page builder.

Builds site/index.html plus site/img/*.jpg from:
  sheet.tsv   product data exported from the Google Sheet
  photos/     the permanent photo bank

Photos are written as SEPARATE files (not embedded), so they can be served at
high resolution and the phone only downloads what is on screen.

Usage:  python3 build_shop.py [outdir]      (default: site)
"""
import os, re, sys, html, glob, shutil, collections, unicodedata, datetime, subprocess
from urllib.parse import quote
from PIL import Image, ImageOps, ImageDraw, ImageFont

import json as _json, urllib.request as _url

HERE   = os.path.dirname(os.path.abspath(__file__))
SHEET  = os.path.join(HERE, "sheet.tsv")
PHOTOS = os.environ.get("KD_PHOTOS") or os.path.join(HERE, "photos")
OUT    = os.path.abspath(os.path.join(HERE, sys.argv[1] if len(sys.argv) > 1 else "."))
IMGDIR = os.path.join(OUT, "img")
MANIFEST = os.path.join(HERE, "manifest.json")

# where the sheet is read from when this runs on GitHub
SHEET_URL    = os.environ.get("KD_SHEET_URL", "")
SHEET_SECRET = os.environ.get("KD_SHEET_SECRET", "")

def load_manifest():
    try:
        with open(MANIFEST, encoding="utf-8") as f:
            m = _json.load(f)
        return m.get("products", {}), m.get("tiles", {})
    except Exception:
        return {}, {}

MAN_PRODUCTS, MAN_TILES = load_manifest()

# a product that was renamed in the Sheet keeps its published photos: new key -> old key
RENAMED = {
    u"Lot de 10 Cuill\u00e8res dor\u00e9es paillet\u00e9es \u00e0 manche orn\u00e9|": u"Lot de 10 Cuill\u00e8res dor\u00e9es paillet\u00e9es \u00e0 manche orn\u00e9*|",
    u"Lot de 10 Couteaux dor\u00e9s paillet\u00e9s \u00e0 manche orn\u00e9|": u"Lot de 10 Couteaux dor\u00e9s paillet\u00e9s \u00e0 manche orn\u00e9*|",
    u"Pyjama gris apr\u00e8s-ski|HI&BYE": u"Pyjama gris apr\u00e9s-ski|HI&BYE",
    u"Lot de 2 paires de chaussettes cosy \u2013 Blanc \u00e0 \u00e9toiles marine|Primark": u"Lot de 2 paires de chaussettes cosy  \u2013 Blanc \u00e0 \u00e9toiles marine|Primark",
    u"Pantoufles Esprit|Esprit": u"Pantoufles|Esprit",
    u"Pantoufles Undiz|Undiz": u"Pantoufles|Undiz",
    u"Glitter shower eyeshadow 05|Kiko": u"glitter shower eyeshadow 05|Kiko",
    u"Leggings scrunch|Calzedonia": u"leggings scrunch|Calzedonia",
    u"Pyjama long canal\u00e9 doux rouge|HI&BYE": u"Pyjama long canal\u00e9 doux rouge, taille M|HI&BYE",
}

# removed or renamed products: the old page sends visitors to the new page / category
REDIRECT_PAGES = [
    ("crazy-90s-matte-liquid-lip-colour-06-magenta-rhythm-kiko", "p", "rouge-l-vres-liquide-mat-magenta-kiko", u"Rouge \u00e0 l\u00e8vres liquide mat magenta"),
    ("lot-de-3-serpilli-res-en-microfibre-shiny-48-68-cm-shiny", "r", "maison", u"Maison & Cuisine"),
    ("pantoufles-esprit", "p", "pantoufles-esprit-esprit", u"Pantoufles Esprit"),
    ("pantoufles-undiz", "p", "pantoufles-undiz-undiz", u"Pantoufles Undiz"),
    ("pyjama-long-canal-doux-rouge-taille-m-hi-bye", "p", "pyjama-long-canal-doux-rouge-hi-bye", u"Pyjama long canal\u00e9 doux rouge"),
]

def man_get(style, brand):
    k = style + "|" + brand
    return MAN_PRODUCTS.get(k) or MAN_PRODUCTS.get(RENAMED.get(k, ""))

# Google Analytics 4 tag: once, right after <meta charset>, in the <head> of every page
GTAG = (u'<!-- Google tag (gtag.js) -->\n'
        u'<script async src="https://www.googletagmanager.com/gtag/js?id=G-P6JRHWL50B"></script>\n'
        u'<script>\n'
        u'  window.dataLayer = window.dataLayer || [];\n'
        u'  function gtag(){dataLayer.push(arguments);}\n'
        u"  gtag('js', new Date());\n"
        u"  gtag('config', 'G-P6JRHWL50B');\n"
        u'</script>\n')

def with_gtag(html):
    m = u'<meta charset="utf-8">\n'
    return html.replace(m, m + GTAG, 1)

def fetch_rows():
    """live sheet when running on GitHub; the local copy when running here"""
    if not SHEET_URL:
        return None
    body = _json.dumps({"secret": SHEET_SECRET, "action": "read"}).encode()
    req  = _url.Request(SHEET_URL, data=body, headers={"Content-Type": "application/json"})
    with _url.urlopen(req, timeout=120) as r:
        data = _json.loads(r.read().decode())
    if not data.get("ok"):
        raise SystemExit("sheet read failed: %s" % data.get("error"))
    head = ["category","marque","stock","style","tailles","saison","matiere",
            "c1","c2","c3","c4","ancien","prix","cur","photos","descr"]
    out = []
    for row in data["rows"]:
        row = list(row) + [""] * (len(head) - len(row))
        out.append(dict(zip(head, row)))
    return out

def fetch_reassort():
    """pieces the owner ticked "Reassort possible" in the Sheet (live, when running on GitHub).
    A failure never stops the build: the button is simply not shown."""
    if not SHEET_URL:
        return set()
    try:
        body = _json.dumps({"secret": SHEET_SECRET, "action": "reassort"}).encode()
        req  = _url.Request(SHEET_URL, data=body, headers={"Content-Type": "application/json"})
        with _url.urlopen(req, timeout=120) as r:
            data = _json.loads(r.read().decode())
        if not data.get("ok"):
            print("Reassort: the Sheet refused (%s)" % data.get("error"))
            return set()
        return set((norm(a), norm(b)) for a, b in data.get("rows", []))
    except Exception as ex:
        print("Reassort: could not read the Sheet (%s)" % ex)
        return set()

def reassort_href(name, brand, label):
    msg = (u"Bonjour Kouta Deals !\nJe souhaite \u00eatre pr\u00e9venue quand cet article revient :\n\n"
           u"%s%s\n%s\n\nMerci !" % (name, (u" \u2014 " + brand) if brand else "", label)).rstrip()
    return "https://wa.me/%s?text=%s" % (WA, quote(msg))

HARR_L = '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M10 3L5 8l5 5"/></svg>'
HARR_R = '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M6 3l5 5-5 5"/></svg>'
NEWS_MAX = 8                   # how many pieces "Nouveautés" shows
PACK_RE  = re.compile(r"\b(lots?|packs?|sets?)\b", re.I)   # a title with one of these words is a pack
PACK_NOT = re.compile(r"\bsets?\s+(de\s+table|barbecue)\b", re.I)   # ...except these (not packs)

SOLD_MAX = 20                  # sold pieces kept on the page, per category

# Categories where the shopper can filter by size.  Add a category name here
# (exactly as it is written in the Sheet) to switch the size filter on for it.
SIZE_FILTER_CATS = ["Nuit & Cocooning"]

BIG_W,  BIG_Q  = 1000, 82      # main photo / what a thumbnail swaps in
THUMB_W, THUMB_Q = 220, 78     # the small strip under the photo
TILE_W, TILE_Q = 700, 80       # category menu cover

WA   = "212661793236"          # WhatsApp number the order is sent to
WA3  = "+212 661 793 236"
SITE = "https://koutadeals.com"
SHARE_TXT = (u"D\u00e9couvrez la boutique Kouta Deals : de jolies trouvailles \u00e0 petits prix, "
             u"livraison gratuite \u00e0 Essaouira !\n" + SITE)
INSTAGRAM_URL = "https://www.instagram.com/koutadeals/"
FACEBOOK_URL = "https://www.facebook.com/profile.php?id=61564806513855"                  # the Facebook page link goes here, the icon appears with it
SOC_IG = ('<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" '
          'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
          '<rect x="3.5" y="3.5" width="17" height="17" rx="5"/><circle cx="12" cy="12" r="4"/>'
          '<circle cx="17.2" cy="6.8" r="0.9" fill="currentColor" stroke="none"/></svg>')
SOC_FB = ('<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">'
          '<path d="M13.5 21v-7.6h2.6l.4-3h-3V8.5c0-.9.3-1.5 1.5-1.5h1.6V4.3c-.3 0-1.2-.1-2.3-.1-2.3 0-3.8 1.4-3.8 3.9v2.3H7.9v3h2.6V21h3z"/></svg>')

def social_html():
    out = ('<div class="social">\n    <a href="%s" target="_blank" rel="noopener" '
           'aria-label="Instagram @koutadeals">%s</a>\n' % (INSTAGRAM_URL, SOC_IG))
    if FACEBOOK_URL:
        out += ('    <a href="%s" target="_blank" rel="noopener" aria-label="Facebook">%s</a>\n'
                % (FACEBOOK_URL, SOC_FB))
    return out + '  </div>\n'

SHARE_ICON = ('<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" '
              'stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" '
              'aria-hidden="true"><circle cx="18" cy="5" r="2.6"/>'
              '<circle cx="6" cy="12" r="2.6"/><circle cx="18" cy="19" r="2.6"/>'
              '<line x1="8.3" y1="10.8" x2="15.7" y2="6.2"/>'
              '<line x1="8.3" y1="13.2" x2="15.7" y2="17.8"/></svg>')
SHARE_IMG = "share-2.jpg"          # the picture WhatsApp shows for the link
SHARE_V   = "1"                  # bump when the picture changes (forces a refresh)
SHARE_PHOTOS = [                 # the five products on that picture, left to right
    "Pyjama Charliniz_Undiz_1.jpg",
    "Collants transparents Amour_Calzedonia_1.jpg",
    "Gloss repulpant à la teinte 490 Berry Jolie_L’Oreal_1.jpg",
    "Torchon de cuisine Gourmandise_Douceur d'intérieur_1.jpg",
    "Pack chaussettes_Women_s Secret_1.jpg",
]
COVERS = os.path.join(HERE, "covers.tsv")   # optional: category <TAB> style name

# photos confirmed to be phone screenshots rather than product shots
SKIP_PHOTOS = {
    "Holiday Premi\u00e8re Iconic Masterpiece Blush_Kiko.png",
    "Tongs_Havaianas.PNG",
    "Tongs_Havaianas (1).PNG",
    "Tongs_Havaianas (2).PNG",
    "Tongs_Havaianas_1.PNG",
}
# ---------------------------------------------------------------- aisles
# The sheet keeps its own categories, untouched.  This table only decides
# how they are gathered on the home page.  A category that is not named
# here simply keeps an aisle of its own, so nothing can go missing.
FAMILIES = [
    {"key": "nuit",        "title": "Nuit & Cocooning",
     "cats": ["Nuit & Cocooning"],
     "subs": [("pyjamas", "Pyjamas femme", "pyjama")]},
    {"key": "dessous",     "title": "Dessous & Lingerie",
     "cats": ["Dessous & Lingerie", "Collants & bas", "Chaussettes"],
     "subs": [("lingerie",    "Lingerie",        ["Dessous & Lingerie"]),
              ("collants",    "Collants & bas",  ["Collants & bas"]),
              ("chaussettes", "Chaussettes",     ["Chaussettes"])]},
    {"key": "mode",        "title": "Mode",
     "cats": ["Mode", "Sport & Fitness"],
     "subs": [("mode",  "Mode",            ["Mode"]),
              ("sport", "Sport & fitness", ["Sport & Fitness"])]},
    {"key": "chaussures",  "title": "Chaussures & chaussons",
     "cats": ["L'Univers Chaussures"]},
    {"key": "maison",      "title": "Maison & Cuisine",
     "cats": ["Maison", "Cuisine"],
     "cover": "Cuisine",
     "tag": "L'art de recevoir, le charme du quotidien",
     "subs": [("cuisine", "Cuisine",           None),
              ("table",   "Arts de la table",  None),
              ("decor",   "D\u00e9coration",  None),
              ("linge",   "Linge de maison",  None),
              ("deco",    "Entretien & d\u00e9co",  None)]},
    {"key": "beaute",      "title": "Beaut\u00e9 & Maquillage",
     "cats": ["Beaut\u00e9 & Maquillage"]},
    {"key": "enfants",     "title": "Enfants",
     "cats": ["Enfants"]},
    {"key": "voyage",      "title": "Voyage & Plage",
     "cats": ["Voyage & Bagages", "Plage & Piscine"],
     "subs": [("voyage", "Voyage & bagages", ["Voyage & Bagages"]),
              ("plage",  "Plage & piscine",  ["Plage & Piscine"])]},
]

# Maison & Cuisine is split by what a piece is actually for, read from its
# own name.  Table first, then kitchen work, and whatever is neither is
# upkeep or decoration.
MC_TABLE = ("assiette", "couvert", "couteau", "cuillere", "fourchette",
            "nappe", "set de table", "sets de table", "porte serviette", "saliere",
            "poivriere", "verre", "carafe", "tasse", "mug", "plateau",
            "chemin de table", "sous verre", "dessous de plat")
MC_CUISINE = ("tablier", "torchon", "gant", "manique", "moule",
              "pot a oignon", "pot a ail", "grattoir", "gobelet", "boite de rangement", "boites de rangement", "papier cuisson", "brochette", "barbecue", "cocktail",
              "casserole", "poele", "spatule", "fouet", "saladier",
              "planche a decouper", "passoire", "econome", "ouvre boite",
              "tire bouchon", "bouilloire", "cafetiere", "theiere",
              "ustensile", "rouleau a patisserie", "balance de cuisine",
              "robot de cuisine", "mixeur", "rape", "louche")

def fold(s):
    s = unicodedata.normalize("NFD", (s or "").lower())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9]+", " ", s).strip()

def mc_sub(name):
    f = fold(name)
    for k in MC_TABLE:
        if re.search(r"\b" + k, f):
            return "table"
    for k in MC_CUISINE:
        if re.search(r"\b" + k, f):
            return "cuisine"
    for k in ("boite decorative", "cadre"):
        if re.search(r"\b" + k, f):
            return "decor"
    if re.search(r"\b(drap|serviette)", f):
        return "linge"
    return "deco"

ALL_SEASONS = "toutes saisons"
SEASONS = [("été", "Été"), ("demi-saison", "Demi-saison"), ("hiver", "Hiver")]

# ---------------------------------------------------------------- helpers
def norm(s):
    return re.sub(r"[^a-z0-9]+", "", (s or "").lower())

def srank(v):
    v = (v or "").strip().lower()
    if v == ALL_SEASONS:
        return -1
    for i, (k, _) in enumerate(SEASONS):
        if v == k:
            return i
    return len(SEASONS)

def sizes_of(cell):
    """Whatever Kaoutar typed IS the size, shown exactly as typed.
    Only a COMMA creates several choices.  'S, M, L' -> three options;
    '37-42', 'M/L', '38', 'Taille unique', '130 x 160 cm' -> one option."""
    cell = (cell or "").strip()
    if not cell:
        return []                       # empty -> no size, quantity only
    parts = [p.strip() for p in cell.split(",") if p.strip()]
    seen, out = set(), []
    for p in parts:
        k = p.casefold()
        if k not in seen:
            seen.add(k)
            # 90b -> 90B, m -> M, xl -> XL;  "Taille unique" is left alone
            out.append(p.upper() if (" " not in p and len(p) <= 4) else p)
    return out

def e(s):
    return html.escape(str(s if s is not None else ""), quote=True)

# ---------------------------------------------------------------- read data
def fetch_covers():
    """The Sheet's "Manage categories" tab, live, when running on GitHub.
    Returns a list of [category, hide, cover photo, phrase], or None when the
    Sheet cannot be reached, so the old file can take over."""
    if not SHEET_URL:
        return None
    body = _json.dumps({"secret": SHEET_SECRET, "action": "covers"}).encode()
    req  = _url.Request(SHEET_URL, data=body, headers={"Content-Type": "application/json"})
    try:
        with _url.urlopen(req, timeout=120) as r:
            data = _json.loads(r.read().decode())
    except Exception as e:
        print("Manage categories: could not read the Sheet (%s)" % e)
        return None
    if not data.get("ok"):
        print("Manage categories: the Sheet refused (%s)" % data.get("error"))
        return None
    return data.get("rows") or []

def read_covers():
    """category -> (cover style name, phrase), from the Sheet's Manage categories
    tab.  build/covers.tsv is only a spare, used when the Sheet is out of reach."""
    cov, tag = {}, {}
    rows = fetch_covers()
    if rows is None:
        if not os.path.exists(COVERS):
            return cov, tag
        rows = []
        with open(COVERS, encoding="utf-8") as f:
            for line in f:
                p = line.rstrip("\n").split("\t")
                p += [""] * (3 - len(p))
                rows.append([p[0], "", p[1], p[2]])   # the file has no "hide" column
    for r in rows:
        r = [str(x or "").strip() for x in list(r) + [""] * 4][:4]
        if not r[0]:
            continue
        if r[2]:
            cov[r[0]] = r[2]
        if r[3]:
            tag[r[0]] = r[3]
    return cov, tag

AVIS_MAX = 200                 # reviews kept in the page (the page shows the newest ones, a button shows the rest)

AVIS_TICK = ('<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M8 0a8 8 0 100 16A8 8'
             ' 0 008 0zm-1 11.5L3.5 8 4.9 6.6 7 8.7l4.1-4.1 1.4 1.4L7 11.5z"/></svg>')

AVIS_WA = ("Bonjour Kouta Deals ! Voici mon avis :\n\n"
           "Ma note : ___ / 5\n"
           "Mon pr\u00e9nom : ___\n"
           "Ma ville : ___\n"
           "Mon message : ___")

def fetch_avis():
    """The Sheet's "Avis" tab, live.  A row is
    [date, note, prenom, ville, texte, produit, verifie, publier, memo]."""
    if not SHEET_URL:
        return []
    body = _json.dumps({"secret": SHEET_SECRET, "action": "avis"}).encode()
    req  = _url.Request(SHEET_URL, data=body, headers={"Content-Type": "application/json"})
    try:
        with _url.urlopen(req, timeout=120) as r:
            data = _json.loads(r.read().decode())
    except Exception as ex:
        print("Avis: could not read the Sheet (%s)" % ex)
        return []
    if not data.get("ok"):
        print("Avis: the Sheet refused (%s)" % data.get("error"))
        return []
    return data.get("rows") or []

def _avis_when(s):
    """dd/mm/yyyy -> a sortable tuple; anything unreadable sorts last."""
    m = re.match(r"\s*(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{2,4})\s*$", s or "")
    if not m:
        return (0, 0, 0)
    d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if y < 100:
        y += 2000
    return (y, mo, d)

AVIS_MOIS = ("janvier", "f\u00e9vrier", "mars", "avril", "mai", "juin", "juillet",
             "ao\u00fbt", "septembre", "octobre", "novembre", "d\u00e9cembre")

def _avis_month(s):
    """dd/mm/yyyy -> 'novembre 2026'.  Kaoutar wants the month, not the day:
    it still proves the review is recent, and it ages far more gracefully."""
    y, mo, _d = _avis_when(s)
    if not y or not (1 <= mo <= 12):
        return ""
    return "%s %d" % (AVIS_MOIS[mo - 1], y)

def _avis_stars(n):
    out = '<span class="stars">' + "&#9733;" * n
    if n < 5:
        out += '<span class="off">' + "&#9733;" * (5 - n) + "</span>"
    return out + "</span>"

def avis_shots_js(shots):
    """the product photos a live review may need, as a small JS object"""
    return _json.dumps(dict((k, [v[0], v[1], v[2]]) for k, v in shots.items()),
                       ensure_ascii=True)

def build_avis(rows, shots):
    """The "Elles parlent de nous" block.  The section is always on the page
    now: the invitation to write has to be visible even when nothing has been
    published yet.  The reviews below are only what the page starts with --
    the page then reads the live ones at each visit."""
    keep = []
    for r in rows:
        r = [str(x or "").strip() for x in list(r) + [""] * 10][:10]
        if r[7].upper() != "X":          # column H, Publier
            continue
        if not r[4] or not r[2]:         # a review needs a text and a first name
            continue
        try:
            n = int(re.sub(r"[^0-9]", "", r[1]) or "5")
        except ValueError:
            n = 5
        n = max(1, min(5, n))
        keep.append(dict(when=_avis_when(r[0]), n=n, who=r[2], city=r[3],
                         text=r[4], prod=r[5], ver=(r[6].upper() == "X"),
                         photo=r[9], mois=_avis_month(r[0])))
    keep.sort(key=lambda a: a["when"], reverse=True)
    keep = keep[:AVIS_MAX]

    if keep:
        avg   = sum(a["n"] for a in keep) / float(len(keep))
        note  = ("%.1f" % avg).replace(".0", "").replace(".", ",")
        cnt   = "%d avis publi%s" % (len(keep), "\u00e9s" if len(keep) > 1 else "\u00e9")
        score = ('<div class="score">%s<span class="n">%s</span>'
                 '<span class="c">sur %s</span></div>'
                 % (_avis_stars(int(round(avg))), note, cnt))
        sub   = "Quelques mots de celles qui nous ont fait confiance"
    else:
        score = '<div class="score" hidden></div>'
        sub   = "Vous avez command&eacute; chez nous&nbsp;? Votre avis nous aiderait beaucoup."

    cards = []
    for a in keep:
        shot = ""
        hit  = shots.get(norm(a["prod"])) if a["prod"] else None
        if hit:
            shot = ('<div class="aprod"><img src="%s" alt="%s" loading="lazy" width="50" height="66">'
                    '<div><div class="pn">%s</div><div class="pp">%s</div></div></div>'
                    % (hit[1], e(hit[2] + " \u2013 Kouta Deals"), e(hit[0]), e(hit[2])))
        pic   = ('<div class="aphoto"><img src="%s" alt="Photo envoy\u00e9e par une cliente \u2013 Kouta Deals" loading="lazy"></div>'
                 % e(a["photo"])) if a["photo"] else ""
        badge = ('<span class="aver">%s Achat v&eacute;rifi&eacute;</span>' % AVIS_TICK) if a["ver"] else ""
        under = " \u00b7 ".join(x for x in (a["city"], a["mois"]) if x)
        city  = ('<span>%s</span>' % e(under)) if under else ""
        text  = "<br>".join(e(p) for p in a["text"].splitlines() if p.strip())
        cards.append('<article class="acard">%s<p class="q">%s</p>%s%s'
                     '<div class="afoot"><div class="aname">%s%s</div>%s</div></article>'
                     % (_avis_stars(a["n"]), text, pic, shot, e(a["who"]), city, badge))

    return ('<section class="avis" id="avisSec">\n'
            '  <div class="avishead">\n'
            '    <p class="eyebrow">Avis clientes</p>\n'
            '    <h2>Elles parlent de nous</h2>\n'
            '    <p class="sub" id="avisSub">%s</p>\n'
            '    %s\n'
            '  </div>\n'
            '  <div class="agrid">\n%s\n  </div>\n'
            '  <div class="avisfoot">\n'
            '    <a class="sharebtn" href="p/avis.html">Partager un avis</a>\n'
            '    <p>Votre message arrive directement &agrave; Kouta Deals.<br>'
            'Nous le publions apr&egrave;s lecture.</p>\n'
            '  </div>\n'
            '</section>\n'
            % (sub, score, "\n".join(cards)))

def read_sheet():
    rows = []
    with open(SHEET, encoding="utf-8") as f:
        head = f.readline().rstrip("\n").split("\t")
        for line in f:
            if not line.strip():
                continue
            cells = line.rstrip("\n").split("\t")
            cells += [""] * (len(head) - len(cells))
            rows.append(dict(zip(head, cells)))
    return rows

def index_photos():
    """stem(normalised) -> list of file paths, hero first."""
    files = []
    for ext in ("jpg", "jpeg", "png", "webp", "avif", "JPG", "JPEG", "PNG", "WEBP"):
        files += glob.glob(os.path.join(PHOTOS, "*." + ext))
    return sorted(set(files))

def index_used():
    """Photos already filed away in photos/_used (they are kept for good)."""
    files = []
    for ext in ("jpg", "jpeg", "png", "webp", "avif", "JPG", "JPEG", "PNG", "WEBP"):
        files += glob.glob(os.path.join(PHOTOS, "_used", "*." + ext))
    return sorted(set(files))

def _words(s):
    s = unicodedata.normalize("NFD", (s or "").lower())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.findall(r"[a-z0-9]+", s)

def match_used(style, brand, files):
    """Last resort, for a product that found no photo at all: photos filed
    away earlier whose name is the product name with only the brand written
    in too (e.g. "Soutien-gorge ... Women'secret BEAUTIFUL ..." for the product
    "Soutien-gorge ... BEAUTIFUL ...").  Nothing else may differ."""
    sw = _words(style)
    if not sw:
        return []
    allowed = set(_words(brand))
    hits = []
    for f in files:
        stem = os.path.splitext(os.path.basename(f))[0]
        # the name part is everything before the last "_<number>"
        m = re.match(r"^(.*)_(\d+)$", stem)
        if not m:
            continue
        tw = _words(m.group(1))
        j, ok = 0, True
        for w in sw:
            while j < len(tw) and tw[j] != w and tw[j] in allowed:
                j += 1
            if j >= len(tw) or tw[j] != w:
                ok = False
                break
            j += 1
        if not ok:
            continue
        if all(w in allowed for w in tw[j:]) and (j < len(tw) or True):
            hits.append(f)
    if hits:
        def is_hero(p):
            return os.path.splitext(os.path.basename(p))[0].endswith("_1")
        hits.sort(key=lambda p: (not is_hero(p), os.path.basename(p).lower()))
    return hits

STYLES_N  = []        # every product name, normalised, longest first
STYLE_DUP = set()     # names used by more than one product
USED_FILES = []       # photos already filed away, for the last-resort match

def money_num(s):
    """The number inside a price cell, however it was typed.
    '1,200' and '3 500' and '1.200' -> 1200 / 3500 / 1200;
    '99,50' -> 99.5;  'MAD' or empty -> "".
    A separator followed by exactly three digits is a thousands separator,
    anything else is the decimal point."""
    t = re.sub(r"[^0-9.,]", "", s or "")
    if not re.search(r"\d", t):
        return ""
    m = re.search(r"[.,](\d+)$", t)
    if m:
        head, tail = re.sub(r"[.,]", "", t[:m.start()]), m.group(1)
        t = (head + tail) if (len(tail) == 3 and head) else (head + "." + tail)
    else:
        t = re.sub(r"[.,]", "", t)
    try:
        v = float(t)
    except ValueError:
        return ""
    return str(int(v)) if v == int(v) else ("%.2f" % v)

def old_price_html(anc, prix, cur):
    """left: the old price crossed out.  right: the green badge.  ("", "") when
    there is no real discount"""
    def num(s):
        try:
            return float(money_num(s) or 0)
        except Exception:
            return 0.0
    a, p = num(anc), num(prix)
    if not anc or a <= p or p <= 0:
        return "", ""
    left = "<s>%s %s</s>" % (e(anc), e(cur))
    off  = int(round((1 - p / a) * 100))
    right = ("<em class=\"off\">-%d&nbsp;%%</em>" % off) if off >= 1 else ""
    return left, right

def match_photos(style, brand, files):
    """The photos of ONE product.  The longest product name wins, and when
    two products share a name the brand must appear in the file name."""
    sn = norm(style)
    bn = norm(brand)
    if not sn:
        return []
    longer = [s for s in STYLES_N if len(s) > len(sn) and s.startswith(sn)]
    hits = []
    for f in files:
        stem = norm(os.path.splitext(os.path.basename(f))[0])
        if not stem.startswith(sn):
            continue
        if any(stem.startswith(s) for s in longer):
            continue                 # it belongs to a longer product name
        if sn in STYLE_DUP and not (bn and stem[len(sn):].startswith(bn)):
            continue                 # two products share this name
        hits.append(f)
    if hits:
        def is_hero(p):
            stem = os.path.splitext(os.path.basename(p))[0]
            return stem.endswith("_1")
        hits.sort(key=lambda p: (not is_hero(p), os.path.basename(p).lower()))
        return hits
    return []

# ---------------------------------------------------------------- images
def slug(s, n=60):
    s = re.sub(r"[^A-Za-z0-9]+", "-", (s or "")).strip("-").lower()
    return (s[:n] or "x").strip("-")

_written = {}
def emit(src, width, quality, suffix):
    """Resize src into IMGDIR, return the relative href. Cached per (src,suffix)."""
    key = (src, suffix)
    if key in _written:
        return _written[key]
    base = slug(os.path.splitext(os.path.basename(src))[0])
    name = "%s%s.jpg" % (base, suffix)
    i = 2
    while os.path.exists(os.path.join(IMGDIR, name)) and _written.get((name,)) != src:
        name = "%s-%d%s.jpg" % (base, i, suffix); i += 1
    _written[(name,)] = src
    href_existing = "img/" + name
    if os.path.exists(os.path.join(IMGDIR, name)) and not os.path.exists(src):
        _written[key] = href_existing
        return href_existing
    im = Image.open(src)
    im = ImageOps.exif_transpose(im)
    if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
        # transparent source (webp/png): flatten onto white, never black
        im = im.convert("RGBA")
        bg = Image.new("RGB", im.size, (255, 255, 255))
        bg.paste(im, mask=im.split()[-1])
        im = bg
    elif im.mode not in ("RGB", "L"):
        im = im.convert("RGB")
    if im.width > width:
        h = round(im.height * width / im.width)
        im = im.resize((width, h), Image.LANCZOS)
    im.save(os.path.join(IMGDIR, name), "JPEG",
            quality=quality, optimize=True, progressive=True)
    href = "img/" + name
    _written[key] = href
    return href

CARD_W, CARD_Q = 800, 78         # the photo shown on a card: light WebP, 800 px wide at most
def card_img(href):
    """A lighter WebP copy (<= 800 px wide) of a published photo, used for the card.
    The original JPEG is never touched; it is still what a thumbnail click shows."""
    if not href or not href.endswith(".jpg"):
        return href
    src = os.path.join(OUT, href)
    name = os.path.splitext(os.path.basename(href))[0] + "-c.webp"
    dst = os.path.join(IMGDIR, name)
    if not os.path.exists(dst):
        if not os.path.exists(src):
            return href
        try:
            im = Image.open(src)
            im = ImageOps.exif_transpose(im)
            if im.mode not in ("RGB", "L"):
                im = im.convert("RGB")
            if im.width > CARD_W:
                im = im.resize((CARD_W, round(im.height * CARD_W / im.width)), Image.LANCZOS)
            im.save(dst, "WEBP", quality=CARD_Q, method=6)
        except Exception as ex:
            print("card image skipped (%s): %s" % (href, ex))
            return href
    return "img/" + name

def lite(href, q=72):
    """Same picture, same size, as a WebP next to the JPEG (small thumbnails, aisle tiles)."""
    if not href or not href.endswith(".jpg"):
        return href
    name = os.path.splitext(os.path.basename(href))[0] + ".webp"
    dst = os.path.join(IMGDIR, name)
    if not os.path.exists(dst):
        src = os.path.join(OUT, href)
        if not os.path.exists(src):
            return href
        try:
            im = Image.open(src)
            if im.mode not in ("RGB", "L"):
                im = im.convert("RGB")
            im.save(dst, "WEBP", quality=q, method=6)
        except Exception as ex:
            print("webp skipped (%s): %s" % (href, ex))
            return href
    return "img/" + name

# ---------------------------------------------------------------- build
# ---------------------------------------------------------------- share card
CAL = "/usr/share/fonts/truetype/crosextra/Caladea-%s.ttf"

def _cal(style, size):
    try:
        return ImageFont.truetype(CAL % style, size)
    except OSError:
        return ImageFont.load_default(size)

def _fill(path, w, h):
    """cover-crop a photo to exactly w x h"""
    im = Image.open(path)
    if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
        im = im.convert("RGBA")
        bg = Image.new("RGB", im.size, (255, 255, 255))
        bg.paste(im, mask=im.split()[-1])
        im = bg
    im = im.convert("RGB")
    sw, sh = im.size
    sc = max(w / float(sw), h / float(sh))
    im = im.resize((max(1, int(sw * sc + .5)), max(1, int(sh * sc + .5))), Image.LANCZOS)
    nw, nh = im.size
    return im.crop(((nw - w) // 2, (nh - h) // 2, (nw - w) // 2 + w, (nh - h) // 2 + h))

def _centred(d, cx, y, txt, font, col, track=0):
    if track:
        ws = [d.textlength(c, font=font) for c in txt]
        x = cx - (sum(ws) + track * (len(txt) - 1)) / 2.0
        for c, cw in zip(txt, ws):
            d.text((x, y), c, font=font, fill=col)
            x += cw + track
    else:
        d.text((cx - d.textlength(txt, font=font) / 2.0, y), txt, font=font, fill=col)

def write_share_card(outdir):
    """The picture WhatsApp (and Facebook, Messenger...) shows for the link."""
    _dst0 = os.path.join(outdir, SHARE_IMG)
    if os.path.exists(_dst0):          # the finished picture is kept in the repository
        return _dst0
    W, H = 1200, 630
    BG, GOLD, DEEP, MUTED = (251, 246, 241), (176, 141, 87), (58, 47, 42), (138, 120, 109)
    im = Image.new("RGB", (W, H), BG)
    d  = ImageDraw.Draw(im)
    cx = W // 2
    _centred(d, cx, 86, u"KOUTA DEALS", _cal("Regular", 62), DEEP, track=8)
    d.line([(cx - 150, 182), (cx + 150, 182)], fill=GOLD, width=2)
    _centred(d, cx, 206, u"Iconic · Chic · Timeless", _cal("Italic", 27), GOLD)

    pics = [os.path.join(PHOTOS, n) for n in SHARE_PHOTOS]
    pics = [p for p in pics if os.path.exists(p)]
    if len(pics) < 5:                      # a photo was renamed: fall back to the bank
        have = set(pics)
        for p in sorted(glob.glob(os.path.join(PHOTOS, "*"))):
            if len(pics) >= 5:
                break
            if (p not in have and os.path.isfile(p)
                    and os.path.basename(p) not in SKIP_PHOTOS):
                pics.append(p)
    pics = pics[:5]
    gap  = 10
    sw   = (W - 80 - gap * (len(pics) - 1)) // max(1, len(pics))
    y    = 286
    for i, p in enumerate(pics):
        im.paste(_fill(p, sw, sw), (40 + i * (sw + gap), y))
    _centred(d, cx, y + sw + 28, u"koutadeals.com", _cal("Regular", 24), MUTED, track=1)

    dst = os.path.join(outdir, SHARE_IMG)
    im.save(dst, "JPEG", quality=88, optimize=True)
    return dst



TILES_USED = {}

# ---------------------------------------------------------------- "Pyjamas femme"
PYJ_TITLE = u"Pyjamas femme \u00e0 Essaouira, livr\u00e9s partout au Maroc"
PYJ_INTRO = (u"Bienvenue dans la rubrique pyjamas femme de Kouta Deals, boutique en ligne bas\u00e9e \u00e0 Essaouira, qui livre partout au Maroc. "
    u"Vous trouverez ici une s\u00e9lection de pyjamas de marques pr\u00e9sentes dans nos fiches\u00a0: {brands}. "
    u"Pyjamas longs ou courts, en coton, en viscose, en polaire ou en angorina, pour l\u2019\u00e9t\u00e9 comme pour l\u2019hiver\u00a0: "
    u"chaque mod\u00e8le est pr\u00e9sent\u00e9 avec ses photos, sa taille et son prix. "
    u"La plupart de nos pi\u00e8ces sont uniques ou en tr\u00e8s petite quantit\u00e9\u00a0: quand un pyjama vous plaît, ne tardez pas. "
    u"La livraison est gratuite \u00e0 Essaouira\u00a0; partout ailleurs au Maroc, elle est offerte d\u00e8s 1\u00a0500\u00a0DH d\u2019achat, sinon elle co\u00fbte 45\u00a0DH. "
    u"Le paiement se fait en esp\u00e8ces ou par virement. "
    u"Vous pouvez commander directement sur le site, en ajoutant vos pyjamas \u00e0 votre commande, ou nous \u00e9crire sur WhatsApp. "
    u"Retrouvez ci-dessous les pyjamas femme actuellement disponibles\u00a0; les articles d\u00e9j\u00e0 vendus ne sont pas affich\u00e9s.")

def pyj_brands(its):
    """the brands really present in the available pyjama cards, most pieces first"""
    cnt, shown = collections.Counter(), {}
    for i in its:
        b = (i.get("brand") or "").strip()
        if not b:
            continue
        k = re.sub(r"[^a-z0-9]+", "", fold(b))
        cnt[k] += 1
        shown.setdefault(k, u"Women'secret" if k == "womenssecret" else b)
    ks = sorted(cnt, key=lambda k: (-cnt[k], shown[k].lower()))
    names = [shown[k] for k in ks]
    if len(names) > 1:
        return u", ".join(names[:-1]) + u" et " + names[-1]
    return names[0] if names else u"Kouta Deals"

def main():
    rows   = fetch_rows() or read_sheet()
    files  = index_photos()
    USED_FILES[:] = index_used()
    covers, taglines = read_covers()

    os.makedirs(IMGDIR, exist_ok=True)   # never wipe: published images stay

    items, problems = [], []
    REASS = fetch_reassort()

    # product names, so one product cannot take another product photos
    _real = {}
    for _r in rows:
        _s = (_r.get("style") or "").strip()
        if _s:
            _real.setdefault(norm(_s), _s)
    _count = collections.Counter(norm((_r.get("style") or "").strip()) for _r in rows)
    _count.pop("", None)
    STYLES_N[:] = sorted(_real.keys(), key=len, reverse=True)
    STYLE_DUP.clear()
    STYLE_DUP.update(n for n, c in _count.items() if c > 1)
    for n, c in sorted(_count.items()):
        if c > 1:
            problems.append("same product name used by %d products: %s" % (c, _real[n]))
    for n in STYLES_N:
        for s in STYLES_N:
            if s != n and s.startswith(n):
                problems.append("the name %s is the beginning of %s" % (_real[n], _real[s]))
                break

    for r in rows:
        cat   = (r.get("category") or "").strip()
        stock = (r.get("stock") or "").strip()
        style = (r.get("style") or "").strip()
        brand = (r.get("marque") or "").strip()
        if not style:
            continue
        if not cat:
            problems.append("no category: %s" % style);            continue
        sold    = (stock == "0")
        stock_n = "" if sold else (stock if stock.isdigit() else "")
        pics = match_photos(style, brand, files)
        if not pics and not man_get(style, brand):
            pics = match_used(style, brand, USED_FILES)
        # skip photos confirmed by eye to be phone screenshots; only flag the rest
        keep = []
        for pth in pics:
            base = os.path.basename(pth)
            if base in SKIP_PHOTOS:
                problems.append("phone screenshot skipped: %s" % base)
                continue
            try:
                w, h = Image.open(pth).size
                if h and w and h / float(w) > 2.1:
                    problems.append("very tall photo, check it is not a screenshot: %s" % base)
            except Exception:
                pass
            keep.append(pth)
        pics = keep or pics
        ready = man_get(style, brand)    # already published images
        if not pics and not ready:
            problems.append("NO PHOTO: %s" % style);                continue
        if pics:
            stem = os.path.splitext(os.path.basename(pics[0]))[0]
            if not stem.endswith("_1"):
                problems.append("no _1 hero photo: %s" % style)
        prix = (r.get("prix") or "").strip()
        cur  = (r.get("cur") or "").strip() or "MAD"   # blank cell -> MAD
        if cur.upper() == "MAD":
            cur = "DH"                                 # shown as DH on the shop
        old_html, off_html = old_price_html((r.get("ancien") or "").strip(), prix, cur)
        tal   = (r.get("tailles") or "").strip()
        sizes = sizes_of(tal)
        note  = "" if (sizes or tal.lower() in ("", "unique", "taille unique", "u")) else tal
        items.append(dict(
            cat=cat, brand=brand, name=style, note=note, stock=stock_n,
            sizes=sizes,
            season=(r.get("saison") or "").strip(),
            price=money_num(prix), label=("%s %s" % (prix, cur) if prix else ""),
            old=old_html, off=off_html,
            descr=(r.get("descr") or "").strip()[:400],
            sold=sold, rowno=len(items),
            reass=(sold and (norm(style), norm(brand)) in REASS),
            pics=pics, ready=ready))

    # category order: biggest first, first-seen as tie-break
    cnt  = collections.Counter(i["cat"] for i in items if not i["sold"])
    seen = []
    for i in items:
        if i["cat"] not in seen:
            seen.append(i["cat"])
    order = {c: n for n, c in enumerate(seen)}
    cats  = sorted(set(i["cat"] for i in items), key=lambda c: (-cnt[c], order[c]))

    # season order inside a category; sold ones always after, newest first
    items.sort(key=lambda i: (i["sold"], cats.index(i["cat"]),
                              -i["rowno"] if i["sold"] else srank(i["season"]),
                              i["name"].lower()))

    # only the last SOLD_MAX sold pieces of each category stay on the page.
    # nothing is deleted anywhere: the sheet row and the photos are untouched,
    # the card is simply not printed.
    keep, nsold = [], collections.Counter()
    for i in items:
        if i["sold"]:
            nsold[i["cat"]] += 1
            if nsold[i["cat"]] > SOLD_MAX:
                continue
        keep.append(i)
    dropped = len(items) - len(keep)
    if dropped:
        problems.append("%d older sold pieces are kept in the sheet but not shown" % dropped)
    items = keep

    # ---- the aisles: which family, and which shelf inside it
    fams = [dict(F) for F in FAMILIES]
    cat2fam = {}
    for fi, F in enumerate(fams):
        for c in F["cats"]:
            cat2fam[c] = fi
    for c in cats:                 # a category the table does not know
        if c not in cat2fam:       # keeps an aisle of its own
            cat2fam[c] = len(fams)
            fams.append({"key": slug(c), "title": c[:1].upper() + c[1:], "cats": [c]})
    for it in items:
        F = fams[cat2fam[it["cat"]]]
        it["fam"] = F["key"]
        sub = ""
        for (sk, _st, sc) in F.get("subs") or []:
            if sc is None:
                sub = mc_sub(it["name"])
                break
            if isinstance(sc, str):
                if sc in fold(it["name"]):
                    sub = sk
                    break
                continue
            if it["cat"] in sc:
                sub = sk
                break
        it["sub"] = sub
    for F in fams:
        F["navail"] = sum(1 for i in items if i["fam"] == F["key"] and not i["sold"])

    # ---- the cover photo of every category (the family takes the first one)
    for n, c in enumerate(cats):
        want  = covers.get(c, "")
        first, pic = None, None
        if want:
            w = norm(want)
            # 1. an exact photo file
            for i in items:
                if i["cat"] != c:
                    continue
                for pth in i["pics"]:
                    if norm(os.path.splitext(os.path.basename(pth))[0]) == w:
                        first, pic = i, pth
                        break
                if pic:
                    break
            # 2. otherwise a style name (also matches "style_brand_1" spellings)
            if first is None:
                cand = [i for i in items
                        if i["cat"] == c and w.startswith(norm(i["name"]))]
                if cand:
                    first = max(cand, key=lambda i: len(norm(i["name"])))
            if first is None:
                problems.append("cover photo not found in %s: %r" % (c, want))
        if first is None:
            first = next((i for i in items if i["cat"] == c and not i["sold"]),
                         next(i for i in items if i["cat"] == c))
        if pic or first["pics"]:
            href = emit(pic or first["pics"][0], TILE_W, TILE_Q, "-tile")
        else:
            href = MAN_TILES.get(c) or (first["ready"]["big"][0] if first.get("ready") else "")
        TILES_USED[c] = href

    # ---- one card per aisle, with a small button for each shelf
    tiles = []
    for F in fams:
        if not F["navail"]:
            problems.append("%s has no piece available: its card is not shown" % F["title"])
            continue
        lead = F["cats"][0]
        href = TILES_USED.get(F.get("cover") or lead, "")
        sub  = F.get("tag") or taglines.get(lead, "")
        chips = ""
        for (sk, st, _sc) in F.get("subs") or []:
            if not any(i["fam"] == F["key"] and i["sub"] == sk and not i["sold"] for i in items):
                continue
            chips += ('<a class="tsub" href="#/r/%s/%s">%s</a>'
                      % (F["key"], sk, e(st)))
        tiles.append(
            '<div class="tilewrap">\n'
            '  <a class="tilelink" href="#/r/%s" aria-label="%s"></a>\n'
            '  <span class="tshot"><img src="%s" alt="%s" loading="lazy" width="700" height="525"></span>\n'
            '  <span class="tmeta"><span class="tname">%s</span>'
            '<span class="tnum">%s</span></span>\n'
            '%s'
            '  <span class="tgo" aria-hidden="true">&rsaquo;</span>\n'
            '</div>' % (F["key"], e(F["title"]), lite(href, 78), e(F["title"] + " \u2013 Kouta Deals"), e(F["title"]), e(sub),
                        ('  <div class="tsubs">%s</div>\n' % chips) if chips else ""))

    # ---- a short address for every product, used by the share link
    taken = {}
    for it in items:
        s = slug(it["name"] + "-" + it["brand"])
        if s in taken:
            taken[s] += 1
            s = "%s-%d" % (s, taken[s])
        else:
            taken[s] = 1
        it["slug"] = s

    # ---- product cards
    cards = []
    for it in items:
        rank = srank(it["season"])
        sea  = "*" if rank == -1 else (SEASONS[rank][1] if 0 <= rank < len(SEASONS) else "")
        # already published photos first, then any new originals, never losing either
        rd    = it["ready"] or {}
        rbig  = list(rd.get("big") or [])
        rthm  = list(rd.get("thumb") or []) or rbig
        pairs = [(b, rthm[n] if n < len(rthm) else b) for n, b in enumerate(rbig)]
        have  = set(b for b, _ in pairs)
        for p in it["pics"]:
            b = emit(p, BIG_W, BIG_Q, "")
            t = emit(p, THUMB_W, THUMB_Q, "-t")
            if b not in have:
                pairs.append((b, t)); have.add(b)
        big = [b for b, _ in pairs]
        thm = [t for _, t in pairs]
        it["_big"], it["_thm"] = big, thm

        gal = ""
        if len(big) > 1:
            for n, (b, t) in enumerate(zip(big, thm)):
                galt = it["name"] + " \u2013 Kouta Deals" + ("" if n == 0 else " \u2013 photo %d" % (n + 1))
                gal += ('<button class="th%s" data-src="%s" aria-label="Photo %d">'
                        '<img src="%s" alt="%s" loading="lazy" decoding="async" width="56" height="74">'
                        '</button>' % (" on" if n == 0 else "", card_img(b) if n == 0 else b, n + 1, lite(t) if t != b else card_img(b), e(galt)))

        qty = ('<div class="qty%s"><button type="button" class="qb" data-dec aria-label="Moins">&minus;</button>'
               '<span data-qty>1</span>'
               '<button type="button" class="qb" data-inc aria-label="Plus">+</button></div>')
        if it["sizes"]:
            opts = "".join('<option value="%s">%s</option>' % (e(s), e(s)) for s in it["sizes"])
            sz = ('<div class="opts">'
                  '<label class="sz"><span>%s</span><select data-size>%s</select></label>'
                  '%s</div>'
                  % ("Taille" if len(it["sizes"]) == 1 else "Tailles", opts, qty % ""))
        else:
            lab = e(it["note"]) if it["note"] else "Quantit&eacute;"
            sz = ('<div class="opts"><label class="sz solo"><span>%s</span></label>%s</div>'
                  % (lab, qty % " solo"))

        dsc   = it["descr"]
        dattr = (' data-descr="%s"' % e(dsc).replace("\n", "&#10;")) if dsc else ""
        more  = '\n    <button class="more" type="button">En savoir plus</button>' if dsc else ""

        sold  = it["sold"]
        scls  = " sold" if sold else ""
        sattr = ' data-sold="1"' if sold else ""
        stick = '\n    <span class="soldtag">Vendu</span>' if sold else ""
        reass = "" if sold else '<p class="reass">Livraison gratuite &agrave; Essaouira &middot; ailleurs au Maroc&nbsp;: offerte d&egrave;s 1&nbsp;500&nbsp;DH, sinon 45&nbsp;DH &middot; Paiement esp&egrave;ces ou virement</p>'
        tail  = ('<p class="soldline">Vendu</p>' if sold else
                 '<button class="pick" aria-pressed="false"><span>Ajouter</span></button>')
        if sold and it.get("reass"):
            tail += ('\n    <a class="alertbtn" href="%s" target="_blank" rel="noopener">'
                     'M&rsquo;avertir quand il revient</a>'
                     % e(reassort_href(it["name"], it["brand"], it["label"])))

        cards.append(
            '<article class="card%s" data-cat="%s" data-fam="%s" data-sub="%s" data-season="%s"\n'
            '         data-name="%s" data-brand="%s" data-stock="%s"\n'
            '         data-price="%s" data-label="%s" data-slug="%s"%s%s>\n'
            '  <div class="shot"><img src="%s" alt="%s" loading="lazy" decoding="async" width="800" height="1067">%s\n'
            '    <button class="shr" type="button" aria-label="Partager cet article">%s</button>\n'
            '    <span class="tick" aria-hidden="true">&#10003;</span></div>\n'
            '  <div class="gallery">%s</div>\n'
            '  <div class="meta">\n'
            '    <p class="brand">%s</p>\n'
            '    <h3>%s</h3>%s\n'
            '    %s\n'
            '    <p class="smax" data-max hidden>Stock limit&eacute;&nbsp;: quantit&eacute; maximale atteinte.</p>\n'
            '    <p class="price"><span class="pL">%s</span>'
            '<b>%s</b><span class="pR">%s</span></p>\n'
            '    %s\n'
            '    %s\n'
            '  </div>\n'
            '</article>'
            % (scls, e(it["cat"]), e(it["fam"]), e(it["sub"]), e(sea),
               e(it["name"]), e(it["brand"]), e(it["stock"]),
               e(it["price"]), e(it["label"]), e(it["slug"]), dattr, sattr,
               card_img(big[0]), e(it["name"] + " \u2013 Kouta Deals"), stick, SHARE_ICON,
               gal, e(it["brand"]), e(it["name"]), more, ("" if sold else sz),
               it["old"], e(it["label"]), it["off"], reass, tail))

    # ---- the reviews, read live from the Sheet's Avis tab
    avis_shots = {}
    for it in items:
        thm = it.get("_thm") or it.get("_big") or []
        if thm:
            avis_shots[norm(it["name"])] = (it["brand"], (card_img(it["_big"][0]) if thm[0] == it["_big"][0] else lite(thm[0])), it["name"])
    try:
        avis_html = build_avis(fetch_avis(), avis_shots)
    except Exception as ex:
        print("Avis: not shown (%s)" % ex)
        avis_html = ""
    if avis_html:
        print("Avis: %d review(s) on the home page" % avis_html.count('class="acard"'))

    # an address shared before the aisles existed still lands in the right place
    legacy = []
    for c in cats:
        F = fams[cat2fam[c]]
        sb = ""
        for (sk, _st, sc) in F.get("subs") or []:
            if sc and not isinstance(sc, str) and c in sc:
                sb = sk
        legacy.append(F["key"] + ("/" + sb if sb else ""))

    # ---- home page: the newest pieces, then the packs.  Sold pieces never appear.
    def _mini(it):
        return ('<a class="mini" href="#/p/%s"><span class="mph"><img src="%s" alt="%s" '
                'loading="lazy" width="150" height="200"></span>'
                '<span class="mnm">%s</span><span class="mpr">%s</span></a>'
                % (e(it["slug"]), e(card_img(it["_big"][0]) if (not it.get("_thm") or it["_thm"][0] == it["_big"][0]) else lite(it["_thm"][0])),
                   e(it["name"] + " \u2013 Kouta Deals"), e(it["name"]), e(it["label"])))
    _avail = [i for i in items if not i["sold"] and i.get("_big")]
    _news  = sorted(_avail, key=lambda i: -i["rowno"])[:NEWS_MAX]
    _in_news = set(i["slug"] for i in _news)
    # an item shown in "Nouveautés" is not repeated in "Packs & bonnes affaires"
    _packs = sorted([i for i in _avail if PACK_RE.search(i["name"]) and not PACK_NOT.search(i["name"])
                     and i["slug"] not in _in_news], key=lambda i: -i["rowno"])
    news_html = ""
    for _id, _title, _list in (("news", "Nouveaut&eacute;s", _news),
                               ("packs", "Packs &amp; bonnes affaires", _packs)):
        if _list:
            news_html += ('    <section class="hsec" id="%s">\n      <h2 class="htitle">%s</h2>\n'
                          '      <div class="hwrap">\n'
                          '        <button class="harr hl" type="button" aria-label="Pr&eacute;c&eacute;dents" hidden>%s</button>\n'
                          '        <div class="hrow">%s</div>\n'
                          '        <button class="harr hr" type="button" aria-label="Suivants" hidden>%s</button>\n'
                          '      </div>\n    </section>\n'
                          % (_id, _title, HARR_L, "".join(_mini(i) for i in _list), HARR_R))

    pyj_items = [i for i in items if i["fam"] == "nuit" and i["sub"] == "pyjamas"
                 and not i["sold"] and i.get("_big")]
    pyj_intro = PYJ_INTRO.format(brands=pyj_brands(pyj_items))
    pyj_html  = '<h2>%s</h2>\n<p>%s</p>' % (e(PYJ_TITLE), e(pyj_intro))
    page = TEMPLATE.replace("{{NEWS}}", news_html) \
                   .replace("{{PYJINTRO}}", pyj_html) \
                   .replace("{{TILES}}", "\n".join(tiles)) \
                   .replace("{{CARDS}}", "\n".join(cards)) \
                   .replace("{{FAMS}}",   _json.dumps(
                        [{"k": F["key"], "t": F["title"],
                          "s": [{"k": sk, "t": st} for (sk, st, _sc) in (F.get("subs") or [])
                                if any(i["fam"] == F["key"] and i["sub"] == sk for i in items)]}
                         for F in fams], ensure_ascii=False)) \
                   .replace("{{LEGACY}}", _json.dumps(legacy, ensure_ascii=False)) \
                   .replace("{{SZFAMS}}", _json.dumps(
                        sorted(set(fams[cat2fam[c]]["key"] for c in SIZE_FILTER_CATS
                                   if c in cat2fam)), ensure_ascii=False)) \
                   .replace("{{AVIS}}", avis_html) \
                   .replace("{{STORY}}", STORY_BLOCK) \
                   .replace("{{HOWTO}}", HOWTO_BLOCK) \
                   .replace("{{SHOTS}}", avis_shots_js(avis_shots)) \
                   .replace("{{API}}",  SHEET_URL) \
                   .replace("{{WA}}",    WA) \
                   .replace("{{WA3}}",   WA3) \
                   .replace("{{SHARE}}", quote(SHARE_TXT, safe="")) \
                   .replace("{{SOCIAL}}", social_html()) \
                   .replace("{{OGIMG}}", SITE + "/" + SHARE_IMG) \
                   .replace("{{SITE}}",  SITE)

    page = page.replace('src="img/kouta-histoire.jpg"', 'src="%s"' % lite("img/kouta-histoire.jpg", 80))
    with open(os.path.join(OUT, "index.html"), "w", encoding="utf-8") as f:
        f.write(with_gtag(page))
    open(os.path.join(OUT, ".nojekyll"), "w").close()

    # ---- one small page per product, so a shared link carries its own photo
    pdir = os.path.join(OUT, "p")
    shutil.rmtree(pdir, ignore_errors=True)
    sitemap_urls = [SITE + "/"]
    for it in items:
        if not it.get("slug") or not it["_big"]:
            continue
        title = it["name"] + ((" \u2014 " + it["brand"]) if it["brand"] else "")
        bits  = [it["label"]] if it["label"] else []
        if it["descr"]:
            bits.append(it["descr"])
        desc  = (" \u00b7 ".join(bits) or "Kouta Deals")[:200]
        _sh   = re.sub(r"\s+", " ", it["descr"] or "").strip()
        if len(_sh) > 90:
            _sh = _sh[:90].rsplit(" ", 1)[0].rstrip(" ,.;:!?-") + "\u2026"
        _sh   = _sh.rstrip(" .")
        mdesc = it["name"] + ((". " + _sh) if _sh else "")
        mdesc += ("" if mdesc.endswith("\u2026") else ".") + " Livraison gratuite \u00e0 Essaouira \u00b7 ailleurs au Maroc : offerte d\u00e8s 1\u00a0500\u00a0DH, sinon 45\u00a0DH."

        go    = SITE + "/#/p/" + it["slug"]
        here  = os.path.join(pdir, it["slug"])
        os.makedirs(here, exist_ok=True)
        purl = SITE + "/p/" + it["slug"] + "/"
        ld = ""
        if it["price"]:
            prod = {"@context": "https://schema.org", "@type": "Product",
                    "name": it["name"],
                    "image": [SITE + "/" + b for b in it["_big"]],
                    "description": it["descr"] or it["name"],
                    "url": purl,
                    "offers": {"@type": "Offer", "url": purl,
                               "priceCurrency": "MAD", "price": it["price"],
                               "availability": "https://schema.org/" + ("OutOfStock" if it["sold"] else "InStock")}}
            if it["brand"]:
                prod["brand"] = {"@type": "Brand", "name": it["brand"]}
            ld = ('<script type="application/ld+json">%s</script>\n'
                  % _json.dumps(prod, ensure_ascii=False).replace("</", "<\\/"))
        with open(os.path.join(here, "index.html"), "w", encoding="utf-8") as f:
            f.write(with_gtag(PRODUCT_PAGE.format(
                title=e(title), desc=e(desc), mdesc=e(mdesc),
                url=e(purl), jsonld=ld,
                img=e(SITE + "/" + it["_big"][0]), alt=e(it["name"]),
                imgcard=e(SITE + "/" + card_img(it["_big"][0])),
                descr=e(it["descr"]),
                price=e(it["label"]), go=e(go), gojs=_json.dumps(go))))
        sitemap_urls.append(purl)
    # ---- the "Pyjamas femme" page: text for Google, visitors go on to the shop shelf
    if pyj_items:
        _pd = os.path.join(OUT, "pyjamas-femme")
        shutil.rmtree(_pd, ignore_errors=True)
        os.makedirs(_pd, exist_ok=True)
        _purl = SITE + "/pyjamas-femme/"
        _go   = SITE + "/#/r/nuit/pyjamas"
        _lst, _ld = "", []
        for _n, _it in enumerate(sorted(pyj_items, key=lambda i: -i["rowno"]), 1):
            _im = card_img(_it["_big"][0]) if (not _it.get("_thm") or _it["_thm"][0] == _it["_big"][0]) else lite(_it["_thm"][0])
            _lst += ('<li><a href="%s/p/%s/"><img src="/%s" alt="%s" loading="lazy" width="150" height="200">'
                     '<span>%s</span><span>%s</span></a></li>\n'
                     % (SITE, e(_it["slug"]), e(_im), e(_it["name"] + " \u2013 Kouta Deals"),
                        e(_it["name"] + ((" \u2014 " + _it["brand"]) if _it["brand"] else "")), e(_it["label"])))
            _ld.append({"@type": "ListItem", "position": _n, "url": SITE + "/p/" + _it["slug"] + "/", "name": _it["name"]})
        _jl = {"@context": "https://schema.org", "@type": "CollectionPage", "name": PYJ_TITLE, "url": _purl,
               "mainEntity": {"@type": "ItemList", "itemListElement": _ld}}
        _mdesc = (u"Pyjamas femme " + pyj_brands(pyj_items) + u" \u00e0 Essaouira. Livraison gratuite \u00e0 Essaouira \u00b7 ailleurs au Maroc\u00a0: offerte d\u00e8s 1\u00a0500\u00a0DH, sinon 45\u00a0DH. Commande sur le site ou sur WhatsApp.")
        with open(os.path.join(_pd, "index.html"), "w", encoding="utf-8") as f:
            f.write(with_gtag(PYJ_PAGE.format(
                title=e(PYJ_TITLE), mdesc=e(_mdesc), url=e(_purl),
                img=e(SITE + "/" + pyj_items[0]["_big"][0]),
                jsonld=_json.dumps(_jl, ensure_ascii=False).replace("</", "<\\/"),
                intro=e(pyj_intro), items=_lst, go=e(_go), gojs=_json.dumps(_go))))
        sitemap_urls.append(_purl)
    # ---- the old sock page (renamed product) sends visitors to its new page
    _old, _new = "chaussettes-cocooning-skeachers", "chaussettes-hautes-cocooning-grosse-maille-torsad-e-gris-chi"
    if any(it.get("slug") == _new and it["_big"] for it in items) and not os.path.exists(os.path.join(pdir, _old)):
        os.makedirs(os.path.join(pdir, _old), exist_ok=True)
        _tgt = SITE + "/p/" + _new + "/"
        with open(os.path.join(pdir, _old, "index.html"), "w", encoding="utf-8") as f:
            f.write(with_gtag('<!doctype html>\n<html lang="fr"><head><meta charset="utf-8">\n'
                '<meta name="viewport" content="width=device-width,initial-scale=1">\n'
                '<title>Chaussettes hautes cocooning \u2014 Skechers \u00b7 Kouta Deals</title>\n'
                '<link rel="canonical" href="' + _tgt + '">\n'
                '<meta http-equiv="refresh" content="0; url=' + _tgt + '">\n'
                '<script>location.replace(' + _json.dumps(SITE + "/#/p/" + _new) + ');</script>\n'
                '</head><body><p><a href="' + _tgt + '">Voir la fiche</a></p></body></html>\n'))
    # ---- pages of removed or renamed products send visitors on
    for _old, _kind, _new, _lab in REDIRECT_PAGES:
        if os.path.exists(os.path.join(pdir, _old)):
            continue
        if _kind == "p":
            if not any(it.get("slug") == _new and it["_big"] for it in items):
                continue
            _tgt = SITE + "/p/" + _new + "/"
            _go  = SITE + "/#/p/" + _new
        else:
            _tgt = SITE + "/"
            _go  = SITE + "/#/r/" + _new
        os.makedirs(os.path.join(pdir, _old), exist_ok=True)
        with open(os.path.join(pdir, _old, "index.html"), "w", encoding="utf-8") as f:
            f.write(with_gtag('<!doctype html>\n<html lang="fr"><head><meta charset="utf-8">\n'
                '<meta name="viewport" content="width=device-width,initial-scale=1">\n'
                '<title>' + e(_lab) + ' \u00b7 Kouta Deals</title>\n'
                '<meta name="robots" content="noindex,follow">\n'
                '<link rel="canonical" href="' + _tgt + '">\n'
                '<meta http-equiv="refresh" content="0; url=' + (_tgt if _kind == "p" else _go) + '">\n'
                '<script>location.replace(' + _json.dumps(_go) + ');</script>\n'
                '</head><body><p><a href="' + _go + '">Voir la boutique Kouta Deals</a></p></body></html>\n'))
    # ---- the page a customer writes her review on
    os.makedirs(pdir, exist_ok=True)
    with open(os.path.join(pdir, "avis.html"), "w", encoding="utf-8") as f:
        f.write(with_gtag(AVIS_PAGE.replace("{{API}}", SHEET_URL)))

    # ---- the long "Notre histoire" page
    with open(os.path.join(pdir, "histoire.html"), "w", encoding="utf-8") as f:
        f.write(with_gtag(STORY_PAGE))

    sitemap_urls += [SITE + "/p/histoire.html"]
    today = datetime.date.today().isoformat()
    with open(os.path.join(OUT, "sitemap.xml"), "w", encoding="utf-8") as f:
        f.write('<?xml version="1.0" encoding="UTF-8"?>\n'
                '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
                + "".join("  <url><loc>%s</loc><lastmod>%s</lastmod></url>\n" % (e(u), today)
                          for u in sitemap_urls)
                + '</urlset>\n')
    with open(os.path.join(OUT, "robots.txt"), "w", encoding="utf-8") as f:
        f.write("User-agent: *\nAllow: /\n\nSitemap: %s/sitemap.xml\n" % SITE)
    # the shop workflow only commits a fixed list of paths: stage these two as well
    try:
        subprocess.run(["git", "add", "sitemap.xml", "robots.txt", "pyjamas-femme"], cwd=OUT, check=False,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass

    if all(os.path.exists(os.path.join(PHOTOS, n)) for n in SHARE_PHOTOS):
        write_share_card(OUT)            # only when the five share photos are there

    # ---- keep the two indexes the app and the next build rely on
    man = {"products": {}, "tiles": {}}
    for it in items:
        key = it["name"] + "|" + it["brand"]
        man["products"][key] = {"big": it["_big"], "thumb": it["_thm"]}
    man["tiles"] = dict(TILES_USED)
    with open(MANIFEST, "w", encoding="utf-8") as f:
        _json.dump(man, f, ensure_ascii=False, indent=0)

    pj = {}
    for key, v in man["products"].items():
        pj[key.lower()] = [SITE + "/" + u for u in v["big"]]
    os.makedirs(os.path.join(OUT, "panel"), exist_ok=True)
    with open(os.path.join(OUT, "panel", "photos.json"), "w", encoding="utf-8") as f:
        _json.dump(pj, f, ensure_ascii=False, separators=(",", ":"))

    nimg  = len(os.listdir(IMGDIR))
    hbyte = os.path.getsize(os.path.join(OUT, "index.html"))
    ibyte = sum(os.path.getsize(os.path.join(IMGDIR, f)) for f in os.listdir(IMGDIR))
    print("models          : %d" % len(items))
    print("categories      : %s" % ", ".join("%s (%d)" % (c, cnt[c]) for c in cats))
    print("image files     : %d  (%.1f MB)" % (nimg, ibyte / 1e6))
    print("index.html      : %.0f KB" % (hbyte / 1024))
    if problems:
        print("\nflagged:")
        for p in problems:
            print("  - " + p)


PRODUCT_PAGE = u"""<!doctype html>
<html lang="fr">
<head>
<meta charset="utf-8">
<link rel="icon" href="/favicon.ico" sizes="any">
<link rel="icon" type="image/png" sizes="32x32" href="/favicon-32.png">
<link rel="icon" type="image/png" sizes="192x192" href="/favicon-192.png">
<link rel="apple-touch-icon" href="/apple-touch-icon.png">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title} &middot; Kouta Deals</title>
<meta name="description" content="{mdesc}">
<link rel="canonical" href="{url}">
<meta property="og:type" content="product">
<meta property="og:site_name" content="Kouta Deals">
<meta property="og:title" content="{title}">
<meta property="og:description" content="{desc}">
<meta property="og:url" content="{url}">
<meta property="og:locale" content="fr_FR">
<meta property="og:image" content="{img}">
<meta property="og:image:secure_url" content="{img}">
<meta property="og:image:type" content="image/jpeg">
<meta property="og:image:width" content="1000">
<meta property="og:image:height" content="1333">
<meta property="og:image:alt" content="{alt}">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="{title}">
<meta name="twitter:description" content="{desc}">
<meta name="twitter:image" content="{img}">
{jsonld}<script>if(!/bot|crawl|spider|slurp|facebookexternalhit|whatsapp|preview/i.test(navigator.userAgent))location.replace({gojs});</script>
<noscript><meta http-equiv="refresh" content="0; url={go}"></noscript>
<style>body{{margin:0;background:#FBF6F1;color:#3E322C;padding:40px 24px;
  font-family:Georgia,"Times New Roman",serif;text-align:center}}
a{{color:#B08D57}} img{{max-width:100%;height:auto;max-height:70vh}}</style>
</head>
<body>
<h1 style="font-size:1.3em;font-weight:normal">{title}</h1>
<p><img src="{imgcard}" alt="{alt} &ndash; Kouta Deals" width="800" height="1067"></p>
<p>{price}</p>
<p>{descr}</p>
<p>Livraison gratuite &agrave; Essaouira &middot; ailleurs au Maroc&nbsp;: offerte d&egrave;s 1&nbsp;500&nbsp;DH, sinon 45&nbsp;DH.</p>
<p><a href="{go}">Voir sur Kouta Deals</a></p>
</body>
</html>
"""

PYJ_PAGE = u"""<!doctype html>
<html lang="fr">
<head>
<meta charset="utf-8">
<link rel="icon" href="/favicon.ico" sizes="any">
<link rel="icon" type="image/png" sizes="32x32" href="/favicon-32.png">
<link rel="icon" type="image/png" sizes="192x192" href="/favicon-192.png">
<link rel="apple-touch-icon" href="/apple-touch-icon.png">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title} &middot; Kouta Deals</title>
<meta name="description" content="{mdesc}">
<link rel="canonical" href="{url}">
<meta property="og:type" content="website">
<meta property="og:site_name" content="Kouta Deals">
<meta property="og:title" content="{title}">
<meta property="og:description" content="{mdesc}">
<meta property="og:url" content="{url}">
<meta property="og:locale" content="fr_FR">
<meta property="og:image" content="{img}">
<meta name="twitter:card" content="summary_large_image">
<script type="application/ld+json">{jsonld}</script>
<script>if(!/bot|crawl|spider|slurp|facebookexternalhit|whatsapp|preview/i.test(navigator.userAgent))location.replace({gojs});</script>
<noscript><meta http-equiv="refresh" content="0; url={go}"></noscript>
<style>body{{margin:0;background:#FBF6F1;color:#3E322C;padding:40px 24px;
  font-family:Georgia,"Times New Roman",serif;text-align:center}}
a{{color:#B08D57}} p{{max-width:640px;margin:0 auto 1em;text-align:left;line-height:1.7}}
ul{{list-style:none;margin:24px auto;padding:0;display:flex;flex-wrap:wrap;gap:16px;justify-content:center;max-width:900px}}
li{{width:150px}} li a{{display:block;text-decoration:none;color:#3E322C;font-size:.85em}}
li img{{width:150px;height:200px;object-fit:cover;display:block;margin-bottom:6px}}
li span{{display:block}}</style>
</head>
<body>
<h1 style="font-size:1.4em;font-weight:normal">{title}</h1>
<p>{intro}</p>
<ul>
{items}</ul>
<p style="text-align:center"><a href="{go}">Voir tous les pyjamas sur Kouta Deals</a></p>
</body>
</html>
"""

HOWTO_BLOCK = """<section class="howto">
  <div class="howhead">
    <p class="eyebrow">Commander</p>
    <h2>Comment commander&nbsp;?</h2>
    <p class="sub">Faites votre s&eacute;lection sur Kouta Deals, puis retrouvez-nous sur
    WhatsApp pour finaliser votre commande&nbsp;!</p>
  </div>
  <div class="steps">
    <div class="step"><span class="n">1</span><h3>Choisissez vos articles</h3><p>Parcourez nos cat&eacute;gories, regardez les photos et s&eacute;lectionnez la taille ou les options propos&eacute;es, lorsqu&rsquo;il y en&nbsp;a.</p></div>
    <div class="step"><span class="n">2</span><h3>Ajoutez-les au panier</h3><p>Choisissez la quantit&eacute; souhait&eacute;e et appuyez sur &laquo;&nbsp;Ajouter&nbsp;&raquo;. Vous pouvez ensuite continuer vos achats.</p></div>
    <div class="step"><span class="n">3</span><h3>V&eacute;rifiez votre s&eacute;lection</h3><p>Appuyez sur &laquo;&nbsp;Voir ma commande&nbsp;&raquo; en bas de l&rsquo;&eacute;cran pour retrouver vos articles et le total. Retirez un article si n&eacute;cessaire.</p></div>
    <div class="step"><span class="n">4</span><h3>Envoyez votre commande</h3><p>Appuyez sur &laquo;&nbsp;Envoyer ma commande sur WhatsApp&nbsp;&raquo;. Une fois WhatsApp ouvert, envoyez le message pour nous transmettre votre s&eacute;lection.</p></div>
  </div>
  <div class="howfoot">
    <div class="howbox">
      <p class="t">Moyens de paiement</p>
      <p>Nous acceptons le paiement en esp&egrave;ces ou par virement bancaire.</p>
    </div>
    <div class="howbox">
      <p class="t">Besoin d&rsquo;aide&nbsp;?</p>
      <p>Une question sur un article ou sur votre commande&nbsp;?</p>
      <a class="wa" href="https://wa.me/212661793236" target="_blank" rel="noopener"><svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M12 3C6.98 3 3 6.58 3 11c0 2.3 1.08 4.36 2.82 5.8L5 21l4.3-1.7c.85.23 1.75.35 2.7.35 5.02 0 9-3.58 9-8s-3.98-8-9-8z"/></svg> Nous &eacute;crire</a>
    </div>
  </div>
</section>
"""

STORY_PAGE = r"""<!doctype html>
<html lang="fr">
<head>
<meta charset="utf-8">
<link rel="icon" href="/favicon.ico" sizes="any">
<link rel="icon" type="image/png" sizes="32x32" href="/favicon-32.png">
<link rel="icon" type="image/png" sizes="192x192" href="/favicon-192.png">
<link rel="apple-touch-icon" href="/apple-touch-icon.png">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>Kouta Deals &mdash; Notre histoire</title>
<meta name="description" content="Kouta Deals, c'est une histoire personnelle devenue une aventure &agrave; partager.">
<meta name="theme-color" content="#FBF6F1">
<link rel="canonical" href="https://koutadeals.com/p/histoire.html">
<meta property="og:type" content="article">
<meta property="og:site_name" content="Kouta Deals">
<meta property="og:title" content="Kouta Deals - Notre histoire">
<meta property="og:description" content="Une histoire personnelle, devenue une aventure a partager.">
<meta property="og:url" content="https://koutadeals.com/p/histoire.html">
<meta property="og:image" content="https://koutadeals.com/img/kouta-histoire.jpg">
<style>
:root{--bg:#FBF6F1;--surface:#FFFFFF;--fg:#3E322C;--muted:#8A7263;--line:#E6D7C8;
 --gold:#B08D57;--deep:#4A3B33;
 --display:"Caladea",Georgia,"Times New Roman",serif;
 --body:"Carlito","Segoe UI",system-ui,sans-serif;}
@media (prefers-color-scheme:dark){:root{--bg:#1A1512;--surface:#231C18;--fg:#EFE4DA;
 --muted:#B8A392;--line:#3A2E27;--gold:#D4AF78;--deep:#F3E9E0;color-scheme:dark;}}
*{box-sizing:border-box}
[hidden]{display:none!important}
body{background:var(--bg);color:var(--fg);font-family:var(--body);margin:0;padding:0 18px 52px}
.wrap{max-width:660px;margin:0 auto}
.bar{display:flex;align-items:center;justify-content:space-between;gap:12px;
     border-bottom:1px solid var(--line);padding-block:14px 12px}
.back{font:inherit;font-size:12.5px;color:var(--fg);text-decoration:none;border:1px solid var(--line);
      border-radius:999px;padding:7px 14px;white-space:nowrap}
.back:hover{border-color:var(--gold);color:var(--gold)}
.bar b{font-family:var(--display);font-weight:400;font-size:15px;color:var(--deep);letter-spacing:.04em}
header{text-align:center;padding-block:30px 6px}
.eyebrow{font-size:11px;letter-spacing:.42em;text-transform:uppercase;color:var(--gold);margin:0}
h1{font-family:var(--display);font-weight:400;font-size:clamp(25px,7vw,34px);letter-spacing:.09em;
   line-height:1.14;color:var(--deep);margin:14px 0 9px}
.tag{font-family:var(--display);font-style:italic;color:var(--muted);font-size:15px;margin:0;
     line-height:1.5}
.rule{width:54px;height:1px;background:var(--gold);margin:18px auto}
.hero{width:100%;height:auto;aspect-ratio:3/4;object-fit:cover;object-position:center 35%;display:block;
      border:1px solid var(--line);border-radius:3px;margin:6px 0 10px}
@media (min-width:620px){.hero{aspect-ratio:16/9;object-position:center 41%}}
h2{font-family:var(--display);font-weight:400;font-size:19.5px;letter-spacing:.03em;
   color:var(--deep);margin:30px 0 10px;line-height:1.3}
p{font-size:14.5px;line-height:1.8;margin:0 0 13px;color:var(--fg)}
.end{text-align:center;padding-top:10px}
.end .rule{margin:26px auto 20px}
.end .q{font-family:var(--display);font-style:italic;font-size:16.5px;color:var(--deep);
        line-height:1.6;margin:0 0 12px}
.end .w{font-size:10.5px;letter-spacing:.3em;text-transform:uppercase;color:var(--gold);margin:0}
.foot{text-align:center;border-top:1px solid var(--line);margin-top:30px;padding-top:22px}
.foot a{display:inline-block;font-family:var(--display);font-size:15px;color:var(--deep);
        text-decoration:none;border:1px solid var(--line);border-radius:2px;padding:11px 24px}
.foot a:hover{border-color:var(--gold)}
</style>
</head>
<body>
<div class="wrap">
  <div class="bar">
    <a class="back" href="../">&larr;&nbsp; Retour &agrave; la boutique</a>
    <b>Notre histoire</b>
  </div>

  <header>
    <p class="eyebrow">Notre histoire</p>
    <h1>KOUTA DEALS</h1>
    <p class="tag">Une histoire personnelle. Des trouvailles &agrave; partager.</p>
    <div class="rule"></div>
  </header>

  <img class="hero" src="../img/kouta-histoire.jpg" alt="Kaoutar, Kouta Deals" width="720" height="960">

  <h2>Une histoire qui commence par un surnom&hellip;</h2>
  <p>Kouta, c&rsquo;est le surnom que mes proches me donnent depuis l&rsquo;enfance. Mon pr&eacute;nom est
  Kaoutar, mais au fil des ann&eacute;es, Kouta est devenu bien plus qu&rsquo;un petit nom affectueux&nbsp;:
  une part de mon identit&eacute;, de mon histoire et de ma personnalit&eacute;.</p>
  <p>C&rsquo;est tout naturellement que j&rsquo;ai choisi de lui donner une nouvelle vie en cr&eacute;ant
  Kouta Deals.</p>

  <h2>Le plaisir de d&eacute;couvrir</h2>
  <p>&Agrave; l&rsquo;origine, il y a le plaisir de d&eacute;couvrir, de voyager, de d&eacute;nicher de belles
  choses et de partager ses trouvailles. Au fil de mes voyages et de mes d&eacute;couvertes, j&rsquo;ai
  d&eacute;velopp&eacute; un go&ucirc;t particulier pour les articles qui allient style, qualit&eacute;,
  originalit&eacute; et prix int&eacute;ressants. J&rsquo;ai voulu transformer cette passion en une aventure
  &agrave; partager.</p>

  <h2>Une aventure &agrave; partager</h2>
  <p>Kouta Deals est n&eacute;e de cette envie&nbsp;: proposer une s&eacute;lection d&rsquo;articles
  soigneusement rep&eacute;r&eacute;s, de marques appr&eacute;ci&eacute;es et de belles opportunit&eacute;s,
  pour accompagner les petits et grands moments du quotidien.</p>
  <p>Mode, accessoires, voyage, bien-&ecirc;tre, maison et bien d&rsquo;autres d&eacute;couvertes&hellip;
  Notre univers &eacute;volue au gr&eacute; des envies, des saisons et des trouvailles. Ici, pas de
  fronti&egrave;res ni de r&egrave;gles&nbsp;: chacun peut trouver son bonheur.</p>
  <p>Derri&egrave;re chaque s&eacute;lection, il y a surtout une envie de partager le plaisir de
  d&eacute;couvrir, de se faire plaisir et de profiter de belles opportunit&eacute;s.</p>

  <div class="end">
    <div class="rule"></div>
    <p class="q">Kouta Deals, c&rsquo;est une histoire personnelle<br>devenue une aventure &agrave; partager.</p>
    <p class="w">Bienvenue dans mon univers</p>
  </div>

  <div class="foot">
    <a href="../">D&eacute;couvrir la boutique</a>
  </div>
</div>
</body>
</html>
"""

STORY_BLOCK = """<section class="story">
  <div class="sgrid">
    <a class="sphoto" href="p/histoire.html" aria-label="Notre histoire"><img src="img/kouta-histoire.jpg" alt="Kaoutar, Kouta Deals" loading="lazy" width="720" height="960"></a>
    <div class="stext">
      <p class="eyebrow">Notre histoire</p>
      <h2>Une histoire personnelle,<br>devenue une aventure &agrave; partager.</h2>
      <p>Kouta, c&rsquo;est le surnom que mes proches me donnent depuis l&rsquo;enfance. Au fil de mes voyages, j&rsquo;ai pris go&ucirc;t aux articles qui allient style, qualit&eacute; et belles opportunit&eacute;s.</p>
      <p>Kouta Deals est n&eacute;e de l&rsquo;envie de partager ces trouvailles. Ici, pas de fronti&egrave;res ni de r&egrave;gles&nbsp;: chacun peut trouver son bonheur.</p>
      <a class="smore" href="p/histoire.html">Lire notre histoire</a>
    </div>
  </div>
</section>
"""

AVIS_PAGE = r"""<!doctype html>
<html lang="fr">
<head>
<meta charset="utf-8">
<link rel="icon" href="/favicon.ico" sizes="any">
<link rel="icon" type="image/png" sizes="32x32" href="/favicon-32.png">
<link rel="icon" type="image/png" sizes="192x192" href="/favicon-192.png">
<link rel="apple-touch-icon" href="/apple-touch-icon.png">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>Kouta Deals &mdash; Votre avis</title>
<meta name="theme-color" content="#FBF6F1">
<meta name="robots" content="noindex">
<meta name="format-detection" content="telephone=no">
<style>
:root{--bg:#FBF6F1;--surface:#FFFFFF;--fg:#3E322C;--muted:#8A7263;--line:#E6D7C8;
 --gold:#B08D57;--deep:#4A3B33;--ok:#1F7A4D;--del:#C0392B;
 --display:"Caladea",Georgia,"Times New Roman",serif;
 --body:"Carlito","Segoe UI",system-ui,sans-serif;}
@media (prefers-color-scheme:dark){:root{--bg:#1A1512;--surface:#231C18;--fg:#EFE4DA;
 --muted:#B8A392;--line:#3A2E27;--gold:#D4AF78;--deep:#F3E9E0;--ok:#2E9A63;
 --del:#F0857A;color-scheme:dark;}}
*{box-sizing:border-box}
[hidden]{display:none!important}
body{background:var(--bg);color:var(--fg);font-family:var(--body);margin:0;padding:0 16px 44px}
.wrap{max-width:430px;margin:0 auto}
header{text-align:center;padding-block:28px 8px}
.eyebrow{font-size:11px;letter-spacing:.42em;text-transform:uppercase;color:var(--gold);margin:0}
h1{font-family:var(--display);font-weight:400;font-size:27px;letter-spacing:.09em;
   color:var(--deep);margin:13px 0 7px}
.tag{font-family:var(--display);font-style:italic;color:var(--muted);font-size:14px;margin:0}
.rule{width:54px;height:1px;background:var(--gold);margin:16px auto}
.box{background:var(--surface);border:1px solid var(--line);border-radius:3px;padding:18px}
.ok{display:flex;align-items:center;gap:8px;font-size:11px;letter-spacing:.15em;
    text-transform:uppercase;color:var(--ok);margin:0 0 15px}
.ok svg{width:14px;height:14px;fill:var(--ok);flex:0 0 auto}
.prod{background:var(--bg);border:1px solid var(--line);border-radius:3px;
      padding:10px 12px;margin:0 0 15px}
.prod .pn{font-size:9px;letter-spacing:.26em;text-transform:uppercase;color:var(--gold)}
.prod .pp{font-family:var(--display);font-size:15px;color:var(--deep);line-height:1.3}
label{display:block;margin-bottom:15px}
.l{font-size:10px;letter-spacing:.24em;text-transform:uppercase;color:var(--muted);
   display:block;margin-bottom:7px}
input,textarea{font:inherit;font-size:15px;color:var(--fg);background:var(--bg);
  border:1px solid var(--line);border-radius:2px;padding:10px;width:100%}
textarea{min-height:112px;line-height:1.6;resize:vertical}
.two{display:flex;gap:10px}
.two label{flex:1;min-width:0}
.stars{display:flex;gap:4px}
.stars button{font:inherit;font-size:31px;line-height:1;background:none;border:0;
  padding:0 3px;color:var(--line);cursor:pointer}
.stars button.on{color:var(--gold)}
.cnt{font-size:11px;color:var(--muted);text-align:right;margin:6px 0 0}
.ph{display:flex;align-items:center;gap:11px;border:1px dashed var(--line);border-radius:3px;
    padding:11px 12px;background:var(--bg);cursor:pointer;margin-bottom:15px}
.ph .plus{width:32px;height:32px;border-radius:50%;border:1px solid var(--gold);
  color:var(--gold);display:grid;place-items:center;font-size:18px;flex:0 0 auto}
.ph b{font-weight:400;font-size:13px;display:block}
.ph i{font-style:normal;font-size:11.5px;color:var(--muted)}
.ph img{width:46px;height:46px;object-fit:cover;border-radius:2px;flex:0 0 auto}
.hid{position:absolute;left:-9999px;width:1px;height:1px;opacity:0}
.send{font:inherit;font-size:13px;letter-spacing:.2em;text-transform:uppercase;
  background:var(--deep);color:var(--bg);border:0;border-radius:2px;padding:15px 0;
  width:100%;cursor:pointer}
.send[disabled]{opacity:.5}
.note{font-size:11.5px;color:var(--muted);line-height:1.65;margin:14px 0 0}
.warn{font-size:11.5px;color:var(--muted);line-height:1.65;margin:13px 0 0;
  border-left:2px solid var(--line);padding-left:10px}
.msg{margin:14px 0 0;font-size:13px;line-height:1.6;color:var(--del)}
.done{text-align:center;padding:26px 8px}
.done h2{font-family:var(--display);font-weight:400;font-size:22px;color:var(--deep);margin:0 0 11px}
.done p{font-size:13.5px;color:var(--muted);line-height:1.7;margin:0 0 20px}
.back{display:inline-block;font-family:var(--display);font-size:15px;color:var(--deep);
  text-decoration:none;border:1px solid var(--line);border-radius:2px;padding:11px 22px}
.back:hover{border-color:var(--gold)}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <p class="eyebrow">Kouta Deals</p>
    <h1>VOTRE AVIS</h1>
    <p class="tag" id="sub">Merci de prendre un instant pour nous &eacute;crire</p>
    <div class="rule"></div>
  </header>

  <form class="box" id="f" novalidate>
    <p class="ok" id="ver" hidden><svg viewBox="0 0 16 16" aria-hidden="true"><path d="M8 0a8 8 0 100 16A8 8 0 008 0zm-1 11.5L3.5 8 4.9 6.6 7 8.7l4.1-4.1 1.4 1.4L7 11.5z"/></svg> Achat v&eacute;rifi&eacute;</p>
    <div class="prod" id="prod" hidden></div>

    <label><span class="l">Votre note</span><span class="stars" id="st"></span></label>

    <div class="two">
      <label><span class="l">Pr&eacute;nom</span><input id="who" maxlength="40" autocomplete="given-name"></label>
      <label><span class="l">Ville</span><input id="city" maxlength="40"></label>
    </div>

    <label><span class="l">Votre avis</span>
      <textarea id="txt" maxlength="300" placeholder="Dites-nous ce que vous avez pens&eacute; de Kouta Deals"></textarea>
      <span class="cnt"><span id="c">0</span> / 300</span>
    </label>

    <div class="ph" id="phb"><span class="plus">+</span><div><b>Ajouter une photo</b><i>facultatif &middot; une seule photo</i></div></div>
    <input type="file" accept="image/*" id="file" class="hid">
    <input class="hid" id="hp" tabindex="-1" autocomplete="off" aria-hidden="true">

    <button class="send" type="submit" id="go">Publier mon avis</button>
    <p class="msg" id="m"></p>
    <p class="warn">Les liens internet, les adresses e-mail et les num&eacute;ros de t&eacute;l&eacute;phone ne sont pas accept&eacute;s.</p>
    <p class="note" id="nt"></p>
  </form>

  <div class="done" id="done" hidden>
    <h2 id="dt"></h2>
    <p id="dp"></p>
    <a class="back" href="./">Retour &agrave; la boutique</a>
  </div>
</div>
<script>
(function(){
  var API = '{{API}}';
  var t0  = Date.now();
  var tok = '';
  try { tok = (new URLSearchParams(location.search).get('t') || '').trim(); } catch(e){}
  var note = 5, photo = '';
  function el(i){ return document.getElementById(i); }
  function esc(s){ return String(s==null?'':s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;'); }
  function bad(s){ el('m').textContent = s; }

  var st = el('st');
  for (var i=1;i<=5;i++){
    var b = document.createElement('button');
    b.type='button'; b.setAttribute('data-n',i); b.textContent='★';
    b.setAttribute('aria-label', i + ' sur 5');
    st.appendChild(b);
  }
  function paint(){
    for (var k=0;k<st.children.length;k++){
      st.children[k].className = ((k+1) <= note) ? 'on' : '';
    }
  }
  st.addEventListener('click', function(e){
    var n = e.target && e.target.getAttribute && e.target.getAttribute('data-n');
    if (n) { note = parseInt(n,10); paint(); }
  });
  paint();

  var txt = el('txt');
  txt.addEventListener('input', function(){ el('c').textContent = txt.value.length; });

  function post(body){
    return fetch(API, { method:'POST',
      headers:{ 'Content-Type':'text/plain;charset=utf-8' },
      body: JSON.stringify(body) }).then(function(r){ return r.json(); });
  }

  if (tok) {
    el('ver').hidden = false;
    el('nt').textContent = 'Votre avis sera publié tout de suite, avec la mention « Achat vérifié ».';
    post({ action:'avisInfo', t:tok }).then(function(j){
      if (!j || !j.ok) { bad((j && j.error) || 'Ce lien n’est pas valable.'); return; }
      if (j.who) {
        el('who').value = j.who;
        el('sub').textContent = 'Bonjour ' + j.who + ', merci de prendre un instant pour nous écrire';
      }
      if (j.prod) {
        el('prod').hidden = false;
        el('prod').innerHTML = '<div class="pn">Votre commande</div><div class="pp">' + esc(j.prod) + '</div>';
      }
    })['catch'](function(){});
  } else {
    el('nt').textContent = 'Votre message arrive directement à Kouta Deals. Il est publié après lecture.';
  }

  var file = el('file');
  el('phb').addEventListener('click', function(){ file.click(); });
  file.addEventListener('change', function(){
    var f = file.files && file.files[0];
    if (!f) return;
    var img = new Image(), url = URL.createObjectURL(f);
    img.onload = function(){
      var mx = 1200, w = img.width, h = img.height;
      if (w > mx || h > mx) { var k = Math.min(mx/w, mx/h); w = Math.round(w*k); h = Math.round(h*k); }
      var cv = document.createElement('canvas');
      cv.width = w; cv.height = h;
      cv.getContext('2d').drawImage(img, 0, 0, w, h);
      try { photo = cv.toDataURL('image/jpeg', 0.8); } catch(e){ photo = ''; }
      URL.revokeObjectURL(url);
      if (photo) {
        el('phb').innerHTML = '<img src="' + photo + '" alt=""><div><b>Photo ajoutée</b>'
          + '<i>toucher pour en choisir une autre</i></div>';
      }
    };
    img.onerror = function(){ URL.revokeObjectURL(url); };
    img.src = url;
  });

  el('f').addEventListener('submit', function(e){
    e.preventDefault();
    bad('');
    var who = el('who').value.trim();
    var body = txt.value.trim();
    if (!who)  { bad('Merci d’indiquer votre prénom.'); return; }
    if (body.length < 10) { bad('Merci d’écrire quelques mots de plus.'); return; }
    var go = el('go');
    go.disabled = true; go.textContent = 'Envoi…';
    post({ action:'avisNew', t:tok, who:who, city:el('city').value.trim(),
           text:body, note:note, photo:photo, hp:el('hp').value, ms:(Date.now()-t0) })
      .then(function(j){
        if (!j || !j.ok) {
          bad((j && j.error) || 'Une erreur est survenue.');
          go.disabled = false; go.textContent = 'Publier mon avis';
          return;
        }
        el('f').hidden = true;
        el('done').hidden = false;
        el('dt').textContent = 'Merci !';
        el('dp').textContent = j.live
          ? 'Votre avis est en ligne. Vous le verrez sur la boutique dans un instant.'
          : 'Votre message est bien arrivé chez Kouta Deals. Il sera publié après lecture.';
      })['catch'](function(){
        bad('Pas de réseau. Réessayez dans un instant.');
        go.disabled = false; go.textContent = 'Publier mon avis';
      });
  });
})();
</script>
</body>
</html>
"""

TEMPLATE = r"""<!doctype html>
<html lang="fr">
<head>
<meta charset="utf-8">
<link rel="icon" href="/favicon.ico" sizes="any">
<link rel="icon" type="image/png" sizes="32x32" href="/favicon-32.png">
<link rel="icon" type="image/png" sizes="192x192" href="/favicon-192.png">
<link rel="apple-touch-icon" href="/apple-touch-icon.png">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>Kouta Deals – Boutique en ligne à Essaouira</title>
<meta name="description" content="Kouta Deals, boutique en ligne à Essaouira : pyjamas, linge de maison, beauté et maquillage, enfants, voyage et bagages, maison et cuisine, mode, chaussettes et collants. Commandes par WhatsApp.">
<meta name="theme-color" content="#FBF6F1">
<meta name="format-detection" content="telephone=no">
<link rel="canonical" href="{{SITE}}/">
<meta property="og:type" content="website">
<meta property="og:site_name" content="Kouta Deals">
<meta property="og:title" content="Kouta Deals — La boutique en ligne d’Essaouira">
<meta property="og:description" content="Vêtements, accessoires et articles pour la maison. Commande par WhatsApp au +212 661 793 236.">
<meta property="og:url" content="{{SITE}}/">
<meta property="og:locale" content="fr_FR">
<meta property="og:image" content="{{OGIMG}}">
<meta property="og:image:secure_url" content="{{OGIMG}}">
<meta property="og:image:type" content="image/jpeg">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta property="og:image:alt" content="Kouta Deals — La boutique en ligne d’Essaouira">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="Kouta Deals — La boutique en ligne d’Essaouira">
<meta name="twitter:description" content="Vêtements, accessoires et articles pour la maison. Commande par WhatsApp au +212 661 793 236.">
<meta name="twitter:image" content="{{OGIMG}}">
<link rel="image_src" href="{{OGIMG}}">
<meta itemprop="name" content="Kouta Deals — La boutique en ligne d’Essaouira">
<meta itemprop="description" content="Vêtements, accessoires et articles pour la maison. Commande par WhatsApp au +212 661 793 236.">
<meta itemprop="image" content="{{OGIMG}}">
<style>
/* three views in one page: category menu, a category's products, the basket.
   Views are toggled by the URL hash so the phone back button works. */
:root {
  --bg:#FBF6F1; --surface:#FFFFFF; --fg:#3E322C; --muted:#8A7263; --line:#E6D7C8;
  --gold:#B08D57; --deep:#4A3B33; --ok:#1F7A4D; --okfg:#FFFFFF; --del:#C0392B;
  --display:"Caladea",Georgia,"Times New Roman",serif;
  --body:"Carlito","Segoe UI",system-ui,sans-serif;
}
@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) {
  --bg:#1A1512; --surface:#231C18; --fg:#EFE4DA; --muted:#B8A392; --line:#3A2E27;
  --gold:#D4AF78; --deep:#F3E9E0; --ok:#2E9A63; --okfg:#FFFFFF; --del:#F0857A; color-scheme:dark; } }
:root[data-theme="dark"] {
  --bg:#1A1512; --surface:#231C18; --fg:#EFE4DA; --muted:#B8A392; --line:#3A2E27;
  --gold:#D4AF78; --deep:#F3E9E0; --ok:#2E9A63; --okfg:#FFFFFF; --del:#F0857A; color-scheme:dark; }
* { box-sizing:border-box; }
body { background:var(--bg); color:var(--fg); font-family:var(--body); margin:0;
       padding-inline:16px; padding-block:0 104px; }
.wrap { max-width:1100px; margin:0 auto; }
[hidden] { display:none!important; }

header { text-align:center; padding-block:30px 14px; }
.eyebrow { font-size:11px; letter-spacing:.42em; text-transform:uppercase; color:var(--gold); }
h1 { font-family:var(--display); font-weight:400; font-size:clamp(28px,8.5vw,44px); letter-spacing:.1em;
     line-height:1.08; margin:14px 0 8px; color:var(--deep); text-wrap:balance; }
.tag { font-family:var(--display); font-style:italic; color:var(--muted); font-size:15px; margin:0; }
.rule { width:54px; height:1px; background:var(--gold); margin:16px auto; }

/* category menu */
.tiles { display:grid; grid-template-columns:1fr; gap:10px; padding-block:10px 24px; }
@media (min-width:760px) { .tiles { grid-template-columns:1fr 1fr; gap:14px; } }
.tiles { align-items:start; }
.tilewrap { position:relative; display:grid; min-width:0;
            grid-template-columns:64px minmax(0,1fr) auto; column-gap:14px;
            align-items:center; background:var(--surface);
            border:1px solid var(--line); border-radius:3px;
            padding:10px 14px 10px 10px; }
.tilewrap:hover { border-color:var(--gold); }
.tilelink { position:absolute; inset:0; z-index:1; border-radius:3px;
            text-decoration:none; }
.tsubs { grid-column:2; grid-row:2; display:flex; flex-wrap:wrap; gap:7px;
         padding-top:9px; position:relative; z-index:2; }
.tsub { font-family:var(--body); font-size:12px; letter-spacing:.04em; text-decoration:none;
        color:var(--muted); background:var(--surface); border:1px solid var(--line);
        border-radius:999px; padding:5px 12px; white-space:nowrap; }
.tsub:hover { border-color:var(--gold); color:var(--gold); }
.subs { display:flex; flex-wrap:wrap; gap:8px; padding:14px 0 0; }
.subs .chip { font-size:12.5px; }
.tshot { grid-column:1; grid-row:1 / -1; width:64px; height:64px;
         border-radius:2px; overflow:hidden; background:var(--bg); display:block; }
.tshot img { width:100%; height:100%; object-fit:cover; display:block; }
.tmeta { grid-column:2; grid-row:1; min-width:0; display:flex; flex-direction:column; gap:3px; }
.tname { font-family:var(--display); font-size:17.5px; color:var(--deep); padding:0; line-height:1.2; }
.tnum { font-family:var(--display); font-style:italic; font-size:13.5px; color:var(--gold);
        padding:0; letter-spacing:0; text-transform:none; line-height:1.3; }
.tgo { grid-column:3; grid-row:1 / -1; color:var(--gold); font-size:24px; line-height:1; }

/* avis clientes */
.avis { padding-block:6px 10px; border-top:1px solid var(--line); margin-top:22px; }
.avishead { text-align:center; padding-block:30px 2px; }
.avishead h2 { font-family:var(--display); font-weight:400; letter-spacing:.09em;
               font-size:clamp(22px,6vw,31px); line-height:1.15; color:var(--deep); margin:13px 0 7px; }
.avishead .sub { font-family:var(--display); font-style:italic; color:var(--muted);
                 font-size:14.5px; margin:0; }
.score { display:flex; align-items:center; justify-content:center; gap:11px; margin:12px 0 0;
         flex-wrap:wrap; }
.score .n { font-family:var(--display); font-size:19px; color:var(--deep);
            font-variant-numeric:tabular-nums; }
.score .c { font-size:12.5px; color:var(--muted); }
.stars { color:var(--gold); font-size:14px; letter-spacing:.16em; line-height:1; white-space:nowrap; }
.stars .off { color:var(--line); }
.agrid { display:grid; grid-template-columns:repeat(auto-fill,minmax(296px,1fr)); gap:18px;
         padding-block:20px 6px; }
.acard { background:var(--surface); border:1px solid var(--line); border-radius:3px;
         padding:19px 19px 16px; display:flex; flex-direction:column; gap:13px; }
.acard .q { position:relative; margin:0; font-size:14px; line-height:1.72; color:var(--fg); }
.acard .q::before { content:"\201C"; font-family:var(--display); color:var(--gold);
                    font-size:30px; line-height:0; position:relative; top:8px; margin-right:3px; }
.aprod { display:flex; align-items:center; gap:11px; border-top:1px solid var(--line); padding-top:13px; }
.aprod img { width:50px; height:66px; object-fit:cover; border-radius:2px;
             border:1px solid var(--line); display:block; }
.aprod .pn { font-size:9.5px; letter-spacing:.28em; text-transform:uppercase; color:var(--gold);
             line-height:1.6; }
.aprod .pp { font-family:var(--display); font-size:14.5px; color:var(--deep); line-height:1.25; }
.afoot { display:flex; align-items:center; justify-content:space-between; gap:10px;
         margin-top:auto; padding-top:3px; }
.aname { font-family:var(--display); font-size:15.5px; color:var(--deep); }
.aname span { font-family:var(--body); font-size:11.5px; color:var(--muted); display:block;
              letter-spacing:.02em; }
.aver { display:inline-flex; align-items:center; gap:6px; font-size:9.5px; letter-spacing:.17em;
        text-transform:uppercase; color:var(--muted); border:1px solid var(--line);
        border-radius:999px; padding:5px 11px; white-space:nowrap; }
.aver svg { width:11px; height:11px; fill:var(--ok); flex:0 0 auto; }
.avisfoot { text-align:center; padding-block:16px 6px; }
.avisfoot p { margin:11px 0 0; font-size:12.5px; color:var(--muted); }
.aphoto { margin:1px 0 0; }
.aphoto img { width:100%; max-height:300px; object-fit:cover; display:block;
              border:1px solid var(--line); border-radius:2px; }

/* our story */
.story { border-top:1px solid var(--line); padding-block:30px 4px; }
.sgrid { display:grid; grid-template-columns:1fr; gap:18px; align-items:center; }
@media (min-width:760px) { .sgrid { grid-template-columns:290px 1fr; gap:34px; } }
.sphoto { display:block; line-height:0; border:1px solid var(--line); border-radius:3px;
          overflow:hidden; background:var(--bg); }
.sphoto img { width:100%; height:auto; aspect-ratio:4/3; object-fit:cover;
              object-position:center 41%; display:block; }
@media (min-width:760px) { .sphoto img { aspect-ratio:3/4; object-position:center 35%; } }
.stext h2 { font-family:var(--display); font-weight:400; letter-spacing:.05em;
            font-size:clamp(20px,5.4vw,27px); line-height:1.26; color:var(--deep);
            margin:9px 0 13px; text-wrap:balance; }
.stext p { margin:0 0 11px; font-size:14px; line-height:1.75; color:var(--fg); }
.smore { display:inline-block; font-size:11.5px; letter-spacing:.2em; text-transform:uppercase;
         color:var(--gold); text-decoration:none; padding-bottom:3px; margin-top:3px;
         border-bottom:1px solid rgba(176,141,87,.45); }
.smore:hover { color:var(--deep); border-color:var(--deep); }

/* search */
.srch { margin:0; padding-block:20px 2px; }
.srow { display:flex; align-items:center; gap:9px; max-width:430px; margin:0 auto;
        background:var(--surface); border:1px solid var(--line); border-radius:999px;
        padding:9px 15px; }
.srow:focus-within { border-color:var(--gold); }
.sic { width:17px; height:17px; flex:0 0 auto; color:var(--muted); }
.sin { flex:1; min-width:0; font:inherit; font-size:14.5px; color:var(--fg);
       background:none; border:0; outline:none; padding:0; -webkit-appearance:none; appearance:none; }
.sin::placeholder { color:var(--muted); opacity:.9; }
.sin::-webkit-search-cancel-button, .sin::-webkit-search-decoration { -webkit-appearance:none; display:none; }
.sclr { flex:0 0 auto; width:23px; height:23px; border:0; border-radius:50%; cursor:pointer;
        background:var(--bg); color:var(--muted); font-size:11px; line-height:1; padding:0; }
.sclr:hover { color:var(--gold); }
.bsrch { padding:0; flex:1 1 165px; max-width:250px; }
.bsrch .srow { padding:6px 12px; max-width:none; }
.bsrch .sin { font-size:13.5px; }
@media (max-width:560px) { .bsrch { flex:1 1 100%; max-width:none; } }
.nores { text-align:center; color:var(--muted); font-size:14px; line-height:2.1; padding:36px 0 10px; }
.noresclr { font:inherit; font-size:11.5px; letter-spacing:.12em; text-transform:uppercase;
            color:var(--gold); background:none; border:0; cursor:pointer; padding:6px 0; }

/* how to order */
.howlink { text-align:center; margin:15px 0 0; }
.howlink button { font-family:var(--display); font-size:15px; color:var(--muted);
                  background:var(--surface); border:1px solid var(--line);
                  border-radius:999px; padding:8px 20px; cursor:pointer;
                  display:inline-flex; align-items:center; gap:7px; }
.howlink button:hover { border-color:var(--gold); color:var(--gold); }
.howarr { width:14px; height:14px; flex:0 0 auto; }
.howto { border-top:1px solid var(--line); padding-block:30px 6px; }
.howhead { text-align:center; padding-bottom:4px; }
.howhead h2 { font-family:var(--display); font-weight:400; letter-spacing:.09em;
              font-size:clamp(22px,6vw,31px); line-height:1.15; color:var(--deep);
              margin:13px 0 7px; }
.howhead .sub { font-family:var(--display); font-style:italic; color:var(--muted);
                font-size:14.5px; margin:0 auto; max-width:520px; line-height:1.5; }
.steps { display:grid; grid-template-columns:1fr; gap:16px; padding-block:24px 6px; }
@media (min-width:720px) { .steps { grid-template-columns:repeat(4,1fr); gap:20px; } }
.step { background:var(--surface); border:1px solid var(--line); border-radius:3px;
        padding:17px 18px 16px; display:flex; flex-direction:column; gap:7px; }
.step .n { font-family:var(--display); font-size:25px; line-height:1; color:var(--gold); }
.step h3 { font-family:var(--display); font-weight:400; font-size:16.5px; color:var(--deep);
           margin:0; line-height:1.3; }
.step p { margin:0; font-size:13.5px; line-height:1.7; color:var(--fg); }
.howfoot { display:grid; grid-template-columns:1fr; gap:14px; padding-block:18px 2px; }
@media (min-width:720px) { .howfoot { grid-template-columns:1fr 1fr; gap:20px; } }
.howbox { border-top:1px solid var(--line); padding-top:14px; }
.howbox .t { font-size:9.5px; letter-spacing:.28em; text-transform:uppercase;
             color:var(--gold); margin:0 0 6px; }
.howbox p { margin:0; font-size:13.5px; line-height:1.7; color:var(--fg); }
.howbox a.wa { display:inline-flex; align-items:center; gap:8px; margin-top:9px;
               font-family:var(--display); font-size:15px; color:var(--deep);
               text-decoration:none; border:1px solid var(--line); border-radius:999px;
               padding:8px 17px; }
.howbox a.wa svg { width:16px; height:16px; }
.howbox a.wa:hover { border-color:var(--gold); color:var(--gold); }

/* share + footer */
.share { text-align:center; border-top:1px solid var(--line); padding-block:24px 4px; }
.sharebtn { display:inline-flex; align-items:center; gap:9px; text-decoration:none;
            font-family:var(--display); font-size:16px; color:var(--deep);
            background:var(--surface); border:1px solid var(--gold); border-radius:999px;
            padding:11px 22px; }
.sharebtn:hover { background:var(--gold); color:#fff; }
.sharebtn svg { width:18px; height:18px; fill:currentColor; }
.share p { margin:10px 0 0; font-size:13px; color:var(--muted); }
footer .fnote { max-width:34em; margin-inline:auto; }
footer .hours { max-width:34em; margin-inline:auto; font-size:12.5px; }
.smax { font-size:12.5px; color:var(--del); margin:5px 0 0; }

/* category view */
.bar { position:sticky; top:0; z-index:5; background:var(--bg); border-bottom:1px solid var(--line);
       padding-block:12px 12px; display:flex; align-items:center; gap:12px; flex-wrap:wrap; }
.back { font:inherit; font-size:13px; color:var(--muted); background:none; border:0; cursor:pointer;
        padding:0; text-decoration:none; }
.back:hover { color:var(--gold); }
.back.pill { border:1px solid var(--line); border-radius:999px; padding:7px 15px;
             background:var(--surface); white-space:nowrap; }
.back.pill:hover { border-color:var(--gold); color:var(--gold); }
.ctitle { font-family:var(--display); font-size:20px; color:var(--deep); margin:0; flex:1; min-width:0; }
.filters { display:flex; gap:8px; flex-wrap:wrap; width:100%; }
.chip { font:inherit; font-size:12.5px; letter-spacing:.06em; padding:6px 13px; border-radius:999px;
        border:1px solid var(--line); background:transparent; color:var(--muted); cursor:pointer; }
.chip[aria-pressed="true"] { background:var(--gold); border-color:var(--gold); color:#fff; }
.chip { white-space:nowrap; }
.fby { padding:14px 0 2px; }
.fbyh { margin:0 0 10px; text-align:center; font-size:10.5px; letter-spacing:.3em;
        text-transform:uppercase; color:var(--muted); }
.frow { display:flex; align-items:flex-start; gap:6px; padding:4px 0; }
.flab { flex:0 0 auto; min-width:40px; font-size:9.5px; letter-spacing:.2em;
        text-transform:uppercase; color:var(--muted); padding-top:8px; }
.frow .filters { flex:1 1 auto; flex-wrap:wrap; gap:6px; }
.fby .chip { padding:6px 11px; font-size:12px; }
.fclr { display:block; margin:10px auto 0; background:none; border:0; font:inherit;
        font-size:11.5px; letter-spacing:.12em; text-transform:uppercase;
        color:var(--gold); cursor:pointer; }
.count { text-align:center; font-size:12px; color:var(--muted); letter-spacing:.08em; padding-top:14px; }
.subintro { max-width:600px; margin:20px auto 4px; padding:0 4px; }
.subintro h2 { font-family:var(--display); font-weight:400; font-size:clamp(20px,5.4vw,26px);
               line-height:1.25; letter-spacing:.02em; color:var(--deep); text-align:center; margin:0 0 12px; }
.subintro p { font-size:14px; line-height:1.7; margin:0; text-align:left; }

.grid { display:grid; grid-template-columns:repeat(auto-fill,minmax(230px,1fr)); gap:20px; padding-block:18px; }
.card { background:var(--surface); border:1px solid var(--line); border-radius:3px;
        display:flex; flex-direction:column; min-width:0; overflow:hidden; }
.card[data-on="1"] { border-color:var(--ok); box-shadow:0 0 0 1px var(--ok); }
.shot { aspect-ratio:3/4; background:var(--surface); position:relative; }
.shot img { width:100%; height:100%; object-fit:contain; display:block; }
.tick { position:absolute; top:10px; right:10px; width:30px; height:30px; border-radius:50%;
        background:var(--ok); color:var(--okfg); display:none; align-items:center;
        justify-content:center; font-size:16px; line-height:1; }
.card[data-on="1"] .tick { display:flex; }
.gallery { display:flex; gap:6px; padding:10px 14px 0; overflow-x:auto; }
.gallery:empty { display:none; }
.th { padding:0; border:1px solid var(--line); background:none; border-radius:2px; cursor:pointer;
      flex:0 0 auto; line-height:0; }
.th.on { border-color:var(--gold); }
.th img { width:56px; height:74px; object-fit:cover; display:block; }
.meta { padding:12px 14px 16px; display:flex; flex-direction:column; gap:8px; }
.brand { margin:0; font-size:9.5px; letter-spacing:.3em; text-transform:uppercase; color:var(--gold); }
h3 { font-family:var(--display); font-weight:400; font-size:16px; line-height:1.25; margin:0; color:var(--deep); }
.opts { display:flex; align-items:center; gap:10px; }
.sz { display:flex; align-items:center; gap:8px; font-size:12.5px; color:var(--muted); flex:1; min-width:0; }
.sz.solo { flex:0 0 auto; }
.qty { display:flex; align-items:center; flex:0 0 auto; border:1px solid var(--line);
       border-radius:2px; background:var(--bg); overflow:hidden; }
.qty.solo { flex:1; }
.qb { font:inherit; font-size:16px; line-height:1; width:30px; height:31px; padding:0; border:0;
      background:none; color:var(--gold); cursor:pointer; }
.qb:hover { background:var(--gold); color:#fff; }
.qty [data-qty] { min-width:28px; flex:1; text-align:center; font-size:13.5px; color:var(--fg);
                  font-variant-numeric:tabular-nums; }
.rtxt .q { font-size:12.5px; color:var(--muted); }
.sz select { font:inherit; font-size:13px; color:var(--fg); background:var(--bg);
             border:1px solid var(--line); border-radius:2px; padding:5px 8px; flex:1; min-width:0; }
.price { font-family:var(--display); font-size:19px; color:var(--deep); margin:0;
         font-variant-numeric:tabular-nums;
         display:grid; grid-template-columns:1fr auto 1fr; align-items:center; gap:8px; }
.price .pL { justify-self:start; min-width:0; }
.price .pR { justify-self:end; min-width:0; }
.price b { font-weight:inherit; justify-self:center; white-space:nowrap; }
.price s { color:#9b9089; font-size:15px; text-decoration-thickness:1px;
           white-space:nowrap; }
.price em.off { font-style:normal; font-size:12px; letter-spacing:.03em;
                background:#2f7d4f; color:#fff; border-radius:999px; padding:3px 9px;
                white-space:nowrap; }
.shr { position:absolute; top:10px; right:10px; z-index:4; width:36px; height:36px;
       display:grid; place-items:center; padding:0; border-radius:50%;
       background:var(--surface); border:1px solid var(--line); color:var(--fg);
       cursor:pointer; box-shadow:0 1px 4px rgba(0,0,0,.08); }
.shr svg { width:17px; height:17px; }
.shr:hover { border-color:var(--gold); color:var(--gold); }
.shr:active { transform:scale(.94); }
.card.sold .shr { display:none; }
.card.lit { box-shadow:0 0 0 2px var(--gold); }
.card.sold .shot img { filter:saturate(.55); opacity:.9; }
.card.sold .shot { position:relative; }
.card.sold .gallery { display:none; }
.soldtag { position:absolute; top:10px; left:10px; z-index:3;
           font-family:var(--body); font-size:9.5px; letter-spacing:.26em;
           text-transform:uppercase; background:var(--bg); color:var(--del);
           border:1px solid var(--del); border-radius:2px; padding:5px 10px; }
.alertbtn { display:block; margin:12px 0 0; padding:11px 14px; text-align:center;
  border:1px solid var(--gold,#b08d57); color:var(--gold,#b08d57); background:transparent;
  font-size:12.5px; letter-spacing:.08em; text-decoration:none; border-radius:2px; }
.alertbtn:hover { background:var(--gold,#b08d57); color:#fff; }
.soldline { margin:4px 0 0; font-size:11.5px; letter-spacing:.18em;
            text-transform:uppercase; color:var(--del); text-align:center; }
.card.sold .price { color:var(--muted); }
.soldhead { grid-column:1/-1; margin:26px 0 2px; text-align:center;
            font-size:10px; letter-spacing:.3em; text-transform:uppercase;
            color:var(--muted); }
.soldhead span { display:inline-block; border-top:1px solid var(--line);
                 padding-top:10px; min-width:230px; }
.more { align-self:flex-start; font:inherit; font-size:11.5px; letter-spacing:.06em;
        background:none; border:0; padding:0; margin:-2px 0 0; cursor:pointer;
        color:var(--gold); border-bottom:1px solid rgba(176,141,87,.45); }
.infowrap { position:fixed; inset:0; background:rgba(62,50,44,.45); z-index:90;
            display:flex; align-items:center; justify-content:center; padding:20px; }
.infobox { position:relative; background:var(--bg); border:1px solid var(--line);
           border-radius:4px; max-width:360px; width:100%; padding:20px 20px 24px;
           box-shadow:0 18px 50px rgba(0,0,0,.22); max-height:72vh; overflow:auto; }
.infox { position:sticky; top:0; float:right; margin:-6px -6px 0 0; width:34px; height:34px;
         border-radius:999px; border:1px solid var(--line); background:var(--surface);
         color:var(--deep); font-size:15px; line-height:1; cursor:pointer;
         box-shadow:0 2px 8px rgba(0,0,0,.10); }
.infobox .ib { margin:0 0 4px; font-size:9.5px; letter-spacing:.3em;
               text-transform:uppercase; color:var(--gold); }
.infobox h4 { font-family:var(--display); font-weight:400; font-size:19px; line-height:1.25;
              margin:0 0 14px; color:var(--deep); padding-right:36px; }
.infobox p.t { margin:0 0 12px; font-size:14px; line-height:1.65; color:var(--fg); }
.infobox p.t:last-child { margin-bottom:0; }
.pick { font:inherit; font-size:12.5px; letter-spacing:.08em; padding:10px; cursor:pointer;
        border:1px solid var(--gold); background:transparent; color:var(--gold); border-radius:2px; }
.card[data-on="1"] .pick { background:var(--ok); border-color:var(--ok); color:var(--okfg); }

/* basket */
.rows { list-style:none; margin:0; padding:0; border-top:1px solid var(--line); }
.row { display:flex; align-items:center; gap:12px; padding:12px 0; border-bottom:1px solid var(--line); }
.row img { width:54px; height:72px; object-fit:cover; border-radius:2px; flex:0 0 auto; }
.rtxt { flex:1; min-width:0; }
.rtxt .b { font-size:9.5px; letter-spacing:.3em; text-transform:uppercase; color:var(--gold); }
.rtxt .n { font-family:var(--display); font-size:15.5px; color:var(--deep); }
.rtxt .s { font-size:12.5px; color:var(--muted); }
.rtxt .s.miss { color:#B4551F; }
.rp { font-family:var(--display); font-size:16px; color:var(--deep); font-variant-numeric:tabular-nums;
      white-space:nowrap; }
.rx { font:inherit; font-size:19px; line-height:1; color:var(--del); background:none; border:0;
      cursor:pointer; padding:4px 6px; border-radius:3px; }
.rx:hover, .rx:focus-visible { background:var(--del); color:#fff; }
.tot { display:flex; justify-content:space-between; align-items:baseline; padding:18px 0 4px; }
.tot span { font-size:12px; letter-spacing:.16em; text-transform:uppercase; color:var(--muted); }
.tot b { font-family:var(--display); font-weight:400; font-size:26px; color:var(--deep);
         font-variant-numeric:tabular-nums; }
.note { font-size:12.5px; color:var(--muted); margin:2px 0 18px; }
.checkout { display:flex; align-items:center; justify-content:center; gap:10px; width:100%;
            text-decoration:none; background:var(--ok); color:var(--okfg); border-radius:3px;
            padding:15px; font-size:15px; letter-spacing:.04em; }
.ic { width:20px; height:20px; flex:0 0 auto; }
.empty { text-align:center; color:var(--del); font-size:14px; padding-block:40px; }

footer { border-top:1px solid var(--line); margin-top:30px; padding-block:26px; text-align:center; }
footer p { margin:6px 0; font-size:13.5px; color:var(--muted); }
footer .num { font-family:var(--display); font-size:17px; color:var(--deep); font-variant-numeric:tabular-nums; }
footer .num a { color:inherit; text-decoration:none; border-bottom:1px solid var(--line); padding-bottom:1px; }
footer .num a:hover { color:var(--gold); border-bottom-color:var(--gold); }
footer .gfiche a { color:var(--deep); text-decoration:none; border-bottom:1px solid var(--line); padding-bottom:1px; }
footer .gfiche a:hover { color:var(--gold); border-bottom-color:var(--gold); }

/* home: newest pieces and packs */
.hsec { margin:24px 0 4px; }
.htitle { font-family:var(--display); font-weight:400; font-size:21px; color:var(--deep);
          letter-spacing:.02em; margin:0 0 10px; text-align:left; }
.hrow { display:flex; gap:12px; overflow-x:auto; scroll-snap-type:x proximity;
        padding:2px 2px 10px; margin-inline:-2px; -webkit-overflow-scrolling:touch; scrollbar-width:none; }
.hrow::-webkit-scrollbar { display:none; }
.mini { flex:0 0 138px; scroll-snap-align:start; display:flex; flex-direction:column; text-decoration:none;
        color:var(--fg); background:var(--surface); border:1px solid var(--line); border-radius:3px; overflow:hidden; }
.mph { display:block; aspect-ratio:3/4; background:var(--surface); position:relative; overflow:hidden; }
.mph img { position:absolute; inset:0; width:100%; height:100%; object-fit:cover; display:block; }
/* same frame for every picture; arrows only for a mouse (a phone swipes) */
.hwrap { position:relative; --mw:138px; }
.harr { display:none; }
@media (hover:hover) and (pointer:fine) {
  .harr { display:flex; position:absolute; top:calc(var(--mw) * 2 / 3 - 21px); z-index:2; width:42px; height:42px;
          align-items:center; justify-content:center; padding:0; cursor:pointer; border-radius:50%;
          background:var(--surface); border:1px solid var(--gold); box-shadow:0 2px 8px rgba(62,50,44,.22); }
  .harr svg { width:16px; height:16px; stroke:var(--deep); fill:none; stroke-width:2;
              stroke-linecap:round; stroke-linejoin:round; }
  .harr:hover { background:var(--gold); }
  .harr:hover svg { stroke:#fff; }
  .harr.hl { left:-12px; } .harr.hr { right:-12px; }
}
.mnm { font-family:var(--display); font-size:13.5px; line-height:1.25; padding:8px 9px 0; min-height:2.6em;
       display:-webkit-box; -webkit-line-clamp:2; -webkit-box-orient:vertical; overflow:hidden; }
.mpr { padding:4px 9px 10px; font-size:12.5px; color:var(--muted); font-variant-numeric:tabular-nums; }
@media (min-width:700px) { .mini { flex-basis:170px; } .hwrap { --mw:170px; } .htitle { font-size:23px; } }

/* social icons */
.social { display:flex; justify-content:center; gap:14px; margin:12px 0 2px; }
.social a { display:inline-flex; width:34px; height:34px; align-items:center; justify-content:center;
            color:var(--deep); border:1px solid var(--line); border-radius:50%; background:var(--surface);
            transition:color .15s, border-color .15s; }
.social a:hover { color:var(--gold); border-color:var(--gold); }
.social svg { width:17px; height:17px; }
footer .social { margin:14px 0 4px; }

/* pinned basket summary */
.sumbar { position:fixed; left:0; right:0; bottom:0; z-index:9; background:var(--surface);
          border-top:1px solid var(--ok); display:flex; align-items:center; gap:14px;
          justify-content:center; flex-wrap:wrap;
          padding:12px 16px calc(12px + env(safe-area-inset-bottom,0px)); }
.sumbar p { margin:0; font-size:13px; color:var(--muted); }
.sumbar p b { font-family:var(--display); font-size:19px; color:var(--deep); font-weight:400;
              font-variant-numeric:tabular-nums; }
.sumbar a { text-decoration:none; background:var(--ok); color:var(--okfg); border-radius:2px;
            padding:11px 20px; font-size:13px; letter-spacing:.05em; }
/* reassurance line under the price */
.reass { margin:0; padding:9px 10px; border:1px solid var(--line); border-radius:2px;
         background:var(--bg); font-size:12.5px; line-height:1.45; color:var(--muted); }
/* floating "Une question ?" button */
.askwa { position:fixed; right:14px; z-index:10; display:inline-flex; align-items:center; gap:8px;
         height:44px; padding:0 16px 0 12px; border-radius:999px; text-decoration:none;
         background:var(--ok); color:var(--okfg); font-size:14px; letter-spacing:.02em;
         box-shadow:0 2px 10px rgba(62,50,44,.28);
         bottom:calc(14px + max(var(--sbh,0px), env(safe-area-inset-bottom,0px))); }
.askwa svg { width:20px; height:20px; flex:0 0 auto; }
.askwa:hover { filter:brightness(1.07); }
.askwa:active { transform:scale(.97); }
/* reviews: newest first, then "Voir plus d'avis" */
.acard[hidden] { display:none; }
.avismore { text-align:center; padding-block:14px 4px; }
.avismore[hidden] { display:none; }
.morebtn { display:inline-flex; align-items:center; gap:9px; font:inherit; font-family:var(--display);
           font-size:16px; color:var(--deep); background:var(--surface); border:1px solid var(--gold);
           border-radius:999px; padding:11px 24px; cursor:pointer; }
.morebtn:hover { background:var(--gold); color:#fff; }
.morebtn svg { width:14px; height:14px; stroke:currentColor; fill:none; stroke-width:2;
               stroke-linecap:round; stroke-linejoin:round; }
.avismore .cnt { display:block; font-size:12.5px; color:var(--muted); margin-top:8px; }
@media (prefers-reduced-motion:reduce) { * { animation:none!important; transition:none!important; } }
</style>
</head>
<body>

<div class="wrap">

  <section id="home">
    <header>
      <h1>KOUTA DEALS</h1>
      <p class="tag">Iconic &middot; Chic &middot; Timeless</p>
{{SOCIAL}}      <div class="rule"></div>
      <p class="tag">Choisissez une cat&eacute;gorie</p>
    </header>
    <form class="srch" role="search" onsubmit="return false;">
      <div class="srow">
        <svg class="sic" viewBox="0 0 24 24" aria-hidden="true"><path fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" d="M10.5 3.5a7 7 0 1 0 0 14 7 7 0 0 0 0-14zm4.95 11.95L20.5 20.5"/></svg>
        <input id="q" class="sin" type="search" autocomplete="off" spellcheck="false"
               placeholder="Rechercher&nbsp;: Stitch, pyjama, torchon&hellip;" aria-label="Rechercher un article">
        <button class="sclr" id="qclr" type="button" aria-label="Effacer la recherche" hidden>&#10005;</button>
      </div>
    </form>
    <p class="howlink"><button type="button" id="howgo">Comment commander&nbsp;?<svg class="howarr" viewBox="0 0 24 24" aria-hidden="true"><path fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" d="M6 10l6 6 6-6"/></svg></button></p>
{{NEWS}}    <nav class="tiles">
{{TILES}}</nav>
{{STORY}}
{{AVIS}}
{{HOWTO}}
    <div class="share">
      <a class="sharebtn" href="https://wa.me/?text={{SHARE}}" target="_blank" rel="noopener">
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2a10 10 0 0 0-8.6 15l-1.3 4.8 4.9-1.3A10 10 0 1 0 12 2zm5.8 14.2c-.2.7-1.4 1.3-2 1.4-.5.1-1.1.1-1.8-.1-.4-.1-1-.3-1.7-.6-3-1.3-4.9-4.3-5-4.5-.2-.2-1.2-1.6-1.2-3s.7-2.1 1-2.4c.2-.3.6-.4.8-.4h.6c.2 0 .4 0 .7.5l.9 2.2c.1.2.1.4 0 .6l-.4.6-.3.3c-.1.1-.3.3-.1.6.2.3.8 1.3 1.7 2.1 1.1 1 2.1 1.3 2.4 1.5.3.1.5.1.7-.1l.9-1.1c.2-.2.4-.2.6-.1l2.1 1c.3.1.5.2.5.4.1.1.1.6-.1 1.1z"/></svg>
        Partager avec vos amis
      </a>
      <p>Faites d&eacute;couvrir notre univers sur WhatsApp</p>
    </div>
    <footer>
      <p class="eyebrow">Commandes &amp; assistance sur WhatsApp</p>
      <p class="fnote">Commandez facilement sur WhatsApp et contactez-nous pour toute question ou besoin d&rsquo;aide.</p>
      <p class="num"><a href="https://wa.me/{{WA}}">{{WA3}}</a></p>
      <p class="hours">Horaires de r&eacute;ponse&nbsp;: tous les jours de 09h00 &agrave; 21h00, sauf jours de f&ecirc;tes religieuses.</p>
      <p>Livraison gratuite &agrave; Essaouira &middot; ailleurs au Maroc&nbsp;: offerte d&egrave;s 1&nbsp;500&nbsp;DH, sinon 45&nbsp;DH</p>
      <p class="gfiche"><a href="https://www.google.com/maps/search/?api=1&amp;query=Kouta+Deals&amp;query_place_id=ChIJ-xMPr9fN6yMRzsF3AIBkEv0" target="_blank" rel="noopener">Voir notre fiche Google</a></p>
{{SOCIAL}}    </footer>
  </section>

  <section id="cat" hidden>
    <div class="bar">
      <a class="back pill" href="#/">&larr; Toutes les cat&eacute;gories</a>
      <h2 class="ctitle" id="ctitle"></h2>
      <form class="srch bsrch" role="search" onsubmit="return false;">
        <div class="srow">
          <svg class="sic" viewBox="0 0 24 24" aria-hidden="true"><path fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" d="M10.5 3.5a7 7 0 1 0 0 14 7 7 0 0 0 0-14zm4.95 11.95L20.5 20.5"/></svg>
          <input id="q2" class="sin" type="search" autocomplete="off" spellcheck="false"
                 placeholder="Rechercher&hellip;" aria-label="Rechercher un article">
          <button class="sclr" id="qclr2" type="button" aria-label="Effacer la recherche" hidden>&#10005;</button>
        </div>
      </form>
      <div class="filters" id="filters"></div>
    </div>
    <div class="fby" id="fby" hidden>
      <p class="fbyh">Filtrer par</p>
      <div class="frow" id="frowsz" hidden><span class="flab">Taille</span>
        <div class="filters" id="szfilters"></div></div>
      <div class="frow" id="frowse" hidden><span class="flab">Saison</span></div>
      <button class="fclr" id="fclr" type="button" hidden>Tout afficher</button>
    </div>
    <div class="subs" id="subs" hidden></div>
    <p class="count" id="count"></p>
    <div class="subintro" id="subintro" hidden>{{PYJINTRO}}</div>
    <p class="nores" id="nores" hidden>Aucun article ne correspond &agrave; votre recherche.<br>
      <button class="noresclr" id="noresclr" type="button">Effacer la recherche</button></p>
    <div class="grid" id="grid">
{{CARDS}}</div>
  </section>

  <section id="cart" hidden>
    <div class="bar">
      <button class="back pill" id="cback">&larr; Continuer mes achats</button>
      <h2 class="ctitle">Ma commande</h2>
    </div>
    <ul class="rows" id="rows"></ul>
    <div id="cartfoot" hidden>
      <div class="tot"><span>Total</span><b id="total"></b></div>
      <p class="note" id="cnote"></p>
      <a class="checkout" id="checkout" target="_blank" rel="noopener"><svg class="ic" viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M12 3C6.98 3 3 6.58 3 11c0 2.3 1.08 4.36 2.82 5.8L5 21l4.3-1.7c.85.23 1.75.35 2.7.35 5.02 0 9-3.58 9-8s-3.98-8-9-8z"/></svg> Envoyer ma commande sur WhatsApp</a>
    </div>
    <p class="empty" id="cempty">Votre commande est vide.</p>
  </section>

</div>
<a class="askwa" id="askwa" href="https://wa.me/{{WA}}" target="_blank" rel="noopener"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 20l1.3-4.2A8 8 0 1 1 8.4 18.8L4 20z"/><path d="M9.2 9.2c.3 2.2 2.4 4.3 4.6 4.6l1.2-1.1-1.9-1.1-.7.6c-.8-.4-1.4-1-1.8-1.8l.6-.7-1.1-1.9-1 1.4z"/></svg><span>Une question&nbsp;?</span></a>
<div class="sumbar" id="sumbar" hidden>
  <p id="sum"></p>
  <a href="#/panier">Voir ma commande</a>
</div>
<script>
(function(){
  var WA='{{WA}}', CUR='DH', FAMS={{FAMS}}, LEGACY={{LEGACY}}, SZFAMS={{SZFAMS}};
  var SEAS=['Été', 'Demi-saison', 'Hiver'];
  var home=document.getElementById('home'), catv=document.getElementById('cat'),
      cartv=document.getElementById('cart');
  var cards=[].slice.call(document.querySelectorAll('.card'));
  var subintro=document.getElementById('subintro');
  var ctitle=document.getElementById('ctitle'), filters=document.getElementById('filters'),
      count=document.getElementById('count');
  var rows=document.getElementById('rows'), total=document.getElementById('total'),
      cartfoot=document.getElementById('cartfoot'), cempty=document.getElementById('cempty'),
      cnote=document.getElementById('cnote'), checkout=document.getElementById('checkout');
  var sumbar=document.getElementById('sumbar'), sum=document.getElementById('sum');
  /* ---- "Une question ?" button, tab title ---- */
  var askwa=document.getElementById('askwa'), TITLE0=document.title;
  function setAsk(name){
    var t=name ? ("Bonjour, j'ai une question sur : "+name)
               : "Bonjour, j'ai une question sur un produit Kouta Deals";
    if(askwa) askwa.href='https://wa.me/'+WA+'?text='+encodeURIComponent(t);
    document.title = name ? (name+' · Kouta Deals') : TITLE0;
  }
  function placeAsk(){
    var h=(sumbar && !sumbar.hidden) ? sumbar.offsetHeight : 0;
    document.documentElement.style.setProperty('--sbh', h+'px');
  }
  window.addEventListener('resize',placeAsk);
  setAsk('');
  /* a product link opened cold: aim at the card again until the page has settled */
  var coldAim=(location.hash||'').indexOf('#/p/')===0;
  if(coldAim && 'scrollRestoration' in history){ try{ history.scrollRestoration='manual'; }catch(e){} }
  function settleOn(card){
    var stop=false, first=true;
    function off(){ stop=true; }
    ['wheel','touchstart','keydown','mousedown'].forEach(function(ev){
      window.addEventListener(ev,off,{once:true,passive:true}); });
    function aim(){
      if(stop || location.hash.indexOf('#/p/')!==0) return;
      var r=card.getBoundingClientRect(), mid=r.top+r.height/2, want=window.innerHeight/2;
      if(first || Math.abs(mid-want)>40){
        try{ card.scrollIntoView({block:'center'}); }catch(e){ card.scrollIntoView(); }
      }
      if(first){
        first=false; card.classList.add('lit');
        setTimeout(function(){ card.classList.remove('lit'); },2600);
      }
    }
    [80,350,800,1500,2500,4000].forEach(function(d){ setTimeout(aim,d); });
    window.addEventListener('load',function(){ setTimeout(aim,60); },{once:true});
    if(document.fonts && document.fonts.ready){ document.fonts.ready.then(function(){ setTimeout(aim,60); }); }
    setTimeout(function(){
      if('scrollRestoration' in history){ try{ history.scrollRestoration='auto'; }catch(e){} }
    },5000);
  }
  if(window.ResizeObserver){ try{ new ResizeObserver(placeAsk).observe(sumbar); }catch(e){} }
  placeAsk();
  var fby=document.getElementById('fby'), szf=document.getElementById('szfilters'),
      frowsz=document.getElementById('frowsz'), frowse=document.getElementById('frowse'),
      fclr=document.getElementById('fclr'), seasonHome=filters.parentNode,
      subsbox=document.getElementById('subs');
  var cur={fam:0, sub:'', f:'all', sz:[], q:'', qw:[]};
  function famIndex(key){
    for(var i=0;i<FAMS.length;i++){ if(FAMS[i].k===key) return i; }
    return -1;
  }

  /* ---- search ---- */
  var qin=document.getElementById('q'), qin2=document.getElementById('q2'),
      qclr=document.getElementById('qclr'), qclr2=document.getElementById('qclr2'),
      nores=document.getElementById('nores'),
      noresclr=document.getElementById('noresclr');
  var qtimer=null;
  /* lower case, accents off, punctuation to spaces: "Été" and "ete" match */
  function nrm(s){
    s=String(s==null?'':s).toLowerCase();
    try{ s=s.normalize('NFD').replace(/[̀-ͯ]/g,''); }catch(e){}
    return s.replace(/[^a-z0-9]+/g,' ').replace(/^ +| +$/g,'');
  }
  /* "torchons" finds what "torchon" finds: a plural s or x is dropped from the word typed */
  var NOSTEM=' bois tapis pois gros bras dos repos corps temps pays fois mois noix voix prix choix croix ';
  function stem(w){
    if(w.length>3 && /[sx]$/.test(w) && !/ss$/.test(w) && NOSTEM.indexOf(' '+w+' ')<0) return w.slice(0,-1);
    return w;
  }
  /* what one card can be found by: name, brand, category, description */
  function hay(c){
    if(c._hay==null){
      var raw=[c.getAttribute('data-name')||'', c.getAttribute('data-brand')||'',
               c.getAttribute('data-cat')||'', c.getAttribute('data-descr')||''].join(' ');
      /* "l'oréal" is also kept as "loreal", so both spellings find it */
      c._hay=nrm(raw)+' '+nrm(raw.replace(/['\u2019\u2018\x60\u00b4\u02bc]/g,''));
    }
    return c._hay;
  }
  function hit(c,words){
    if(!words.length) return false;
    var h=hay(c);
    for(var i=0;i<words.length;i++){ if(h.indexOf(words[i])<0) return false; }
    return true;
  }
  function toggleClr(){
    if(qclr)  qclr.hidden  = !(qin  && qin.value);
    if(qclr2) qclr2.hidden = !(qin2 && qin2.value);
  }
  function clearSearch(){
    if(qtimer){ clearTimeout(qtimer); qtimer=null; }
    if(qin)  qin.value='';
    if(qin2) qin2.value='';
    toggleClr();
    cur.q=''; cur.qw=[];
    if(location.hash==='#/' || location.hash==='') { openHome(); } else { location.hash='#/'; }
  }

  /* the sizes a card offers, read from its own size picker */
  function sizesOf(c){
    return [].slice.call(c.querySelectorAll('[data-size] option')).map(function(o){ return o.value; });
  }
  var SZORDER=['XS','S','M','L','XL','XXL'];
  function szcmp(a,b){
    var ia=SZORDER.indexOf(a), ib=SZORDER.indexOf(b);
    if(ia>=0&&ib>=0) return ia-ib;
    if(ia>=0) return -1;
    if(ib>=0) return 1;
    return a.localeCompare(b,'fr',{numeric:true});
  }
  fclr.addEventListener('click',function(){ cur.sz=[]; apply(); });

  function money(n){ return n.toLocaleString('fr-FR')+' '+CUR; }

  // keep each card's own first photo for the basket thumbnail
  cards.forEach(function(c){
    var main=c.querySelector('.shot img');
    c._hero=main.getAttribute('src');
    c.querySelectorAll('.th').forEach(function(t){
      t.addEventListener('click',function(){
        main.src=t.dataset.src;
        c.querySelectorAll('.th').forEach(function(o){ o.classList.toggle('on',o===t); });
      });
    });
  });

  function picked(){ return cards.filter(function(c){ return c.dataset.on==='1'; }); }
  function sizeOf(c){ var s=c.querySelector('[data-size]'); return s&&s.value?s.value:''; }
  function qtyOf(c){ return Math.max(1, parseInt(c.dataset.qty||'1',10)||1); }
  function maxQty(c){ var s=parseInt(c.dataset.stock||'',10);
    return (isFinite(s)&&s>0)? s : 99; }
  function setQty(c,n){
    var mx=maxQty(c);
    n=Math.min(mx,Math.max(1,n));
    c.dataset.qty=String(n);
    var o=c.querySelector('[data-qty]'); if(o) o.textContent=n;
    var d=c.querySelector('[data-dec]'); if(d) d.disabled=(n<=1);
    var u=c.querySelector('[data-inc]'); if(u) u.disabled=(n>=mx);
    var w=c.querySelector('[data-max]'); if(w) w.hidden=!(n>=mx&&mx<99);
    refresh();
  }
  function lineTotal(c){
    var raw=String(c.dataset.price||'').replace(/[\s\u00a0\u202f]/g,'')
                                        .replace(/,(?=\d{3}(\D|$))/g,'');
    return (parseFloat(raw)||0)*qtyOf(c);
  }
  function hasSize(c){ return !!c.querySelector('[data-size]'); }

  function message(list){
    var t=0, lines=[];
    list.forEach(function(c){
      var q=qtyOf(c); t+=lineTotal(c);
      var sz=sizeOf(c), det='';
      if(hasSize(c)) det=' ('+(sz?('taille '+sz):'taille \u00e0 pr\u00e9ciser')+')';
      var br=(c.dataset.brand||'').replace(/^\s+|\s+$/g,'');
      lines.push('\u2022 '+(q>1?q+' \u00d7 ':'')+(br?br+' \u2014 ':'')+c.dataset.name
                 +det+(c.dataset.price?' \u2014 '+money(lineTotal(c)):''));
    });
    return {total:t, text:'Bonjour Kouta Deals, je souhaite commander :\n'+lines.join('\n')
                        +'\n\nTotal : '+money(t)};
  }

  function drawCart(){
    var list=picked(); rows.innerHTML='';
    var m=message(list);
    list.forEach(function(c){
      var sz=sizeOf(c);
      var li=document.createElement('li'); li.className='row';
      var im=document.createElement('img'); im.src=c._hero; im.alt=(c.dataset.name||'')+' \u2013 Kouta Deals';
      var tx=document.createElement('div'); tx.className='rtxt';
      tx.innerHTML='<div class="b"></div><div class="n"></div><div class="s"></div>';
      tx.querySelector('.b').textContent=c.dataset.brand;
      tx.querySelector('.n').textContent=c.dataset.name;
      var s=tx.querySelector('.s');
      if(hasSize(c)){
        s.textContent=sz?('Taille '+sz):'Taille \u00e0 pr\u00e9ciser';
        if(!sz) s.className='s miss';
      } else { s.textContent=''; }
      var q=qtyOf(c);
      var qd=document.createElement('div'); qd.className='q';
      qd.textContent=(q>1? q+' \u00d7 ' : '')+(c.dataset.label||'');
      tx.appendChild(qd);
      var p=document.createElement('div'); p.className='rp';
      p.textContent=c.dataset.price?money(lineTotal(c)):'';
      var x=document.createElement('button'); x.className='rx'; x.type='button';
      x.setAttribute('aria-label','Retirer'); x.textContent='\u00d7';
      x.addEventListener('click',function(){ setPick(c,false); });
      li.appendChild(im); li.appendChild(tx); li.appendChild(p); li.appendChild(x);
      rows.appendChild(li);
    });
    var any=list.length>0;
    cartfoot.hidden=!any; cempty.hidden=any;
    if(any){
      total.textContent=money(m.total);
      var miss=list.filter(function(c){ return hasSize(c) && !sizeOf(c); }).length;
      cnote.textContent=miss? (miss>1? miss+' articles sans taille \u2014 \u00e0 pr\u00e9ciser avec Kouta Deals'
                                     : '1 article sans taille \u2014 \u00e0 pr\u00e9ciser avec Kouta Deals')
                            : 'Livraison gratuite sur Essaouira \u00b7 ailleurs au Maroc : offerte d\u00e8s 1\u00a0500\u00a0DH, 45\u00a0DH en dessous';
      checkout.href='https://wa.me/'+WA+'?text='+encodeURIComponent(m.text);
    }
  }

  function refresh(){
    var list=picked();
    sumbar.hidden = !list.length || !cartv.hidden;
    if(list.length){
      var m=message(list);
      var n=list.reduce(function(a,c){ return a+qtyOf(c); },0);
      sum.innerHTML=n+(n>1?' articles':' article')
                    +' &nbsp;&middot;&nbsp; <b>'+money(m.total)+'</b>';
    }
    if(!cartv.hidden) drawCart();
    saveCart();
  }

  /* the basket is kept in this browser from one visit to the next */
  var CKEY='kd_cart_v1', cartReady=false;
  function saveCart(){
    if(!cartReady) return;
    try{
      var l=picked().map(function(c){ return {k:c.dataset.slug, q:qtyOf(c), s:sizeOf(c)}; });
      if(l.length) localStorage.setItem(CKEY, JSON.stringify(l)); else localStorage.removeItem(CKEY);
    }catch(e){}
  }
  function restoreCart(){
    try{
      var l=JSON.parse(localStorage.getItem(CKEY)||'[]');
      if(!Array.isArray(l)) l=[];
      l.forEach(function(it){
        var c=cards.filter(function(x){ return x.dataset.slug===it.k; })[0];
        if(!c || c.dataset.sold==='1' || !c.querySelector('.pick')) return;
        var s=c.querySelector('[data-size]');
        if(s && it.s){
          for(var i=0;i<s.options.length;i++){ if(s.options[i].value===it.s){ s.value=it.s; break; } }
        }
        setQty(c, parseInt(it.q,10)||1);
        setPick(c,true);
      });
    }catch(e){}
    cartReady=true;
    saveCart();
  }

  function setPick(c,on){
    c.dataset.on=on?'1':'0';
    var b=c.querySelector('.pick');
    b.setAttribute('aria-pressed',String(on));
    b.querySelector('span').textContent=on?'\u2713 Ajout\u00e9':'Ajouter';
    refresh();
  }

  cards.forEach(function(c){
    var pk=c.querySelector('.pick');
    if(pk) pk.addEventListener('click',function(){
      setPick(c,c.dataset.on!=='1');
    });
    var s=c.querySelector('[data-size]');
    if(s) s.addEventListener('change',refresh);
    var dec=c.querySelector('[data-dec]'), inc=c.querySelector('[data-inc]');
    if(dec) dec.addEventListener('click',function(){ setQty(c,qtyOf(c)-1); });
    if(inc) inc.addEventListener('click',function(){ setQty(c,qtyOf(c)+1); });
    if(dec) dec.disabled=true;
  });

  function pyjView(){
    var on = !cur.q && cur.sub==='pyjamas' && FAMS[cur.fam] && FAMS[cur.fam].k==='nuit';
    if(subintro) subintro.hidden=!on;
    if(!cur.q && FAMS[cur.fam] && FAMS[cur.fam].k==='nuit') ctitle.textContent=on?'Pyjamas femme':FAMS[cur.fam].t;
  }
  function apply(){
    pyjView();
    var n=0, shown=0, firstSold=null;
    cards.forEach(function(c){
      var on = cur.q
               ? hit(c, cur.qw)
               : (c.dataset.fam===FAMS[cur.fam].k
                  && (!cur.sub || c.dataset.sub===cur.sub)
                  && (cur.f==='all'||c.dataset.season===cur.f||c.dataset.season==='*')
                  && (!cur.sz.length||cur.sz.some(function(z){ return sizesOf(c).indexOf(z)>=0; })));
      if(on && !cur.q && cur.sub==='pyjamas' && c.dataset.sold==='1') on=false;
      c.hidden=!on;
      if(on){
        shown++;
        if(c.dataset.sold==='1'){ if(!firstSold) firstSold=c; }
        else n++;
      }
    });
    var hd=document.getElementById('soldhead');
    if(!hd){
      hd=document.createElement('p');
      hd.id='soldhead'; hd.className='soldhead';
      hd.innerHTML='<span>D\u00e9j\u00e0 vendus</span>';
    }
    if(firstSold) firstSold.parentNode.insertBefore(hd,firstSold);
    else if(hd.parentNode) hd.parentNode.removeChild(hd);
    if(cur.q){
      count.textContent = shown? (n+(n>1?' modèles':' modèle')) : '';
      if(nores) nores.hidden = shown>0;
    } else {
      count.textContent=n+(n>1?' modèles':' modèle');
      if(nores) nores.hidden=true;
    }
    [].slice.call(filters.children).forEach(function(ch){
      ch.setAttribute('aria-pressed',String(ch.dataset.f===cur.f));
    });
    [].slice.call(szf.children).forEach(function(ch){
      ch.setAttribute('aria-pressed',String(ch.dataset.sz===''?!cur.sz.length:cur.sz.indexOf(ch.dataset.sz)>=0));
    });
    [].slice.call(subsbox.children).forEach(function(ch){
      ch.setAttribute('aria-pressed',String((ch.dataset.sub||'')===cur.sub));
    });
    fclr.hidden=!cur.sz.length;
  }

  function openFam(i, sub){
    cur.fam=i; cur.sub=sub||''; cur.f='all'; cur.sz=[]; cur.q=''; cur.qw=[];
    if(qin2) qin2.value=''; toggleClr();
    var F=FAMS[i];
    ctitle.textContent=F.t;
    /* the shelves of this aisle, "Tout voir" first */
    subsbox.innerHTML='';
    if(F.s && F.s.length){
      [{k:'',t:'Tout voir'}].concat(F.s).forEach(function(sv){
        var b=document.createElement('button'); b.className='chip'; b.type='button';
        b.dataset.sub=sv.k; b.textContent=sv.t;
        b.addEventListener('click',function(){
          cur.sub=sv.k;
          var nh='#/r/'+F.k+(sv.k?('/'+sv.k):'');
          try{ history.replaceState(null,'',nh); }catch(e){}
          apply();
        });
        subsbox.appendChild(b);
      });
    }
    subsbox.hidden=!(F.s && F.s.length);
    var present=SEAS.filter(function(s){
      return cards.some(function(c){ return c.dataset.fam===F.k && c.dataset.season===s; });
    });
    filters.innerHTML='';
    if(present.length>1){
      ['all'].concat(present).forEach(function(f){
        var b=document.createElement('button'); b.className='chip'; b.type='button';
        b.dataset.f=f; b.textContent=(f==='all'?'Tout':f);
        b.addEventListener('click',function(){ cur.f=f; apply(); });
        filters.appendChild(b);
      });
    }
    /* the size filter, only in the aisles that ask for it */
    szf.innerHTML='';
    if(SZFAMS.indexOf(F.k)>=0){
      var seen=[];
      cards.forEach(function(c){
        if(c.dataset.fam!==F.k||c.dataset.sold==='1') return;
        sizesOf(c).forEach(function(s){ if(s&&seen.indexOf(s)<0) seen.push(s); });
      });
      seen.sort(szcmp);
      if(seen.length>1){
        [''].concat(seen).forEach(function(s){
          var b=document.createElement('button'); b.className='chip'; b.type='button';
          b.dataset.sz=s; b.textContent=(s===''?'Toutes':s);
          b.addEventListener('click',function(){ if(s===''){ cur.sz=[]; } else { var ix=cur.sz.indexOf(s); if(ix>=0){ cur.sz.splice(ix,1); } else { cur.sz.push(s); } } apply(); });
          szf.appendChild(b);
        });
      }
      frowse.appendChild(filters);
      frowsz.hidden=(seen.length<=1);
      frowse.hidden=(filters.children.length===0);
      fby.hidden=(frowsz.hidden&&frowse.hidden);
      count.hidden=!fby.hidden;
    } else {
      seasonHome.appendChild(filters);
      fby.hidden=true; count.hidden=false;
    }
    apply();
    home.hidden=true; cartv.hidden=true; catv.hidden=false;
    refresh(); window.scrollTo(0,0);
  }
  function openHome(){
    cur.q=''; cur.qw=[]; cur.sub='';
    if(subsbox){ subsbox.innerHTML=''; subsbox.hidden=true; }
    if(qin)  qin.value='';
    if(qin2) qin2.value='';
    toggleClr();
    if(nores) nores.hidden=true;
    catv.hidden=true; cartv.hidden=true; home.hidden=false;
    refresh(); window.scrollTo(0,0);
  }

  /* the results live in the same view as a category, so the cards keep their
     own options and their working "Ajouter" button */
  function openSearch(q){
    var fromHome = (document.activeElement===qin);
    cur.q=q; cur.qw=nrm(q).split(' ').filter(function(w){ return !!w; }).map(stem);
    cur.f='all'; cur.sz=[]; cur.sub='';
    if(subsbox){ subsbox.innerHTML=''; subsbox.hidden=true; }
    ctitle.textContent='Résultats pour « '+q+' »';
    filters.innerHTML='';
    seasonHome.appendChild(filters);
    fby.hidden=true; count.hidden=false;
    if(qin  && qin.value!==q)  qin.value=q;
    if(qin2 && qin2.value!==q) qin2.value=q;
    toggleClr();
    apply();
    home.hidden=true; cartv.hidden=true; catv.hidden=false;
    refresh();
    /* the home field is hidden now, so carry the cursor over to the one in the bar */
    if(fromHome && qin2){
      try{ qin2.focus(); qin2.setSelectionRange(qin2.value.length, qin2.value.length); }catch(e){}
    } else { window.scrollTo(0,0); }
  }
  function openCart(){
    home.hidden=true; catv.hidden=true; cartv.hidden=false;
    drawCart(); refresh(); window.scrollTo(0,0);
  }

  document.getElementById('cback').addEventListener('click',function(){
    if(history.length>1) history.back(); else location.hash='#/';
  });

  function route(){
    var h=location.hash||'#/';
    setAsk('');
    /* an aisle, and the shelf inside it */
    if(h.indexOf('#/r/')===0){
      var bits=h.slice(4).split('/');
      var fi=famIndex(decodeURIComponent(bits[0]||''));
      if(fi<0) return openHome();
      var sb=decodeURIComponent(bits[1]||'');
      var okSub=(FAMS[fi].s||[]).some(function(x){ return x.k===sb; });
      return openFam(fi, okSub?sb:'');
    }
    /* an address shared before the aisles existed */
    if(h.indexOf('#/c/')===0){
      var n=parseInt(h.slice(4),10);
      if(n>=0 && n<LEGACY.length){ location.replace('#/r/'+LEGACY[n]); return; }
      return openHome();
    }
    if(h.indexOf('#/q/')===0){
      var q='';
      try{ q=decodeURIComponent(h.slice(4).replace(/\+/g,'%20')); }catch(e){ q=h.slice(4); }
      q=q.slice(0,80).trim();
      if(nrm(q)) return openSearch(q);
      return openHome();
    }
    if(h.indexOf('#/p/')===0){
      var sg=decodeURIComponent(h.slice(4)).replace(/[^A-Za-z0-9-]/g,'');
      var card=sg?document.querySelector('.card[data-slug="'+sg+'"]'):null;
      if(card){
        var ci=famIndex(card.getAttribute('data-fam'));
        openFam(ci<0?0:ci, '');
        /* the title is the product's own category, not its aisle */
        var pc=card.getAttribute('data-cat');
        if(pc) ctitle.textContent=pc;
        setAsk(card.getAttribute('data-name')||'');
        settleOn(card);
        return;
      }
      return openHome();
    }
    if(h==='#/panier') return openCart();
    openHome();
  }

  /* ---- share one article ---- */
  document.addEventListener('click',function(ev){
    var b=(ev.target&&ev.target.closest)?ev.target.closest('.shr'):null;
    if(!b) return;
    ev.preventDefault(); ev.stopPropagation();
    var c=b.closest('.card'); if(!c) return;
    var nm=c.getAttribute('data-name')||'';
    var br=c.getAttribute('data-brand')||'';
    var pr=c.getAttribute('data-label')||'';
    var sg=c.getAttribute('data-slug')||'';
    var url='{{SITE}}/p/'+sg+'/';
    var txt=nm+(br?' \u2014 '+br:'')+(pr?'\n'+pr:'');
    if(navigator.share){
      navigator.share({title:nm,text:txt,url:url})['catch'](function(){});
    }else{
      window.open('https://wa.me/?text='+encodeURIComponent(txt+'\n'+url),'_blank','noopener');
    }
  });
  /* ---- the search fields ---- */
  function askSearch(text, now){
    if(qtimer){ clearTimeout(qtimer); qtimer=null; }
    var go=function(){
      qtimer=null;
      var t=String(text||'').trim();
      if(!nrm(t)){
        if(location.hash.indexOf('#/q/')===0) location.hash='#/';
        return;
      }
      var nh='#/q/'+encodeURIComponent(t);
      if(location.hash.indexOf('#/q/')===0){
        try{ history.replaceState(null,'',nh); openSearch(t); return; }catch(e){}
      }
      if(location.hash===nh) openSearch(t); else location.hash=nh;
    };
    if(now) go(); else qtimer=setTimeout(go,260);
  }
  [qin,qin2].forEach(function(el){
    if(!el) return;
    el.addEventListener('input',function(){
      var other=(el===qin?qin2:qin);
      if(other) other.value=el.value;
      toggleClr();
      askSearch(el.value,false);
    });
    el.addEventListener('keydown',function(ev){
      if(ev.key==='Enter'||ev.keyCode===13){
        ev.preventDefault();
        askSearch(el.value,true);
        try{ el.blur(); }catch(e){}
      }
    });
  });
  [qclr,qclr2,noresclr].forEach(function(b){
    if(!b) return;
    b.addEventListener('click',function(){ clearSearch(); });
  });

  /* ---- "Comment commander ?" at the top of the home page ---- */
  (function(){
    var b=document.getElementById('howgo'), sec=document.querySelector('.howto');
    if(!b||!sec) return;
    b.addEventListener('click',function(){
      try{ sec.scrollIntoView({behavior:'smooth',block:'start'}); }
      catch(e){ sec.scrollIntoView(); }
    });
  })();

  restoreCart();
  window.addEventListener('hashchange',route);
  route();
})();

/* ---- home rows: arrows for a mouse ---- */
(function(){
  var wraps=document.querySelectorAll('.hwrap');
  Array.prototype.forEach.call(wraps,function(w){
    var row=w.querySelector('.hrow'), L=w.querySelector('.hl'), R=w.querySelector('.hr');
    if(!row||!L||!R) return;
    function upd(){
      var max=row.scrollWidth-row.clientWidth;
      L.hidden = !(row.scrollLeft>2);
      R.hidden = !(max>4 && row.scrollLeft<max-2);
    }
    function go(d){
      var step=Math.max(160,Math.round(row.clientWidth*0.8))*d;
      try{ row.scrollBy({left:step,behavior:'smooth'}); }catch(e){ row.scrollLeft+=step; }
    }
    L.addEventListener('click',function(){ go(-1); });
    R.addEventListener('click',function(){ go(1); });
    row.addEventListener('scroll',upd,{passive:true});
    window.addEventListener('resize',upd);
    window.addEventListener('hashchange',function(){ setTimeout(upd,60); });
    if(window.ResizeObserver){ try{ new ResizeObserver(upd).observe(row); }catch(e){} }
    upd();
  });
})();

/* ---- "En savoir plus": the product description ---- */
(function(){
  var ov=null;
  function esc(s){ return String(s).replace(/[&<>"]/g,function(c){
    return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]; }); }
  function onKey(ev){ if(ev.key==='Escape') shut(true); }
  function shut(goBack){
    if(!ov) return;
    if(ov.parentNode) ov.parentNode.removeChild(ov);
    ov=null;
    document.removeEventListener('keydown',onKey);
    if(goBack){ try{ if(history.state && history.state.kdInfo) history.back(); }catch(e){} }
  }
  document.addEventListener('click',function(ev){
    var t=ev.target; if(!t || !t.closest) return;
    var b=t.closest('.more'); if(!b) return;
    var card=b.closest('article.card'); if(!card) return;
    var txt=card.getAttribute('data-descr')||''; if(!txt) return;
    shut(false);
    var paras=txt.split(/\n\s*\n/).map(function(p){
      return '<p class="t">'+esc(p).replace(/\n/g,'<br>')+'</p>'; }).join('');
    ov=document.createElement('div');
    ov.className='infowrap';
    ov.innerHTML='<div class="infobox" role="dialog" aria-modal="true">'
      +'<button class="infox" type="button" aria-label="Fermer">&#10005;</button>'
      +'<p class="ib">'+esc(card.getAttribute('data-brand')||'')+'</p>'
      +'<h4>'+esc(card.getAttribute('data-name')||'')+'</h4>'+paras+'</div>';
    document.body.appendChild(ov);
    ov.addEventListener('click',function(e2){ if(e2.target===ov) shut(true); });
    ov.querySelector('.infox').onclick=function(){ shut(true); };
    document.addEventListener('keydown',onKey);
    try{ history.pushState({kdInfo:1},''); }catch(e){}
  });
  window.addEventListener('popstate',function(){ if(ov) shut(false); });
})();
</script>
<script>
/* reviews: the newest ones first, a button for the rest */
(function(){
  var SEC=document.getElementById('avisSec');
  if(!SEC) return;
  var open=false, box=null, btn=null, cnt=null;
  var UP='<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3 10l5-5 5 5"/></svg>',
      DN='<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3 6l5 5 5-5"/></svg>';
  function ensure(){
    if(box) return;
    var foot=SEC.querySelector('.avisfoot'), grid=SEC.querySelector('.agrid');
    if(!grid) return;
    box=document.createElement('div'); box.className='avismore'; box.hidden=true;
    btn=document.createElement('button'); btn.type='button'; btn.className='morebtn';
    cnt=document.createElement('span'); cnt.className='cnt';
    box.appendChild(btn); box.appendChild(cnt);
    grid.parentNode.insertBefore(box, foot||grid.nextSibling);
    btn.addEventListener('click',function(){
      open=!open; fit();
      if(!open){
        try{ SEC.scrollIntoView({behavior:'smooth',block:'start'}); }catch(e){ SEC.scrollIntoView(); }
      }
    });
  }
  function fit(){
    var grid=SEC.querySelector('.agrid'); if(!grid) return;
    ensure(); if(!box) return;
    var cards=[].slice.call(grid.querySelectorAll('.acard'));
    var c=Math.max(1, getComputedStyle(grid).gridTemplateColumns.split(' ').filter(Boolean).length);
    var lim=Math.ceil(8/c)*c;            /* full rows only: 9 on 3 columns, 8 on 1, 2 or 4 */
    if(cards.length<=lim){
      cards.forEach(function(el){ el.hidden=false; });
      box.hidden=true; return;
    }
    cards.forEach(function(el,i){ el.hidden = !open && i>=lim; });
    var rest=cards.length-lim;
    box.hidden=false;
    btn.setAttribute('aria-expanded', open?'true':'false');
    btn.innerHTML = open ? ('Voir moins '+UP) : ('Voir plus d’avis '+DN);
    cnt.textContent = open ? ('Revenir aux '+lim+' plus récents')
                           : (rest+(rest>1?' autres avis':' autre avis'));
  }
  window.kdFitAvis=fit;
  var rt=null;
  window.addEventListener('resize',function(){ clearTimeout(rt); rt=setTimeout(fit,120); });
  fit();
})();
</script>
<script>
/* The reviews are read live, so one sent through a personal link shows up by
   itself, without waiting for the next publication.  If this call fails the
   page simply keeps the reviews that were built into it. */
(function(){
  var API = '{{API}}';
  var SEC = document.getElementById('avisSec');
  if (!API || !SEC || !window.fetch) return;
  var SHOTS = {{SHOTS}};
  function esc(s){ return String(s==null?'':s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;'); }
  function norm(s){ return String(s||'').toLowerCase().replace(/[^a-z0-9]+/g,''); }
  function when(d){ var m=/^\s*(\d{1,2})[\/.\-](\d{1,2})[\/.\-](\d{2,4})/.exec(d||'');
                    if(!m) return 0; var y=+m[3]; if(y<100) y+=2000;
                    return y*10000 + (+m[2])*100 + (+m[1]); }
  var MOIS=['janvier','f\u00e9vrier','mars','avril','mai','juin','juillet',
            'ao\u00fbt','septembre','octobre','novembre','d\u00e9cembre'];
  function mois(d){ var m=/^\s*(\d{1,2})[\/.\-](\d{1,2})[\/.\-](\d{2,4})/.exec(d||'');
                    if(!m) return ''; var y=+m[3]; if(y<100) y+=2000;
                    var k=+m[2]; if(!(k>=1&&k<=12)) return '';
                    return MOIS[k-1]+' '+y; }
  function stars(n){ var s='<span class="stars">', i;
    for(i=0;i<n;i++) s+='\u2605';
    if(n<5){ s+='<span class="off">'; for(i=n;i<5;i++) s+='\u2605'; s+='</span>'; }
    return s+'</span>'; }
  var TICK='<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M8 0a8 8 0 100 16A8 8 0 008 0zm-1 11.5L3.5 8 4.9 6.6 7 8.7l4.1-4.1 1.4 1.4L7 11.5z"/></svg>';
  fetch(API, { method:'POST', headers:{ 'Content-Type':'text/plain;charset=utf-8' },
               body: JSON.stringify({ action:'avisPub' }) })
    .then(function(r){ return r.json(); })
    .then(function(j){
      if(!j || !j.ok || !j.rows) return;
      var rows = j.rows.filter(function(a){ return a && a.t && a.who; });
      rows.sort(function(a,b){ return when(b.d) - when(a.d); });
      rows = rows.slice(0, 200);
      if(!rows.length) return;
      var tot = 0, html = '';
      rows.forEach(function(a){
        var n = parseInt(a.n, 10); if(!(n>=1 && n<=5)) n = 5; tot += n;
        var hit  = a.p ? SHOTS[norm(a.p)] : null;
        var shot = hit ? ('<div class="aprod"><img src="'+hit[1]+'" alt="'+esc(hit[2])+' \u2013 Kouta Deals" loading="lazy" width="50" height="66">'
                        + '<div><div class="pn">'+esc(hit[0])+'</div><div class="pp">'+esc(hit[2])+'</div></div></div>') : '';
        var pic   = a.ph ? '<div class="aphoto"><img src="'+esc(a.ph)+'" alt="Photo envoy\u00e9e par une cliente \u2013 Kouta Deals" loading="lazy"></div>' : '';
        var bits  = []; if(a.city) bits.push(a.city);
        var mm    = mois(a.d); if(mm) bits.push(mm);
        var city  = bits.length ? '<span>'+esc(bits.join(' \u00b7 '))+'</span>' : '';
        var badge = a.v ? '<span class="aver">'+TICK+' Achat v\u00e9rifi\u00e9</span>' : '';
        html += '<article class="acard">' + stars(n) + '<p class="q">'
              + esc(a.t).replace(/\n/g,'<br>') + '</p>' + pic + shot
              + '<div class="afoot"><div class="aname">'+esc(a.who)+city+'</div>'+badge+'</div></article>';
      });
      var grid = SEC.querySelector('.agrid');
      if (grid) grid.innerHTML = html;
      if (window.kdFitAvis) window.kdFitAvis();
      var sc = SEC.querySelector('.score');
      if (sc) {
        var avg = tot / rows.length;
        sc.innerHTML = stars(Math.round(avg))
          + '<span class="n">' + (Math.round(avg*10)/10).toString().replace('.', ',') + '</span>'
          + '<span class="c">sur ' + rows.length + ' avis publi'
          + (rows.length > 1 ? '\u00e9s' : '\u00e9') + '</span>';
        sc.hidden = false;
      }
      var sub = document.getElementById('avisSub');
      if (sub) sub.innerHTML = 'Quelques mots de celles qui nous ont fait confiance';
    })['catch'](function(){});
})();
</script>
</body>
</html>
"""

if __name__ == "__main__":
    main()
