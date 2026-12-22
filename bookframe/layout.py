"""조판: 구조 → HTML → Chrome 인쇄 → 빈칸·자투리 쪽 줄이기 → 차례 쪽번호·책갈피."""
import html, os, re, shutil, subprocess, sys, tempfile, threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pymupdf
from PIL import Image, ImageOps

from . import config
from .config import BookError
from .manuscript import Source, parse, structure

HERE = Path(__file__).resolve().parent
MM = 72 / 25.4
MU = threading.Lock()          # pymupdf는 여러 스레드에서 함께 쓸 수 없다
esc = html.escape
CHROMES = ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/Applications/Chromium.app/Contents/MacOS/Chromium",
           "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge", "google-chrome", "chromium", "chromium-browser", "msedge"]
FONT_DIRS = [Path.home() / ".bookframe/fonts", Path.home() / "Library/Fonts", Path("/Library/Fonts"), Path.home() / ".local/share/fonts", Path("/usr/share/fonts")]
FONT_DIRS[:0] = [Path(p) for p in os.environ.get("BOOKFRAME_FONTS", "").split(os.pathsep) if p]
FIG = {"small": (.3, .55), "medium": (.53, 1), "large": (.78, 1), "page": (.92, 1)}      # 그림 크기: 본문 높이·너비에 대한 최대 비율
COVER, BACK = r"(앞\s*표지|표지|cover|front[-_ ]?cover)", r"(뒤\s*표지|뒷\s*표지|back|back[-_ ]?cover|cover[-_ ]?back)"
SLUG = 8                                                                                  # 재단선이 놓일 도련 밖 여백(mm)


def font_file(pat):
    """글꼴 찾기. OTF는 Chrome이 Type3 도형으로 넣어 인쇄·검색에 불리하니 TTF를 먼저 고른다."""
    L = [x for d in FONT_DIRS if d.is_dir() for x in sorted(d.rglob(pat)) if x.suffix.lower() in (".ttf", ".otf")]
    return next((x for x in L if x.suffix.lower() == ".ttf"), L[0] if L else None)


def truetype(f):
    """변형을 허락하는 OFL 글꼴의 OTF만 TTF로 바꿔 보관한다. 못 바꾸면 그대로 쓴다."""
    if not f or f.suffix.lower() != ".otf" or not re.match(r"Pretendard|NotoSerif", f.name): return f
    out = Path(os.environ.get("BOOKFRAME_CACHE", Path.home() / ".cache/bookframe")) / f"{f.stem}-{f.stat().st_size}.ttf"
    if out.is_file(): return out
    try:
        from fontTools.pens.cu2quPen import Cu2QuPen
        from fontTools.pens.ttGlyphPen import TTGlyphPen
        from fontTools.ttLib import TTFont, newTable
    except ImportError: return f
    t = TTFont(f); order, gs, G = t.getGlyphOrder(), t.getGlyphSet(), {}
    for g in order: pen = TTGlyphPen(gs); gs[g].draw(Cu2QuPen(pen, t["head"].unitsPerEm / 1000, reverse_direction=True)); G[g] = pen.glyph()
    t["loca"], glyf = newTable("loca"), newTable("glyf"); t["glyf"] = glyf; glyf.glyphOrder, glyf.glyphs = order, G
    for g in order: G[g].recalcBounds(glyf); t["hmtx"][g] = (t["hmtx"][g][0], getattr(G[g], "xMin", 0) or 0)
    m = t["maxp"]; m.tableVersion = 0x00010000
    for k in ("maxZones", "maxTwilightPoints", "maxStorage", "maxFunctionDefs", "maxInstructionDefs", "maxStackElements", "maxSizeOfInstructions", "maxComponentElements"): setattr(m, k, 1 if k == "maxZones" else 0)
    m.compile(t); t["post"].formatType, t["post"].extraNames, t["post"].mapping, t["post"].glyphOrder = 2.0, [], {}, order
    for k in ("CFF ", "VORG"):
        if k in t: del t[k]
    t.sfntVersion = "\0\1\0\0"; out.parent.mkdir(parents=True, exist_ok=True); tmp = out.with_suffix(f".{os.getpid()}.part"); t.save(tmp); tmp.replace(out); return out


def fonts_available(): return {k: name for k, (name, files) in config.FONTS.items() if font_file(files["400"])}


def chrome():
    for c in filter(None, [os.environ.get("BOOKFRAME_CHROME"), *CHROMES]):
        p = c if Path(c).is_file() else shutil.which(c)
        if p: return p
    raise BookError("Chrome을 찾지 못했습니다. BOOKFRAME_CHROME에 실행 파일 경로를 넣어 주세요")


class Book:
    def __init__(self, root, override, build, log, sample=False):
        self.root, self.dir, self.log = Path(root).resolve(), Path(build), log
        self.cfg = config.load(root, override)
        t = self.cfg["theme"]; self.W, self.H = t["size"]; self.mt, self.mr, self.mb, self.ml = t["margin"]
        self.tw, self.th = self.W - self.ml - self.mr, self.H - self.mt - self.mb
        if self.tw < 50 or self.th < 60: raise BookError("여백이 너무 커서 본문이 들어갈 자리가 없습니다")
        self.final = self.cfg["output"] == "print"; self.trim = (self.W, self.H); self.bl = b = self.cfg["print"]["bleed"] if self.final else 0
        self.shift = t["gutter"] / 2 if self.final else 0                   # 안쪽 여백은 늘리고 바깥은 줄여, 본문 너비와 쪽 나눔은 그대로 둔다
        if self.shift > min(self.ml, self.mr) - 6: raise BookError("theme.gutter가 좌우 여백에 비해 너무 큽니다")
        self.W += 2 * b; self.H += 2 * b; self.mt += b; self.mr += b; self.mb += b; self.ml += b
        self.figmax, self.figmin = .53 * self.th, .27 * self.th
        self.src = Source(root, self.cfg, self.dir); self.warn = self.src.warn
        self.files, self.size = {}, {}                                      # 원본 경로 → 키, 키 → 픽셀 크기
        N, self.notes, self.joined = parse(self.src, self.cfg, self.key)
        self.cover = self.src.named(self.cfg["cover"], COVER)
        self.back = self.src.named(self.cfg["back_cover"], BACK)
        N = [n for n in N if not (n[0] == "fig" and n[1] in (self.cover, self.back))]
        self.front, self.last = (None, None) if self.final else (self.cover, self.back)     # 인쇄용 본문에는 표지를 넣지 않는다
        self.right = self.final and self.cfg["print"]["chapter_start"] == "right"
        self.S = structure(N, self.cfg, self.warn)
        if not self.S: raise BookError("원고에서 읽어낸 글이 없습니다")
        self.sample = sample
        if sample:                                                              # 디자인 견본: 첫 부와 첫 두 장의 앞머리만
            part = next((c for c in self.S if c["t"] == "part"), None); ch = [c for c in self.S if c["t"] == "chapter" and c["label"] != "AUTHOR" and (not part or c["part"])][:2]
            self.S = [c for c in [part, *ch] if c] or self.S[:2]
            for c in ch: c["nodes"] = c["nodes"][:60] if any(n[0] == "fig" for n in c["nodes"][:60]) else c["nodes"][:45] + [n for n in c["nodes"] if n[0] == "fig"][:1]
            use = {n[1] for c in self.S for n in [*c.get("nodes", []), *c.get("intro", [])] if n[0] == "fig"}; self.files = {p: k for p, k in self.files.items() if p in use or p.suffix.lower() == ".svg" or any(k in n[1] for c in self.S for n in c.get("nodes", []) if n[0] == "html")}
        self.fonts()
        k = 0; self.nodekind = {}
        for x, c in enumerate(self.S):
            c["id"] = f"s{x:03d}"
            for part in ("nodes", "intro"):
                for j, n in enumerate(c.get(part, [])):
                    if n[0] == "fig": c[part][j] = ("fig", self.key(n[1]), n[2], f"f{k:04d}"); self.key(n[1]); k += 1
                    if n[0] == "info": c[part][j] = (*n, f"i{k:04d}"); k += 1
        self.images()

    def key(self, p):
        if p not in self.files: self.files[p] = f"img{len(self.files):04d}" + (".svg" if p.suffix.lower() == ".svg" else ".jpg")
        return self.files[p]

    def fonts(self):
        t, self.face = self.cfg["theme"], ""; name, files = config.FONTS[t["body_font"]]
        for w, pat in files.items():
            if t["serif"].get(w):
                f = config.inside(self.root, t["serif"][w])
                if not f.is_file(): raise BookError(f"글꼴 파일이 없습니다: {t['serif'][w]}")
            else: f = truetype(font_file(pat))
            if f and f.suffix.lower() == ".otf" and self.final: self.warn.append(f"{f.name}은 OTF라서 인쇄용 PDF에 글꼴 대신 윤곽선으로 들어갑니다. 같은 글꼴의 TTF를 쓰면 글꼴로 들어갑니다")
            if f: self.face += f'@font-face{{font-family:"BookSerif";font-weight:{w};src:url("{f.as_uri()}")}}'
            else: self.warn.append(f"본문 글꼴 {name}({w})이 없어 시스템 글꼴로 대신했습니다")

        if t["sans"] == "Pretendard":                                           # 제목용 고딕. 설치된 OTF 대신 TTF로 넣는다
            for w, n in ((400, "Regular"), (600, "SemiBold"), (700, "Bold"), (800, "ExtraBold")):
                f = truetype(font_file(f"Pretendard-{n}.*"))
                if f: self.face += f'@font-face{{font-family:"BookSans";font-weight:{w};src:url("{f.as_uri()}")}}'
        self.sans = '"BookSans",' if "BookSans" in self.face else ""

    def images(self):
        for p in (self.cover, self.back):
            if p: self.key(p)
        d = 12 if self.final else 0                                          # 인쇄용은 약 300dpi
        px = {p: round(self.W * (d or 8.4)) if p in (self.cover, self.back) else round(self.tw * (d or 10)) for p in self.files}
        want = self.cfg["figures"]; self.figsize = {k: want.get(p.name) or want.get(str(p.relative_to(self.root)) if self.root in p.parents else "", "medium") for p, k in self.files.items()}
        for f in want:
            if not any(f in (p.name, str(p.relative_to(self.root)) if self.root in p.parents else "") for p in self.files): self.warn.append(f"크기를 정한 그림 '{f}'가 원고에 없습니다")

        def one(p):
            k = self.files[p]; out = self.dir / k
            try:
                if k.endswith(".svg"):
                    s = p.read_text(encoding="utf-8", errors="replace"); out.write_text(s, encoding="utf-8")
                    m = re.search(r'viewBox=["\'][\d.\-]+[ ,]+[\d.\-]+[ ,]+([\d.]+)[ ,]+([\d.]+)', s)
                    self.size[k] = (float(m[1]), float(m[2])) if m else (4, 3); return
                if p.suffix.lower() == ".heic":
                    q = self.dir / (k + ".src.png"); subprocess.run(["sips", "-s", "format", "png", str(p), "--out", str(q)], check=True, capture_output=True); f = q
                else: f = p
                im = ImageOps.exif_transpose(Image.open(f))
                if im.mode != "RGB":
                    im = im.convert("RGBA"); bg = Image.new("RGBA", im.size, "white"); bg.alpha_composite(im); im = bg.convert("RGB")
                if im.width > px[p]: im = im.resize((px[p], max(1, round(im.height * px[p] / im.width))), Image.LANCZOS)
                im.save(out, quality=84, optimize=True, subsampling=2 if p.suffix.lower() in (".jpg", ".jpeg") else 0); self.size[k] = im.size
            except (OSError, ValueError, subprocess.SubprocessError, Image.DecompressionBombError) as e:
                raise BookError(f"그림을 읽을 수 없습니다: {p.name} ({type(e).__name__})")
        with ThreadPoolExecutor(min(6, os.cpu_count() or 2)) as ex: list(ex.map(one, list(self.files)))
        for p, n in ((self.cover, "앞표지"), (self.back, "뒤표지")):
            if p:
                w, h = self.size[self.files[p]]; r = (w / h) / (self.W / self.H); cut = 1 - min(r, 1 / r)
                if cut > .08: self.warn.append(f"{n} 그림 비율이 판형과 달라 {cut:.0%}가 잘립니다")

    def fh(self, n, st):
        w, h = self.size[n[1]]; a, b = FIG[self.figsize.get(n[1], "medium")]
        return min(self.tw * b * h / w, a * self.th, st["shrink"].get(n[3], 999))

    # ── HTML ──
    def render(self, n, st, c):
        k = n[0]
        if k == "h": lv = min(n[1] + 2, 5); return f'<h{lv}><a href="https://mark.invalid/h">{n[3]}</a></h{lv}>'
        if k == "p": return f'<p{" class=lines" if len(n[1]) > 1 or re.search(r"[a-z0-9-]+[.][a-z]{2,}(/|</a>)", n[1][0]) else ""}>{"<br>".join(n[1])}</p>'
        if k == "html": return n[1]
        if k == "fig":
            cap = f"<figcaption>{n[2]}</figcaption>" if n[2] else ""
            return f'<figure><a href="https://mark.invalid/{n[3]}"><img src="{n[1]}" alt="" style="height:{self.fh(n, st):.1f}mm"></a>{cap}</figure>'
        mk = lambda s: f'<a class="mk" href="https://mark.invalid/{n[3]}">{s}</a>'
        t = f'<div class="info-t">{mk(n[1])}</div>' if n[1] else ""
        rows = "".join(f'<div class="r"><b>{mk(esc(a)) if not j and not t else esc(a)}</b><span>{"<br>".join(v)}</span></div>' for j, (a, v) in enumerate(n[2]))
        return f'<aside class="info{"" if n[3] in st["split"] else " whole"}">{t}{rows}</aside>'

    def footnotes(self, h):
        seen = []
        def ref(m):
            if m[1] not in seen: seen.append(m[1])
            return f'<sup class="fn">{seen.index(m[1]) + 1}</sup>'
        h = re.sub("\ue000(.*?)\ue001", ref, h)
        if seen: h += '<div class="notes">' + "".join(f"<p><b>{i + 1}</b>{self.notes[k]}</p>" for i, k in enumerate(seen)) + "</div>"
        return h

    def html(self, pages, st):
        cfg, t = self.cfg, self.cfg["theme"]
        ko = cfg["lang"].startswith("ko")
        css = (HERE / "book.css").read_text(encoding="utf-8")
        css += (f":root{{--navy:{t['navy']};--accent:{t['accent']};--paper:{t['paper']};--line:{t['line']};--comic:{t['comic_bg']};--fs:{t['font_size']}pt;--lh:{t['line_height']};"
                f"--pw:{self.W}mm;--ph:{self.H}mm;--th:{self.th}mm;--sans:{self.sans}\"{t['sans']}\",\"Pretendard\",\"Apple SD Gothic Neo\",\"Noto Sans KR\",sans-serif;--serif:\"BookSerif\",\"AppleMyungjo\",\"Noto Serif KR\",serif}}"
                f"@page{{size:{self.W}mm {self.H}mm;margin:{self.mt}mm {self.mr}mm {self.mb}mm {self.ml}mm;@bottom-center{{padding-bottom:{self.bl}mm;font-family:{self.sans}Pretendard,sans-serif}}}}:root{{--bl:{self.bl}mm}}")
        if self.shift:
            a, b, s = self.ml, self.mr, self.shift
            css += f"@page:right{{margin-left:{a + s}mm;margin-right:{b - s}mm}}@page:left{{margin-left:{b - s}mm;margin-right:{a + s}mm}}"
        if not ko: css += "body{word-break:normal;hyphens:auto}"
        elif t["line_break"] == "char": css += ".body p:not(.lines),.body li{word-break:normal}"
        if t["css"]: css += config.inside(self.root, t["css"]).read_text(encoding="utf-8")
        q = lambda s: '"' + re.sub(r'[\\"\n<]', lambda m: f"\\{ord(m[0]):x} ", s) + '"'
        box = f'font-family:{self.sans}"{t["sans"]}",sans-serif;font-size:6.3pt;color:#999;vertical-align:bottom;padding-bottom:3mm'
        toc, body, quote = [], [], ""
        row = lambda c, cls, a, b: f'<a class="toc-row {cls}" href="#{c["id"]}">{a}<span class="toc-title">{b}</span><span class="toc-pg">{pages.get(c["id"], "00")}</span></a>'
        for x, c in enumerate(self.S):
            i, title = c["id"], esc(c["title"])
            if i in st["blank"]: body.append('<section class="blank"></section>')
            if c["t"] == "part":
                kids = []
                for d in self.S[x + 1:]:
                    if d["t"] == "part" or d["part"] is not c: break
                    kids.append(d)
                toc.append(row(c, "toc-part", f'<span class="toc-label">{c["label"]}</span>' if c["label"] else "", title))
                lst = '<div class="part-list"><ol>' + "".join("<li>" + (f"<span>{d['no']}</span>" if d["no"] else "") + f"{esc(d['title'])}</li>" for d in kids) + "</ol></div>" if 0 < len(kids) <= 14 else ""
                big = f'<div class="part-big">{int(c["no"]):02d}</div>' if c["no"] else ""
                intro = "".join(self.render(n, st, c) for n in c.get("intro", []))
                body.append(f'<section class="part" id="{i}">{big}<div class="part-kicker">{c["label"]}</div><h2>{title}</h2>{lst}</section>')
                if intro: body.append(f'<section class="chapter">{self.footnotes(intro)}</section>')
                continue
            nodes, opener = c["nodes"], False
            if cfg["opening_images_full_page"] and c["label"] in ("PROLOGUE", "PREFACE") and nodes and nodes[0][0] == "fig":
                opener = True
                body.append(f'<section class="part" id="{i}"><div class="part-kicker">{c["label"]}</div><h2>{title}</h2></section>')
                while nodes and nodes[0][0] == "fig":
                    body.append(f'<section class="full comic"><img src="{nodes[0][1]}" alt=""></section>'); nodes = nodes[1:]
            if c["label"]: toc.append(row(c, "toc-part", f'<span class="toc-label">{c["label"]}</span>', title))
            elif c["title"]: toc.append(row(c, "" if c["part"] else "toc-solo", f'<span class="toc-num">{c["no"]}</span>' if c["no"] or c["part"] else "", title))
            if t["header"]: css += f"@page {i}:left{{@top-left{{content:{q(cfg['title'])};{box}}}}}@page {i}:right{{@top-right{{content:{q(c['title'] or cfg['title'])};{box}}}}}"
            p = c["part"]
            if opener or not c["title"]: h = ""
            elif c["label"]: h = f'<div class="sp-label">{c["label"]}</div><h2>{title}</h2>'
            else:
                bd = f"CHAPTER {c['no']}" if c["no"] else "APPENDIX" if c.get("appendix") else ""
                pt = " · ".join(filter(None, [p["label"], esc(p["title"])])) if p else ""
                kick = (f'<span class="ch-badge">{bd}</span>' if bd else "") + (f'<span class="ch-part">{pt}</span>' if pt else "")
                h = (f'<div class="ch-kicker">{kick}</div>' if kick else "") + f"<h2>{title}</h2>"
            lh = st["lh"].get(i); own = "" if opener else f' id="{i}"'
            inner = self.footnotes("\n".join(self.render(n, st, c) for n in move(nodes, st["defer"])))
            body.append(f'<section class="chapter"{own} style="page:{i};{f"line-height:{lh}" if lh else ""}">' + (f'<header class="ch-head">{h}</header>' if h else "") + inner + "</section>")
        if cfg["title_quote_from"]:
            quote = next(("<br>".join(n[1]) for c in self.S for n in c.get("nodes", []) if n[0] == "p" and n[2] == cfg["title_quote_from"]), "")
            quote = re.sub("\ue000.*?\ue001", "", quote)
        full = lambda p, k: f'<section class="full {k}"><img src="{self.files[p]}" alt=""></section>' if p else ""
        front = full(self.front, "") + f'<section class="titlepage"><h1>{"<br>".join(map(esc, cfg["title_lines"] or [cfg["title"]]))}</h1>'
        front += (f'<div class="tp-sub">{esc(cfg["subtitle"])}</div>' if cfg["subtitle"] else "") + '<div class="tp-rule"></div>'
        front += (f'<div class="tp-author">{esc(cfg["author"])}{" <span>지음</span>" if ko else ""}</div>' if cfg["author"] else "") + (f'<div class="tp-ed">{esc(cfg["edition"])}</div>' if cfg["edition"] else "") + (f'<aside class="tp-quote">{quote}</aside>' if quote else "") + "</section>"
        if self.final: front += '<section class="blank"></section>'
        if toc: front += f'<section class="toc tight{st["toc"]}"><header><h2>{"차례" if ko else "Contents"}</h2><span>{"CONTENTS" if ko else ""}</span></header>{"".join(toc)}</section>'
        return (f'<!DOCTYPE html><html lang="{esc(cfg["lang"])}"><head><meta charset="utf-8"><title>{esc(cfg["title"])}</title><style>{self.face}{css}</style></head>'
                f'<body class="t-{t["template"]}">{front}<main class="body">{"".join(body)}</main>{self.colophon()}{full(self.last, "last")}</body></html>')

    def colophon(self):
        cfg = self.cfg
        if not (cfg["colophon"] or cfg["copyright"]): return ""
        rows = "".join(f"<tr><th>{esc(a)}</th><td>{esc(b)}</td></tr>" for a, b in cfg["colophon"])
        return (f'<section class="colophon"><div><h2>{esc(cfg["title"])}</h2>' + (f'<p class="co-sub">{esc(cfg["subtitle"])}</p>' if cfg["subtitle"] else "")
                + (f"<table>{rows}</table>" if rows else "") + "".join(f'<p class="co-c">{esc(l)}</p>' for l in cfg["copyright"].splitlines() if l.strip()) + "</div></section>")

    def wrap(self, out, back_text=""):
        """표지 펼침면: 뒤표지 + 책등 + 앞표지. 책등 두께는 쪽수와 종이 두께로 정한다."""
        cfg, t, b = self.cfg, self.cfg["theme"], self.bl; (w, h), sp = self.trim, round(self.pages / 2 * cfg["print"]["sheet_mm"], 1)
        side = lambda p, x: (f'<img src="{self.files[p]}" style="left:{x}mm">' if p else f'<div class="plain" style="left:{x}mm"><h1>{"<br>".join(map(esc, cfg["title_lines"] or [cfg["title"]])) if x else ""}</h1><p>{esc(cfg["subtitle"] if x else "")}</p><p>{esc(cfg["author"] if x else "")}</p></div>')
        TW = 2 * w + sp + 2 * b
        page = (f'<!DOCTYPE html><meta charset="utf-8"><title>cover</title><style>{self.face}@page{{size:{TW}mm {h + 2 * b}mm;margin:0}}*{{box-sizing:border-box}}html{{-webkit-print-color-adjust:exact}}body{{margin:0;font-family:{self.sans}"{t["sans"]}",sans-serif}}'
                f'main{{position:relative;width:{TW}mm;height:{h + 2 * b - .1}mm;overflow:hidden;background:{t["navy"]}}}img,.plain{{position:absolute;top:0;width:{w + b}mm;height:{h + 2 * b}mm;object-fit:cover}}'
                f'.plain{{background:{t["navy"]};color:#fff;padding:45mm 16mm}}.plain h1{{font-size:26pt;line-height:1.35;margin:0 0 6mm}}'
                f'.spine{{position:absolute;left:{b + w}mm;top:0;width:{sp}mm;height:100%;background:{t["navy"]};color:#fff;display:flex;align-items:center;justify-content:space-between;writing-mode:vertical-rl;padding:{b + 14}mm 0;font-size:{min(11, max(5, sp * 1.5)):.1f}pt;font-weight:700;white-space:nowrap}}.spine span{{font-weight:400;font-size:.8em}}</style>'
                f'<main>{side(self.back, 0)}{side(self.cover, b + w + sp)}<div class="spine">' + (f'{esc(cfg["title"])}<span>{esc(cfg["author"])}</span>' if sp >= 4 else "") + "</div></main>")
        src = self.dir / "cover.html"; src.write_text(page, encoding="utf-8"); raw = self.dir / "cover.pdf"; self.print(src, raw)
        with MU, pymupdf.open(raw) as doc:
            while doc.page_count > 1: doc.delete_page(-1)
            boxes(doc[0], (2 * w + sp, h), cfg["print"]["marks"], (w, w + sp)); doc.set_metadata({"title": cfg["title"] + " 표지", "creator": "bookframe"}); doc.save(out, garbage=3, deflate=True)
        return sp

    def print(self, src, out):
        with tempfile.TemporaryDirectory() as prof:
            cmd = [chrome(), "--headless=new", "--disable-gpu", "--no-pdf-header-footer", f"--user-data-dir={prof}", "--no-first-run", "--disable-extensions",
                   "--host-resolver-rules=MAP * ~NOTFOUND", "--virtual-time-budget=15000", f"--print-to-pdf={out}", src.as_uri()]
            out.unlink(missing_ok=True)
            try: r = subprocess.run(cmd, capture_output=True, timeout=300)
            except subprocess.TimeoutExpired: raise RuntimeError("Chrome 인쇄가 5분 안에 끝나지 않았습니다")
            if not out.exists(): raise RuntimeError(f"Chrome 인쇄 실패: {r.stderr.decode(errors='replace')[-400:]}")

    # ── 쪽 분석 ──
    def locate(self, doc):
        ids = [c["id"] for c in self.S if c["t"] == "part" or c["title"]]; rows = []
        for p in range(1 + bool(self.front), doc.page_count):
            if len(rows) >= len(ids): break
            ls = [l for l in doc[p].get_links() if l["kind"] in (1, 4) and l.get("page", -1) >= 0]
            if not ls:
                if rows: break
                continue
            rows += [l["page"] + 1 for l in sorted(ls, key=lambda l: l["from"].y0)]
        if len(rows) != len(ids): raise RuntimeError(f"차례 링크 수가 맞지 않습니다({len(rows)}/{len(ids)})")
        return dict(zip(ids, rows))

    def measure(self, doc):
        """쪽마다 (본문이 끝나는 높이 mm, 맨 위로 밀려온 그림·상자 키, 그 위 제목 높이 mm, 그 쪽의 그림 키들)."""
        out, lo, hi = [], (self.mt - 2) * MM, (self.H - self.mb + 1) * MM
        for pg in doc:
            bl = [b for b in pg.get_text("blocks") if lo < b[1] and b[3] < hi and b[4].strip()]
            mk = [(l["from"].y0, l["from"].y1, l["uri"].rsplit("/", 1)[1]) for l in pg.get_links() if "mark.invalid" in (l.get("uri") or "")]
            figs = sorted(m for m in mk if m[2][0] == "f"); box = sorted(m for m in mk if m[2][0] == "i"); hs = [m for m in mk if m[2] == "h"]
            end = max([b[3] for b in bl] + [f[1] for f in figs] + [i["bbox"][3] for i in pg.get_image_info() if i["bbox"][3] < hi], default=0) / MM
            key = None; top = 0
            if figs or box:
                f = min(figs + box); above = [b for b in bl if b[3] <= f[0] + 1]
                if all(any(h[0] - 3 <= (b[1] + b[3]) / 2 <= h[1] + 3 for h in hs) for b in above): key, top = f[2], f[0] / MM - self.mt
            out.append((end, key, top, [f[2] for f in figs]))
        return out

    def plates(self, p, c):
        """여는 글의 표제지·전면 그림 쪽(0부터 센 번호)."""
        if not (self.cfg["opening_images_full_page"] and c["label"] in ("PROLOGUE", "PREFACE")): return ()
        k = next((j for j, n in enumerate(c["nodes"]) if n[0] != "fig"), len(c["nodes"]))
        return range(p - 1, p + k) if k else ()

    def fit(self):
        """그림이 밀려 생긴 빈칸과 몇 줄짜리 마지막 쪽을 줄인다. 장끼리는 독립이라 한 번에 장마다 하나씩."""
        st, pages, tries, tail = {"defer": {}, "shrink": {}, "lh": {}, "split": [], "blank": set(), "toc": 0}, {}, {}, {}
        undo = {}; base = self.cfg["theme"]["line_height"]; src, work = self.dir / "book.html", self.dir / "work.pdf"
        figs = {n[3]: (n, c) for c in self.S for n in c.get("nodes", []) if n[0] == "fig"}; gap = .125 * self.th; bottom = self.H - self.mb
        for rnd in range(1, 3 if self.sample else 25):
            src.write_text(self.html(pages, st), encoding="utf-8"); self.print(src, work)
            with MU, pymupdf.open(work) as doc: new, M, total = self.locate(doc), self.measure(doc), doc.page_count
            starts = sorted((p, i) for i, p in new.items()); ch = {c["id"]: c for c in self.S}; changed = 0
            if starts and st["toc"] in (0, 1, 2):                                # 차례가 몇 줄 때문에 한 쪽 더 넘어가면 줄 간격을 좁힌다
                a, z = 2 + bool(self.front) + self.final, starts[0][0] - 1 - (starts[0][1] in st["blank"])
                if z > a and M[z - 1][0] - self.mt < .4 * self.th: st["toc"] = st["toc"] + 1 if st["toc"] < 2 else 9; changed += 1
            stop = total - bool(self.last) - bool(self.colophon())
            left = []
            for a, (p, i) in enumerate(starts):
                if ch[i]["t"] != "chapter": continue
                end = starts[a + 1][0] - 1 - (starts[a + 1][1] in st["blank"]) if a + 1 < len(starts) else stop
                hit = False
                for q in range(p, end):
                    room = bottom - M[q - 1][0]; _, key, top, _ = M[q]
                    if room < gap or q - 1 in self.plates(p, ch[i]): continue
                    if key in figs and rnd < 20 and tries.get(key, 0) < 6:
                        tries[key] = tries.get(key, 0) + 1; n, c = figs[key]; full = self.fh(n, {"shrink": {}}); space = room - top - (14 if n[2] else 9) - (6 if top > 2 else 0)
                        if key in st["shrink"]: space = min(space, st["shrink"][key]) - 4   # 줄였는데도 밀렸다
                        before = move(c["nodes"], st["defer"])
                        if space >= max(self.figmin, .68 * full): st["shrink"][key] = min(self.fh(n, st), space)
                        else:
                            st["defer"][key] = st["defer"].get(key, 0) + 1
                            if move(c["nodes"], st["defer"]) == before:
                                st["defer"][key] -= 1
                                if space >= .8 * self.figmin: st["shrink"][key] = space
                                else: tries[key] = 9; continue
                        hit = True; changed += 1; break
                    if key and key[0] == "i" and key not in st["split"] and rnd < 20:   # 상자가 통째로 밀렸다: 앞 그림을 줄이고, 안 되면 나눈다
                        f = M[q - 1][3][-1] if M[q - 1][3] else None; k = tries.get(key, 0); tries[key] = k + 1
                        if f and k < 4 and self.fh(figs[f][0], st) - 7 >= max(self.figmin, .6 * self.fh(figs[f][0], {"shrink": {}})):
                            if k == 0: undo[key] = (f, st["shrink"].get(f))
                            st["shrink"][f] = self.fh(figs[f][0], st) - 7
                        else:
                            st["split"].append(key)
                            if key in undo:
                                f, v = undo[key]; st["shrink"].pop(f, None)
                                if v is not None: st["shrink"][f] = v
                        hit = True; changed += 1; break
                    left.append((q, round(room)))
                used = M[end - 1][0] - self.mt
                if not hit and end > p and 0 < used < .14 * self.th:
                    k = tail.get(i, 0); steps = [-.03, -.06, -.09, .05, .09]
                    if k < len(steps) and rnd < 20: st["lh"][i] = round(base + steps[k], 2); tail[i] = k + 1; changed += 1
                    elif k == len(steps): st["lh"].pop(i, None); tail[i] = k + 1; changed += 1
                    else: left.append((end, None))
            if self.right and starts:                                           # 장과 부는 오른쪽(홀수) 쪽에서. 짝수면 앞에 빈 쪽을 둔다
                want, at = set(), starts[0][0] - (starts[0][1] in st["blank"])
                for a, (p, i) in enumerate(starts):
                    if at % 2 == 0: want.add(i); at += 1
                    if a + 1 < len(starts): at += starts[a + 1][0] - p - (starts[a + 1][1] in st["blank"])
                if want != st["blank"]: st["blank"] = want; changed += 1
            self.log(f"{rnd}차 조판: {total}쪽, 조정 {changed}곳")
            if not changed and new == pages: break
            pages = new
        for q, r in left: self.warn.append(f"{q}쪽 아래 {r}mm 빈칸" if r else f"{q}쪽은 몇 줄뿐인 장 끝 쪽")
        self.pages = total; return work, pages, st, total

    def finish(self, work, out, pages):
        with MU, pymupdf.open(work) as doc:
            for pg in doc:
                for l in pg.get_links():
                    if "mark.invalid" in (l.get("uri") or ""): pg.delete_link(l)
            marks = []
            for c in self.S:
                if c["id"] not in pages: continue
                lab = c.get("label") or (c["no"] and c["no"] + ".")
                marks.append([1 if c["t"] == "part" or not c["part"] else 2, " ".join(filter(None, [lab, "·" if c.get("label") else "", c["title"]])), pages[c["id"]]])
            if marks: marks[0][0] = 1; doc.set_toc(marks)
            m = self.cfg; doc.set_metadata({"title": m["title"], "author": m["author"], "subject": m["subtitle"], "creator": "bookframe"})
            if self.final:
                n = self.cfg["print"]["pad"]
                while doc.page_count % n: doc.new_page(-1, doc[0].rect.width, doc[0].rect.height)     # 접지 단위 맞추기
                self.pages = doc.page_count
                for pg in doc: boxes(pg, self.trim, self.cfg["print"]["marks"])
            Path(out).parent.mkdir(parents=True, exist_ok=True); doc.save(out, garbage=3, deflate=True)


def boxes(pg, trim, marks, folds=()):
    """재단·도련 상자를 적고 재단선(접는 선)을 도련 바깥에 긋는다. 단위 mm."""
    W, H = pg.rect.width, pg.rect.height; s = SLUG * MM if marks else 0; bx, by = (W - trim[0] * MM) / 2, (H - trim[1] * MM) / 2     # Chrome은 쪽 크기를 픽셀에 맞춰 조금 키운다
    if marks:
        pg.set_mediabox(pymupdf.Rect(-s, -s, W + s, H + s)); sh = pg.new_shape()
        for x in (s + bx, s + W - bx, *(s + bx + f * MM for f in folds)):
            sh.draw_line((x, 0), (x, s - 1 * MM)); sh.draw_line((x, H + s + 1 * MM), (x, H + 2 * s))
        for y in (s + by, s + H - by):
            sh.draw_line((0, y), (s - 1 * MM, y)); sh.draw_line((W + s + 1 * MM, y), (W + 2 * s, y))
        sh.finish(width=.25, color=(0, 0, 0)); sh.commit()
    d = pg.parent; box = lambda k, r: d.xref_set_key(pg.xref, k, "[" + " ".join(f"{v:.3f}" for v in r) + "]")
    box("BleedBox", (0, 0, W, H)); box("TrimBox", (bx, by, W - bx, H - by))


def move(nodes, defer):
    """밀린 그림을 뒤 문단 n개 뒤로 보낸다. 장을 넘거나 다른 그림을 앞지르지 않고, 제목 바로 뒤에 끼지도 않는다."""
    nodes = list(nodes)
    for key in sorted(defer, reverse=True):
        i = next((a for a, x in enumerate(nodes) if x[0] == "fig" and x[3] == key), None)
        if i is None or not defer[key]: continue
        f = nodes.pop(i); j, left = i, defer[key]
        while left and j < len(nodes) and nodes[j][0] != "fig": left -= nodes[j][0] != "h"; j += 1
        while j > i and nodes[j - 1][0] == "h": j -= 1
        nodes.insert(j, f)
    return nodes


def outline(root, override=None):
    """조판하지 않고 원고 구조만 빠르게 읽는다."""
    with tempfile.TemporaryDirectory(prefix="bookframe_") as d:
        cfg = config.load(root, override); src = Source(root, cfg, d); figs = []
        N, notes, _ = parse(src, cfg, lambda p: p.name); S = structure(N, cfg, src.warn); kinds = {}
        for c in S:
            for n in c.get("nodes", []):
                k = n[2] if n[0] == "html" and len(n) > 2 else n[0]; kinds[k] = kinds.get(k, 0) + 1
                if n[0] == "fig" and n[1] not in figs: figs.append(n[1])
        if not S: src.warn.insert(0, "원고에서 읽어낸 글이 없습니다")
        chars = lambda c: sum(len(re.sub(r"<[^>]+>|\s", "", "".join(n[1]))) for n in c.get("nodes", []) if n[0] == "p")
        root = Path(root).resolve(); rel = lambda p: str(p.relative_to(root)) if p and root in p.parents else p.name if p else ""
        return {"title": cfg["title"], "manuscript": [rel(p) for p, _ in src.texts], "notes": len(notes), "kinds": kinds, "figures": [rel(p) for p in figs],
                "cover": rel(src.named(cfg["cover"], COVER)), "back_cover": rel(src.named(cfg["back_cover"], BACK)), "warnings": list(dict.fromkeys(src.warn)),
                "sections": [{"kind": c["t"], "label": c.get("label") or c["no"], "title": c["title"] or "(제목 없음)", "chars": chars(c), "figures": sum(n[0] == "fig" for n in c.get("nodes", []))} for c in S]}


def build(root, out, override=None, log=lambda s: print(s, file=sys.stderr, flush=True), cover_out=None, sample=False):
    """원고 폴더 root를 조판해 out(PDF)을 만들고 결과 보고를 돌려준다."""
    if not Path(root).is_dir(): raise BookError(f"원고 폴더가 없습니다: {root}")
    with tempfile.TemporaryDirectory(prefix="bookframe_") as d:
        b = Book(root, override, d, log, sample)
        log(f"원고 {len(b.src.texts)}개, 장 {sum(c['t'] == 'chapter' for c in b.S)}개, 그림 {len(b.files)}점")
        work, pages, st, total = b.fit(); b.finish(work, out, pages)
        spine = b.wrap(cover_out) if b.final and cover_out else None
        if b.final:                                                             # 인쇄용 점검
            low = []
            for c in b.S:
                for n in c.get("nodes", []):
                    if n[0] == "fig" and not n[1].endswith(".svg"):
                        w, h = b.size[n[1]]; dpi = h / b.fh(n, st) * 25.4
                        if dpi < 200: low.append((next(p.name for p, k in b.files.items() if k == n[1]), round(dpi)))
            if low: b.warn.append(f"해상도가 낮은 그림 {len(low)}점(200dpi 미만): " + ", ".join(f"{a} {d}dpi" for a, d in low[:5]) + (" …" if len(low) > 5 else ""))
    starts = [{"title": " ".join(filter(None, [c.get("label") or (c["no"] and f"{c['no']}."), c["title"]])), "part": c["t"] == "part", "page": pages[c["id"]]} for c in b.S if c["id"] in pages]
    return {"title": b.cfg["title"], "output": b.cfg["output"], "pages": b.pages, "size": [b.W + 2 * SLUG * (b.final and b.cfg["print"]["marks"]), b.H + 2 * SLUG * (b.final and b.cfg["print"]["marks"])], "spine_mm": spine, "outline": starts,
            "figures": [{"file": p.name, "size": b.figsize.get(k, "medium")} for p, k in b.files.items() if p not in (b.cover, b.back)], "bytes": Path(out).stat().st_size, "chapters": sum(c["t"] == "chapter" for c in b.S),
            "images": len(b.files), "moved_figures": len([v for v in st["defer"].values() if v]), "shrunk_figures": len(st["shrink"]),
            "joined_lines": b.joined, "warnings": list(dict.fromkeys(b.warn))}
