#!/usr/bin/env python3
"""flowzz+ Produkt-Metadaten-Index (Bilder, Highlights, Beschreibung).

Quelle: dieselbe JSON-API wie die Website (/api/v1/views/<cat>/<slug>).
Delta-Crawler mit Resume; Ausgabe data/product-meta.json.gz.

Felder je Produkt (kompakt):
  i   Bilder (klein, 400x400, in Reihenfolge der Website-Galerie)
  h   Highlights [[content, icon-hash], ...]
  d   Produktbeschreibung
  s   Strain-Slug (Name/Beschreibung in root.strains)
  m   Medizinische Community-Angaben (medicalUsage)
  n   Nebenwirkungen (sideEffects)
  rc  Anzahl Bewertungen
  rt  Bewertungsschnitt
  oc  Anzahl Angebote
  p   Preis (min_price)
  l   labCertified
"""
import argparse
import gzip
import hashlib
import json
import os
import random
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

UA = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
                    '(KHTML, like Gecko) Chrome/131.0 Safari/537.36',
      'Accept': 'application/json'}
BASE = 'https://flowzz.com'
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, 'data')
PROGRESS = os.path.join(DATA, 'meta-progress.json.gz')
ICON_DIR = os.path.join(DATA, 'icon-svg-cache')
OUT = os.path.join(DATA, 'product-meta.json.gz')
META = os.path.join(DATA, 'product-meta.meta.json')

lock = threading.Lock()
stats = {'ok': 0, 'fail': 0, 'http_429': 0}
RPS = 1.0
RPS_MIN = 0.35
_cooldown = [0.0]
_next_slot = [0.0]


def log(*a):
    print(*a, flush=True)


def rate_limit():
    while True:
        with lock:
            now = time.time()
            wait = max(0.0, _next_slot[0] - now, _cooldown[0] - now)
            if wait <= 0:
                _next_slot[0] = now + 1.0 / RPS
                return
        time.sleep(min(wait, 0.25))


def penalize(seconds):
    global RPS
    with lock:
        until = time.time() + seconds
        if until > _cooldown[0]:
            _cooldown[0] = until
        RPS = max(RPS_MIN, RPS * 0.6)


def get_json(path, tries=4):
    last = None
    for attempt in range(tries):
        rate_limit()
        try:
            req = urllib.request.Request(BASE + path, headers=UA)
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.status, json.loads(r.read().decode('utf-8', 'ignore'))
        except urllib.error.HTTPError as e:
            last = e.code
            if e.code in (429, 503, 502):
                with lock:
                    stats['http_429'] += 1
                wait = 8 * (attempt + 1) + random.uniform(0, 3)
                penalize(wait)
                log(f'  ! HTTP {e.code} – Cooldown {wait:.0f}s')
                time.sleep(wait)
                continue
            return e.code, None
        except Exception as e:
            last = str(e)
            time.sleep(1.5 + attempt)
    return f'ERR:{last}', None


def fetch_icon(url):
    if not url or not url.startswith('https://assets-new.flowzz.com/'):
        return None
    h = hashlib.sha1(url.encode()).hexdigest()[:16]
    os.makedirs(ICON_DIR, exist_ok=True)
    p = os.path.join(ICON_DIR, h + '.svg')
    if not os.path.exists(p):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': UA['User-Agent']})
            data = urllib.request.urlopen(req, timeout=20).read()
            if data.startswith(b'<svg') or b'<svg' in data[:400]:
                tmp = p + '.tmp'
                with open(tmp, 'wb') as f:
                    f.write(data)
                os.replace(tmp, p)
        except Exception:
            return None
    return h if os.path.exists(p) else None


def image_url(obj):
    data = ((obj or {}).get('img') or {}).get('data') if 'img' in (obj or {}) else (obj or {}).get('data')
    if not data:
        return None
    a = data.get('attributes') or {}
    if a.get('mime') == 'image/svg+xml':
        return None
    small = ((a.get('formats') or {}).get('small') or {}).get('url')
    u = small or a.get('url')
    if u and u.startswith('https://assets-new.flowzz.com/'):
        return u
    return None


def highlight_icon_url(obj):
    data = ((obj or {}).get('img') or {}).get('data')
    if not data:
        return None
    u = (data.get('attributes') or {}).get('url')
    if u and u.startswith('https://assets-new.flowzz.com/') and u.endswith('.svg'):
        return u
    return None


def parse_meta(attrs):
    imgs = []
    main = image_url(attrs.get('image'))
    if main:
        imgs.append(main)
    for g in attrs.get('gallery') or []:
        u = image_url(g)
        if u and u not in imgs:
            imgs.append(u)
    imgs = imgs[:5]
    hl = []
    for x in attrs.get('highlights') or []:
        content = (x.get('content') or '').strip()
        if not content:
            continue
        icon = fetch_icon(highlight_icon_url(x))
        hl.append([content, icon])
    strain = (((attrs.get('strain') or {}).get('data') or {}).get('attributes') or {})
    med, side = [], []
    raw = ((strain.get('strain_attributes') or {}).get('data')) or []
    for a in raw:
        info = a.get('attributes') or {}
        label = (info.get('labelDE') or '').strip()
        if not label:
            continue
        if info.get('type') == 'medicalUsage':
            med.append(label)
        elif info.get('type') == 'sideEffects':
            side.append(label)
    desc = (attrs.get('description') or '').strip()
    if len(desc) > 12000:
        desc = desc[:11990] + ' …'
    return {
        'i': imgs,
        'h': hl,
        'd': desc,
        's': strain.get('url') or '',
        'sn': strain.get('name') or '',
        'sd': (strain.get('description') or '').strip()[:12000],
        'm': sorted(set(med)),
        'n': sorted(set(side)),
        'rc': attrs.get('ratings_count') or 0,
        'rt': attrs.get('ratings_score') or 0,
        'oc': attrs.get('offer_count') or 0,
        'p': attrs.get('min_price'),
        'l': bool(attrs.get('labCertified')),
    }


def crawl_one(job):
    st, body = get_json(f'/api/v1/views/{job["cat"]}/{job["slug"]}')
    if st != 200 or not body or not body.get('data'):
        with lock:
            stats['fail'] += 1
        return job['id'], None, f'HTTP {st}'
    try:
        meta = parse_meta(body['data'].get('attributes') or {})
    except Exception as e:
        with lock:
            stats['fail'] += 1
        return job['id'], None, repr(e)
    with lock:
        stats['ok'] += 1
    return job['id'], meta, None


def load_catalog():
    d = json.load(gzip.open(os.path.join(DATA, 'attrs.json.gz')))
    out = []
    for pid, e in d.get('catalog', {}).items():
        if e.get('slug') and e.get('cat'):
            out.append({'id': pid, 'slug': e['slug'], 'cat': e['cat']})
    return out


def load_progress():
    if os.path.exists(PROGRESS):
        try:
            d = json.load(gzip.open(PROGRESS))
            if d.get('products'):
                return d.get('products') or {}
        except Exception:
            pass
    # In CI liegt kein lokaler Progress-Cache: den letzten veröffentlichten Stand
    # als Delta-Basis verwenden, damit nur neue Produkte abgefragt werden.
    if os.path.exists(OUT):
        try:
            d = json.load(gzip.open(OUT))
            return d.get('products') or {}
        except Exception:
            pass
    return {}


def save_progress(products, strains, icons):
    tmp = PROGRESS + '.tmp'
    with gzip.open(tmp, 'wt', encoding='utf-8', compresslevel=6) as f:
        json.dump({'version': time.strftime('%Y-%m-%d'), 'products': products,
                   'strains': strains, 'icons': icons}, f, ensure_ascii=False, separators=(',', ':'))
    os.replace(tmp, PROGRESS)


def main():
    global RPS
    ap = argparse.ArgumentParser()
    ap.add_argument('--workers', type=int, default=4)
    ap.add_argument('--rps', type=float, default=1.0)
    ap.add_argument('--limit', type=int)
    ap.add_argument('--refresh', action='store_true')
    ap.add_argument('--output-only', action='store_true')
    args = ap.parse_args()
    RPS = max(0.2, args.rps)
    os.makedirs(DATA, exist_ok=True)
    catalog = load_catalog()
    progress = load_progress()
    if args.refresh:
        progress = {}
    jobs = [j for j in catalog if j['id'] not in progress]
    if args.output_only:
        jobs = []
    log(f'{len(catalog)} Produkte im Katalog, {len(progress)} Metadaten vorhanden, {len(jobs)} offen')
    if args.limit:
        jobs = jobs[:args.limit]
    t0 = time.time()
    done = 0
    if jobs:
        eta = len(jobs) / max(0.2, RPS) / 60
        log(f'Crawle {len(jobs)} Produkte, {args.workers} Worker, {RPS} req/s, ~{eta:.0f} min')
        with ThreadPoolExecutor(max_workers=args.workers) as ex:
            for pid, meta, err in ex.map(crawl_one, jobs):
                done += 1
                if meta is not None:
                    progress[pid] = meta
                if done % 25 == 0 or done == len(jobs):
                    save_progress(progress, {}, {})
                    el = time.time() - t0
                    log(f'  {done}/{len(jobs)}  {el:.0f}s  ok={stats["ok"]} fail={stats["fail"]} 429={stats["http_429"]}')
    else:
        log('Nichts zu tun – Metadaten sind aktuell.')

    # Icon-SVGs in PNG (base64) umwandeln, sofern der Rasterizer verfügbar ist.
    icon_map = {}
    try:
        import glob
        import subprocess
        png_dir = os.path.join(DATA, 'icon-png-cache')
        raster = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'tools', 'rasterize-icons.py')
        if os.path.exists(raster):
            subprocess.run([sys.executable, raster], check=True)
        for svg in glob.glob(os.path.join(ICON_DIR, '*.svg')):
            h = os.path.basename(svg)[:-4]
            png = os.path.join(png_dir, h + '.png')
            if os.path.exists(png):
                import base64
                icon_map[h] = 'data:image/png;base64,' + base64.b64encode(open(png, 'rb').read()).decode()
    except Exception as e:
        log('Icon-Rasterisierung übersprungen:', e)
    # nur benötigte Icons behalten; bestehende Icons aus dem letzten Index erhalten
    old_icons = {}
    if os.path.exists(OUT):
        try:
            old_icons = json.load(gzip.open(OUT)).get('icons') or {}
        except Exception:
            pass
    icon_map = {**old_icons, **icon_map}
    used = set()
    strains = {}
    for m in progress.values():
        for h in m.get('h') or []:
            if h[1]:
                used.add(h[1])
        if m.get('s'):
            strains[m['s']] = {'name': m.get('sn') or '', 'desc': m.get('sd') or ''}
    icons = {h: icon_map[h] for h in used if h in icon_map}
    out = {'version': time.strftime('%Y-%m-%d'), 'generated': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
           'count': len(progress), 'strains': strains, 'icons': icons, 'products': progress}
    raw = json.dumps(out, ensure_ascii=False, separators=(',', ':')).encode()
    with gzip.open(OUT, 'wb', compresslevel=9) as f:
        f.write(raw)
    meta = {'version': out['version'], 'generated': out['generated'], 'catalog': len(catalog),
            'products': len(progress), 'with_highlights': sum(1 for m in progress.values() if m.get('h')),
            'with_images': sum(1 for m in progress.values() if m.get('i')),
            'icons': len(icons), 'gzip_kb': round(os.path.getsize(OUT) / 1024, 1),
            'raw_kb': round(len(raw) / 1024, 1)}
    with open(META, 'w') as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)
    log(json.dumps(meta, ensure_ascii=False, indent=2))
    # Zwischenstand für Resume behalten
    save_progress(progress, {}, {})


if __name__ == '__main__':
    main()
