"""원고 읽기: 마크다운·텍스트·Word → 노드 → 부·장 구조."""
import html, re, shutil, subprocess, unicodedata
from pathlib import Path

from markdown_it import MarkdownIt

from .config import BookError, inside

IMG_EXT = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".svg", ".heic", ".tif", ".tiff", ".bmp"}
SKIP_DIRS = {"node_modules", "output", "out", "dist", "build", "__pycache__"}
END = re.compile(r"[.?!…:~。]['\"”’)\]*]*$|[”\"’']$")
CONNECT = re.compile(r"(은|는|을|를|에|에서|보다|고|도|며|면|와|과|때|해|아니라|따라|→)$")
NOUN_END = re.compile(r"(집중도|정도|온도|속도|농도|지도|제도|태도|결과|효과|성과|광고|보고|참고|사고|창고|이해|올해|오해)$")
PART = re.compile(r"^(?:part|파트)\s*(\d+)\s*[.:·\-–—|]?\s*(.*)$|^(?:제\s*)?(\d+)\s*부\s*[.:·\-–—|]?\s+?(.*)$", re.I)
CHAP = re.compile(r"^(?:chapter\s*(\d+)\s*[.:·\-–—|]?|제?\s*(\d+)\s*장\s*[.:·\-–—|]?|(\d+)\.)\s*(.+)$", re.I)
SPECIAL = [("PROLOGUE", r"프롤로그|여는\s*글|prologue"), ("PREFACE", r"머리말|서문|들어가며|들어가는\s*말|preface|introduction"),
           ("AUTHOR", r"저자\s*소개|지은이\s*소개|작가\s*소개|about\s+the\s+authors?"),
           ("EPILOGUE", r"에필로그|맺는\s*글|epilogue"), ("AFTERWORD", r"맺음말|나가며|후기|afterword"), ]
TOC = re.compile(r"^(목차|차례|contents|table of contents)$", re.I)
PB = "\ue010"
APPENDIX = re.compile(r"^(부록|appendix|appendices)\b", re.I)
esc = html.escape
nfc = lambda s: unicodedata.normalize("NFC", s)


def natural(p):
    return [int(x) if x.isdigit() else x.lower() for x in re.split(r"(\d+)", nfc(str(p)))]


def walk(root):
    for p in sorted(Path(root).rglob("*"), key=lambda p: [natural(x) for x in p.relative_to(root).parts]):
        rel = p.relative_to(root)
        if any(x.startswith((".", "~$")) or x == "__MACOSX" for x in rel.parts) or SKIP_DIRS & set(rel.parts[:-1]): continue
        if p.is_file() and not p.is_symlink(): yield p


class Source:
    """원고 폴더 하나. 그림 찾기와 경고 모으기를 맡는다."""

    def __init__(self, root, cfg, tmp):
        self.root, self.cfg, self.tmp = Path(root).resolve(), cfg, Path(tmp)
        self.warn, self.images, self.used = [], {}, []
        files = list(walk(self.root))
        self.by_name = {}
        for p in files:
            if p.suffix.lower() in IMG_EXT: self.by_name.setdefault(nfc(p.name).lower(), p)
        if cfg["manuscript"]:
            ms = []
            for g in cfg["manuscript"]:
                p = inside(self.root, g)
                hit = [p] if p.is_file() else sorted((x for x in self.root.glob(g) if x.is_file()), key=natural) if ".." not in g and not g.startswith("/") else []
                if not hit: raise BookError(f"원고 파일이 없습니다: {g}")
                ms += [inside(self.root, x) for x in hit]
        else:
            ms = [p for p in files if p.suffix.lower() in (".md", ".markdown", ".txt", ".docx") and not re.match(r"(?i)(readme|license|changelog|agents|claude)\b", p.stem)]
        if not ms: raise BookError("원고(.md .txt .docx)를 찾지 못했습니다")
        self.texts = [(p, self.read(p)) for p in ms]

    def read(self, p):
        if p.suffix.lower() == ".docx":
            if not shutil.which("pandoc"): raise BookError(f"Word 원고({p.name})를 읽으려면 pandoc이 필요합니다")
            media = self.tmp / f"docx_{len(list(self.tmp.glob('docx_*')))}"; media.mkdir(parents=True)
            r = subprocess.run(["pandoc", "-f", "docx", "-t", "commonmark+pipe_tables+footnotes-raw_html", "--wrap=none", f"--extract-media={media}", str(p)], capture_output=True, text=True, timeout=120)
            if r.returncode: raise BookError(f"{p.name}: Word 원고를 읽지 못했습니다. {r.stderr.strip()[:200]}")
            for x in media.rglob("*"):
                if x.suffix.lower() in IMG_EXT: self.images[str(x)] = x
            s = r.stdout
        else:
            raw = p.read_bytes()
            try: s = raw.decode("utf-8-sig")
            except UnicodeDecodeError:
                try: s = raw.decode("cp949")
                except UnicodeDecodeError: raise BookError(f"{p.name}: UTF-8도 CP949도 아닌 파일입니다")
        s = nfc(s).replace("\r\n", "\n").replace("\f", "")
        s = re.sub(r"\A---\n.*?\n---\n", "", s, flags=re.S)                      # YAML 머리말
        s = re.sub(r"(?mi)^[ \t]*(?:\\(?:newpage|pagebreak|clearpage)|<!--\s*pagebreak\s*-->)[ \t]*$", f"\n{PB}\n", s)     # 손으로 넣은 쪽 나눔
        s = re.sub(r"<!--.*?-->", "", s, flags=re.S)
        s = re.sub(r"(!\[[^\]\n]*\]\([^)\n]*\))\{[^}\n]*\}", r"\1", s)                          # pandoc 속성
        s = re.sub(r"(?m)^(#+ .*?)\s*\{[#.][^}\n]*\}[ \t]*$", r"\1", s)
        s = re.sub(r"!\[\[([^\]|]+)(?:\|[^\]]*)?\]\]", lambda m: f"![](<{m[1]}>)", s)  # Obsidian 그림
        s = re.sub(r"\[\[(?:[^\]|]+\|)?([^\]]+)\]\]", r"\1", s)
        s = re.sub(r"<img\b[^>]*?\bsrc=[\"']([^\"']+)[\"'][^>]*>", lambda m: f"![](<{m[1]}>)", s, flags=re.I)
        return re.sub(r"<br\s*/?>", "  \n", s, flags=re.I) if "|" not in s else s

    def image(self, src, base):
        """그림 경로 → 등록 키. 못 찾으면 이름으로 한 번 더 찾고, 그래도 없으면 None."""
        from urllib.parse import unquote
        src = nfc(unquote(src))
        if src in self.images: p = self.images[src]
        elif re.match(r"[a-z]+://", src, re.I): p = None
        else:
            p = None
            for b in (base, self.root):
                c = (b / src).resolve()
                if self.root in c.parents and c.is_file(): p = c; break
            p = p or self.by_name.get(Path(src).name.lower())
        if p is None:
            self.warn.append(f"그림을 찾지 못해 뺐습니다: {src}"); return None
        return p

    def named(self, given, pattern):
        if given:
            p = inside(self.root, given)
            if not p.is_file(): raise BookError(f"표지 그림이 없습니다: {given}")
            return p
        return next((p for n, p in sorted(self.by_name.items(), key=lambda x: Path(x[0]).suffix not in (".jpg", ".jpeg")) if re.fullmatch(pattern, Path(n).stem)), None)


# ── 마크다운 → 노드 ──
MD = MarkdownIt("commonmark", {"html": False}).enable(["table", "strikethrough"])


def _link(self, tokens, i, options, env):
    h = tokens[i].attrGet("href") or ""
    if not re.match(r"(https?|mailto):", h, re.I):                                 # 책 안에서 열 수 없는 링크는 글자만
        tokens[i].attrs = {}; return "<a>"
    tokens[i].attrSet("class", "ext"); return self.renderToken(tokens, i, options, env)


def _image(self, tokens, i, options, env):
    p = env["src"].image(tokens[i].attrGet("src") or "", env["base"])
    if not p: return ""
    env["src"].used.append(p); return f'<img class="inline" src="{env["key"](p)}" alt="{esc(tokens[i].content)}">'


MD.add_render_rule("link_open", _link)
MD.add_render_rule("image", _image)


def tidy(h):
    """한글 조사 앞에서 CommonMark가 놓치는 **굵게**를 살리고, 마침표 앞 군더더기 칸을 지운다."""
    out = []
    for i, seg in enumerate(re.split(r"(<code.*?</code>)", h, flags=re.S)):
        if i % 2 == 0:
            seg = re.sub(r"\*\*(?=\S)([^*\n]+?)(?<=\S)\*\*", r"<strong>\1</strong>", seg)
            seg = re.sub(r"(?<=[가-힣]) +(?=[.,](?:\s|<|$))", "", seg)
        out.append(seg)
    return "".join(out)


def nodes_of(src, base, text, cfg, key):
    env = {"src": src, "base": base, "key": key}
    inline = lambda t: tidy(MD.renderInline(t, env))
    keys = "|".join(map(re.escape, cfg["info_keys"]))
    info = re.compile(rf"^(?:\*\*)?({keys}):(?:\*\*)?\s*(.*)$", re.S) if keys else re.compile(r"(?!)")
    # 1) 문단 단위로 다듬기(버리기·쪼개기)
    toks, B, i = MD.parse(text, env), [], 0
    while i < len(toks):
        t, j = toks[i], i
        if t.nesting == 1:
            d = 0
            while True:
                d += toks[j].nesting
                if d == 0: break
                j += 1
        grp = toks[i:j + 1]; i = j + 1
        if t.type == "paragraph_open":
            parts = [re.sub(r"[ \t]*\\?\n[ \t]*", "\n", re.sub(r" {2,}\n", "\n\u2028", grp[1].content)).strip()]
            if parts[0] in cfg["drop"]: continue
            if parts[0] == PB: B.append(("X", "pb", [])); continue
            for x in cfg["drop_tail"]:
                if parts[0].endswith(x): parts[0] = parts[0][:-len(x)].rstrip()
            for x in cfg["split_before"]:
                parts = [q for p in parts for q in ([p[:p.index(x)].rstrip(), p[p.index(x):]] if x in p and p.index(x) else [p])]
            for x in cfg["split_after"]:
                parts = [q for p in parts for q in ([x, p[len(x):].lstrip()] if p.startswith(x) and p != x else [p])]
            B += [("P", p) for p in parts if p]
        elif t.type == "heading_open" and grp[1].content.strip() in cfg["drop"]: continue
        elif t.type == "heading_open": B.append(("H", int(t.tag[1]), grp[1].content.strip().strip("#").strip()))
        else: B.append(("X", t.type, grp))

    def lines(p):
        if cfg["soft_breaks"] == "break": return [x.strip("\u2028 ") for x in p.split("\n")]
        return [x.strip() for x in p.replace("\n\u2028", "\u2028").replace("\n", " ").split("\u2028")]
    img = re.compile(r"!\[([^\]]*)\]\(\s*(?:<([^>]+)>|([^)\s]+))(?:\s+[\"'](.*?)[\"'])?\s*\)$")
    plain = lambda b: b[0] == "P" and not img.match(b[1]) and not info.match(b[1]) and b[1] not in cfg["info_titles"]
    N, i, log = [], 0, []
    while i < len(B):
        b = B[i]; i += 1
        if b[0] == "H": N.append(("h", b[1], re.sub(r"[*`]", "", b[2]), inline(b[2]))); continue
        if b[0] == "X":
            typ, grp = b[1], b[2]
            if typ == "pb": N.append(("html", '<div class="pb"></div>', "pb")); continue
            if typ == "hr": N.append(("html", '<hr class="scene">', "hr")); continue
            h = tidy(MD.renderer.render(grp, MD.options, env))
            if typ in ("fence", "code_block"):
                h = f'<pre class="{"keep" if grp[0].content.count(chr(10)) <= 16 else ""}">{esc(grp[0].content.rstrip(), quote=False)}</pre>'
            N.append(("html", h, typ)); continue
        p = b[1]; m = img.match(p)
        if m:
            f = src.image(m[2] or m[3], base); cap = m[4] or m[1] or ""
            if i < len(B) and B[i][0] == "P" and "\n" not in B[i][1]:
                n = B[i][1]
                if re.fullmatch(r"\*[^*]+\*|_[^_]+_", n): cap = n[1:-1]; i += 1
                elif plain(B[i]) and len(n) < cfg["caption_max"] and not re.search(r"[.?!,:…。][\"”’')]*$", n): cap = n; i += 1
            if f: N.append(("fig", f, inline(cap)))
            continue
        if p in cfg["info_titles"] or info.match(p):
            title, rows = "", []
            if p in cfg["info_titles"]: title = p.strip("[]")
            else: i -= 1
            while i < len(B) and B[i][0] == "P" and info.match(B[i][1]):
                for ln in B[i][1].replace("\u2028", "").split("\n"):
                    k = info.match(ln.strip())
                    if k: rows.append([k[1], [inline(k[2])] if k[2] else []])
                    else: rows[-1][1].append(inline(ln.strip()))
                i += 1
                if not rows[-1][1] and i < len(B) and B[i][0] == "X" and B[i][1] == "bullet_list_open":
                    rows[-1][1] += [inline(t.content) for t in B[i][2] if t.type == "inline"]; i += 1
            N.append(("info", esc(title), rows)); continue
        L = lines(p)
        while cfg["join_broken_lines"] and i < len(B) and plain(B[i]) and not END.search(L[-1]):
            nxt, last = lines(B[i][1]), L[-1]
            whether = last.endswith("인지") and END.search(nxt[0]) and len(L) == 1
            noun = NOUN_END.search(last)
            if last.endswith(",") or whether or (CONNECT.search(last) and not noun):
                log.append(f"{last[-24:]} ⟶ {nxt[0][:24]}"); L[-1] += " " + nxt[0]; L += nxt[1:]
            elif not END.search(nxt[-1]) and not nxt[-1].endswith(",") and (NOUN_END.search(nxt[-1]) or not CONNECT.search(nxt[-1])):
                log.append(f"{last[-24:]} / {nxt[0][:24]}"); L += nxt
            else: break
            i += 1
        N.append(("p", [inline(x) for x in L], L[0]))
    return N, log


FN_DEF = re.compile(r"(?m)^\[\^([^\]\s]+)\]:[ \t]*(.*(?:\n(?:[ \t]+\S.*))*)\n?")


def parse(src, cfg, key):
    """원고 전체 → (노드 목록, 각주, 이은 문장 기록)."""
    N, notes, log = [], {}, []
    for f, (path, text) in enumerate(src.texts):
        def keep(m): notes[f"{f}:{m[1]}"] = re.sub(r"\s+", " ", m[2]).strip(); return ""
        text = FN_DEF.sub(keep, text)
        text = re.sub(r"\[\^([^\]\s]+)\]", lambda m: f"\ue000{f}:{m[1]}\ue001" if f"{f}:{m[1]}" in notes else m[0], text)
        n, l = nodes_of(src, path.parent, text, cfg, key)
        if len(src.texts) > 1 and not any(x[0] == "h" for x in n):
            t = re.sub(r"^[\d\s_.\-]+", "", nfc(path.stem)).replace("_", " ").strip() or path.stem
            n.insert(0, ("h", 1, t, esc(t)))
        N += n; log += l
    return N, {k: tidy(MD.renderInline(v, {"src": src, "base": src.root, "key": key})) for k, v in notes.items()}, log


def special(t):
    for lab, rx in SPECIAL:
        m = re.match(rf"^(?:{rx})\s*(?:[.:·\-–—|]\s*(.*))?$", t, re.I)
        if m: return lab, (m[1] or "").strip()
    return None


def structure(N, cfg, warn):
    """노드 → 부·장 목록. 원고의 글은 하나도 버리지 않는다."""
    j = 0
    while j < len(N):                                                             # 손으로 쓴 차례는 새 차례로 갈음한다
        if N[j][0] == "h" and TOC.match(N[j][2]):
            k = next((x for x in range(j + 1, len(N)) if N[x][0] == "h" and N[x][1] <= N[j][1]), len(N))
            if k > j + 1 and all(n[0] == "h" or (n[0] == "html" and n[2] in ("bullet_list_open", "ordered_list_open", "pb", "table_open", "hr")) for n in N[j + 1:k]): del N[j:k]; continue
        j += 1
    H = [n for n in N if n[0] == "h"]; h1 = [n for n in H if n[1] == 1]; lv = cfg["chapter_level"]
    if lv == "auto":
        if any(PART.match(n[2]) for n in h1): lv = 2
        elif len(h1) == 1 and sum(n[1] == 2 for n in H) >= 2 and not special(h1[0][2]): lv = 2
        else: lv = min([n[1] for n in H], default=1)
    S, part, cur, front, absorb, merge = [], None, None, [], False, None
    if lv == 2 and len(h1) == 1 and not PART.match(h1[0][2]) and not special(h1[0][2]):
        cfg["title"] = cfg["title"] or h1[0][2]; N = [n for n in N if n is not h1[0]]

    def chap(**k):
        S.append({"t": "chapter", "no": "", "label": "", "part": None, "nodes": [], **k}); return S[-1]
    for a, n in enumerate(N):
        if n[0] == "h" and n[1] <= lv:
            t = n[2]; sp = special(t); m = PART.match(t)
            if n[1] < lv: absorb = False
            elif absorb: cur["nodes"].append(("h", 1, n[2], n[3])); continue
            if merge:                                                              # "# 프롤로그" 바로 아래 하나뿐인 장
                m = CHAP.match(t); cur = chap(label=merge, title=m[4] if m else t); merge = None; continue
            sub = []
            for x in N[a + 1:]:
                if x[0] == "h" and x[1] < lv: break
                if x[0] == "h" and x[1] == lv: sub.append(x)
            if sp and n[1] < lv and sub and sp[0] != "AUTHOR":
                nx = next((x for x in N[a + 1:] if not (x[0] == "html" and x[2] == "pb")), None)
                if len(sub) == 1 and nx is sub[0]: merge = sp[0]; part = cur = None
                else: part = {"t": "part", "no": "", "label": sp[0], "title": sp[1] or t}; S.append(part); cur = None
                continue
            kids = lv > 1 and n[1] < lv and next((x[1] == lv for x in N[a + 1:] if x[0] == "h" and x[1] <= lv), False)
            if sp:
                title = sp[1]
                if not title and a + 1 < len(N) and N[a + 1][0] == "p" and len(N[a + 1][1]) == 1 and len(N[a + 1][2]) < 40 and not END.search(N[a + 1][2]):
                    title = N[a + 1][2]; N[a + 1] = ("skip",)
                cur = chap(label=sp[0], title=title or t, name=t if title else ""); absorb = sp[0] == "AUTHOR"; part = None if sp[0] != "PROLOGUE" else part
            elif m and (n[1] < lv or lv == 1):
                part = {"t": "part", "no": m[1] or m[3], "title": (m[2] or m[4] or "").strip() or t}; part["label"] = f"PART {int(part['no']):02d}"; S.append(part); cur = None
            elif n[1] < lv and kids:
                ap = APPENDIX.match(t)
                part = {"t": "part", "no": "", "label": "APPENDIX" if ap else "", "title": re.sub(r"\s*\((?:appendix)\)$", "", t, flags=re.I)}; S.append(part); cur = None
            else:
                m = CHAP.match(t); ap = APPENDIX.match(t) or (part and part["label"] == "APPENDIX")
                cur = chap(no=next((x for x in m.groups()[:3] if x), "").lstrip("0") if m else "", title=m[4] if m else t, part=part, appendix=bool(ap))
        elif n[0] == "skip" or (merge and n[0] == "html" and n[2] == "pb"): continue
        elif cur is None and part is None: front.append(n)
        else:
            if cur is None:
                if n[0] == "html" and n[2] == "pb": continue                      # 부 표지는 어차피 새 쪽이다
                part.setdefault("intro", []).append(n); continue
            cur["nodes"].append(("h", n[1] - lv, n[2], n[3]) if n[0] == "h" else n)
    if not cfg["title"]:
        only = [c["title"] for c in S if c["t"] == "chapter" and c["title"]]
        cfg["title"] = only[0] if len(only) == 1 else "제목 없음"
        if len(only) != 1: warn.append("책 제목을 찾지 못했습니다. book.json이나 config의 title에 넣어 주세요")
    known = {re.sub(r"\s", "", x) for x in (cfg["title"], cfg["subtitle"], cfg["author"]) if x}
    front = [n for n in front if not (n[0] == "html" and n[2] == "pb") and not (n[0] == "p" and re.sub(r"\s", "", "".join(n[1])) in known)]
    if front: S.insert(0, {"t": "chapter", "no": "", "label": "", "part": None, "title": "", "nodes": front})
    for c in S:
        if c["t"] != "chapter": continue
        k, ns = 0, c["nodes"]
        while ns and ns[0][0] == "html" and ns[0][2] == "pb": ns.pop(0)
        while ns and ns[-1][0] == "html" and ns[-1][2] == "pb": ns.pop()
        if not ns: warn.append(f"본문이 없는 장: {c['title']}")
        for j, n in enumerate(ns):
            if n[0] != "h": continue
            nx = ns[j + 1] if j + 1 < len(ns) else None
            if nx is None or (nx[0] == "h" and nx[1] <= n[1]): warn.append(f"본문이 없는 절: {c['title']} › {n[2]}")
            m = cfg["renumber_sections"] and n[1] == 1 and re.match(r"\d+[.)] (.*)", n[2])
            if m: k += 1; ns[j] = ("h", 1, f"{k}) {m[1]}", re.sub(r"^\d+[.)] ", f"{k}) ", n[3]))
    return S
