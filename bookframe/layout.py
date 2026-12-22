"""조판: 구조 → HTML → Chrome 인쇄 → 빈칸·자투리 쪽 줄이기 → 차례 쪽번호·책갈피."""
import html, json, os, re, shutil, subprocess, sys, tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pymupdf
from PIL import Image, ImageOps

from . import config
from .config import BookError
from .manuscript import Source, parse, structure

HERE = Path(__file__).resolve().parent
MM = 72 / 25.4
esc = html.escape
CHROMES = ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/Applications/Chromium.app/Contents/MacOS/Chromium",
           "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge", "google-chrome", "chromium", "chromium-browser", "msedge"]
FONT_DIRS = [Path.home() / "Library/Fonts", Path("/Library/Fonts"), Path.home() / ".local/share/fonts", Path("/usr/share/fonts")]
SERIF = {"400": "KoPubWorld Batang*Medium.*", "700": "KoPubWorld Batang*Bold.*"}


def chrome():
    for c in filter(None, [os.environ.get("BOOKFRAME_CHROME"), *CHROMES]):
        p = c if Path(c).is_file() else shutil.which(c)
        if p: return p
    raise BookError("Chrome을 찾지 못했습니다. BOOKFRAME_CHROME에 실행 파일 경로를 넣어 주세요")


class Book:
    def __init__(self, root, override, build, log):
        self.root, self.dir, self.log = Path(root).resolve(), Path(build), log
        self.cfg = config.load(root, override)
        t = self.cfg["theme"]; self.W, self.H = t["size"]; self.mt, self.mr, self.mb, self.ml = t["margin"]
        self.tw, self.th = self.W - self.ml - self.mr, self.H - self.mt - self.mb
        self.figmax, self.figmin = .53 * self.th, .27 * self.th
        self.src = Source(root, self.cfg, self.dir); self.warn = self.src.warn
        self.files, self.size = {}, {}                                      # 원본 경로 → 키, 키 → 픽셀 크기
        N, self.notes, self.joined = parse(self.src, self.cfg, self.key)
        self.cover = self.src.named(self.cfg["cover"], r"(앞\s*표지|표지|cover|front[-_ ]?cover)")
        self.back = self.src.named(self.cfg["back_cover"], r"(뒤\s*표지|뒷\s*표지|back|back[-_ ]?cover|cover[-_ ]?back)")
        N = [n for n in N if not (n[0] == "fig" and n[1] in (self.cover, self.back))]
        self.S = structure(N, self.cfg, self.warn)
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
        t, self.face = self.cfg["theme"], ""
        for w, pat in SERIF.items():
            if t["serif"].get(w):
                f = config.inside(self.root, t["serif"][w])
                if not f.is_file(): raise BookError(f"글꼴 파일이 없습니다: {t['serif'][w]}")
            else: f = next((x for d in FONT_DIRS if d.is_dir() for x in sorted(d.rglob(pat))), None)
            if f: self.face += f'@font-face{{font-family:"BookSerif";font-weight:{w};src:url("{f.as_uri()}")}}'
            else: self.warn.append(f"본문 글꼴 KoPubWorld 바탕({w})이 없어 시스템 명조로 대신했습니다")

    def images(self):
        for p in (self.cover, self.back):
            if p: self.key(p)
        px = {p: round(self.W * 8.4) if p in (self.cover, self.back) else round(self.tw * 10) for p in self.files}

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
        w, h = self.size[n[1]]
        return min(self.tw * h / w, self.figmax, st["shrink"].get(n[3], 999))

    # ── HTML ──
    def render(self, n, st, c):
        k = n[0]
        if k == "h": lv = min(n[1] + 2, 5); return f'<h{lv}><a href="https://mark.invalid/h">{n[3]}</a></h{lv}>'
        if k == "p": return f'<p{" class=lines" if len(n[1]) > 1 else ""}>{"<br>".join(n[1])}</p>'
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
                f"--pw:{self.W}mm;--ph:{self.H}mm;--th:{self.th}mm;--sans:\"{t['sans']}\",\"Pretendard\",\"Apple SD Gothic Neo\",\"Noto Sans KR\",sans-serif;--serif:\"BookSerif\",\"AppleMyungjo\",\"Noto Serif KR\",serif}}"
                f"@page{{size:{self.W}mm {self.H}mm;margin:{self.mt}mm {self.mr}mm {self.mb}mm {self.ml}mm}}")
        if not ko: css += "body{word-break:normal;hyphens:auto}"
        if t["css"]: css += config.inside(self.root, t["css"]).read_text(encoding="utf-8")
        q = lambda s: '"' + re.sub(r'[\\"\n<]', lambda m: f"\\{ord(m[0]):x} ", s) + '"'
        box = f'font-family:"{t["sans"]}",sans-serif;font-size:6.3pt;color:#999;vertical-align:bottom;padding-bottom:3mm'
        toc, body, quote = [], [], ""
        row = lambda c, cls, a, b: f'<a class="toc-row {cls}" href="#{c["id"]}">{a}<span class="toc-title">{b}</span><span class="toc-pg">{pages.get(c["id"], "00")}</span></a>'
        for x, c in enumerate(self.S):
            i, title = c["id"], esc(c["title"])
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
            css += f"@page {i}:left{{@top-left{{content:{q(cfg['title'])};{box}}}}}@page {i}:right{{@top-right{{content:{q(c['title'] or cfg['title'])};{box}}}}}"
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
        front = full(self.cover, "") + f'<section class="titlepage"><h1>{"<br>".join(map(esc, cfg["title_lines"] or [cfg["title"]]))}</h1>'
        front += (f'<div class="tp-sub">{esc(cfg["subtitle"])}</div>' if cfg["subtitle"] else "") + '<div class="tp-rule"></div>'
        front += (f'<div class="tp-author">{esc(cfg["author"])}{" <span>지음</span>" if ko else ""}</div>' if cfg["author"] else "") + (f'<aside class="tp-quote">{quote}</aside>' if quote else "") + "</section>"
        if toc: front += f'<section class="toc"><header><h2>{"차례" if ko else "Contents"}</h2><span>{"CONTENTS" if ko else ""}</span></header>{"".join(toc)}</section>'
        return (f'<!DOCTYPE html><html lang="{esc(cfg["lang"])}"><head><meta charset="utf-8"><title>{esc(cfg["title"])}</title><style>{self.face}{css}</style></head>'
                f'<body>{front}<main class="body">{"".join(body)}</main>{full(self.back, "last")}</body></html>')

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
        for p in range(1 + bool(self.cover), doc.page_count):
            if len(rows) >= len(ids): break
            ls = [l for l in doc[p].get_links() if l["kind"] in (1, 4) and l.get("page", -1) >= 0]
            if not ls: break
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
        st, pages, tries, tail = {"defer": {}, "shrink": {}, "lh": {}, "split": []}, {}, {}, {}
        undo = {}; base = self.cfg["theme"]["line_height"]; src, work = self.dir / "book.html", self.dir / "work.pdf"
        figs = {n[3]: (n, c) for c in self.S for n in c.get("nodes", []) if n[0] == "fig"}; gap = .125 * self.th; bottom = self.H - self.mb
        for rnd in range(1, 21):
            src.write_text(self.html(pages, st), encoding="utf-8"); self.print(src, work)
            with pymupdf.open(work) as doc: new, M, total = self.locate(doc), self.measure(doc), doc.page_count
            starts = sorted((p, i) for i, p in new.items()); ch = {c["id"]: c for c in self.S}; changed = 0
            stop = total - bool(self.back)
            left = []
            for a, (p, i) in enumerate(starts):
                if ch[i]["t"] != "chapter": continue
                end = starts[a + 1][0] - 1 if a + 1 < len(starts) else stop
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
            self.log(f"{rnd}차 조판: {total}쪽, 조정 {changed}곳")
            if not changed and new == pages: break
            pages = new
        for q, r in left: self.warn.append(f"{q}쪽 아래 {r}mm 빈칸" if r else f"{q}쪽은 몇 줄뿐인 장 끝 쪽")
        return work, pages, st, total

    def finish(self, work, out, pages):
        with pymupdf.open(work) as doc:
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
            Path(out).parent.mkdir(parents=True, exist_ok=True); doc.save(out, garbage=3, deflate=True)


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


def build(root, out, override=None, log=lambda s: print(s, file=sys.stderr, flush=True)):
    """원고 폴더 root를 조판해 out(PDF)을 만들고 결과 보고를 돌려준다."""
    if not Path(root).is_dir(): raise BookError(f"원고 폴더가 없습니다: {root}")
    with tempfile.TemporaryDirectory(prefix="bookframe_") as d:
        b = Book(root, override, d, log)
        log(f"원고 {len(b.src.texts)}개, 장 {sum(c['t'] == 'chapter' for c in b.S)}개, 그림 {len(b.files)}점")
        work, pages, st, total = b.fit(); b.finish(work, out, pages)
    return {"title": b.cfg["title"], "pages": total, "bytes": Path(out).stat().st_size, "chapters": sum(c["t"] == "chapter" for c in b.S),
            "images": len(b.files), "moved_figures": len([v for v in st["defer"].values() if v]), "shrunk_figures": len(st["shrink"]),
            "joined_lines": b.joined, "warnings": list(dict.fromkeys(b.warn))}
