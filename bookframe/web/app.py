"""웹앱 백엔드. 계정, 책(원고 묶음과 설정), 조판 작업, 쪽 미리보기."""
import contextlib, io, json, re, tempfile, threading, time
from pathlib import Path
from urllib.parse import quote, urlsplit

import pymupdf
from fastapi import Depends, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageOps
from pydantic import BaseModel, Field

from .. import auto, config
from ..config import BookError
from ..layout import MU, fonts_available, outline
from ..manuscript import IMG_EXT, natural
from ..server import HTTPError, put, unzip
from .store import SESSION, Store

HERE = Path(__file__).resolve().parent
TEXT, FONT = {".md", ".markdown", ".txt"}, {".ttf", ".otf"}
OK_EXT = TEXT | FONT | {".docx"} | set(IMG_EXT)
MAX_BODY, MAX_BOOK, MAX_FILES, MAX_BOOKS, MAX_JOBS = 500 << 20, 1 << 30, 3000, 200, 2
THEME = set(config.DEFAULT["theme"]) - {"css"}
SETTINGS = set(config.DEFAULT) - {"output"}


class Login(BaseModel): email: str = Field(max_length=200); password: str = Field(min_length=1, max_length=200)
class Signup(Login): name: str = Field(min_length=1, max_length=80); password: str = Field(min_length=8, max_length=200)
class NewBook(BaseModel): name: str = Field(min_length=1, max_length=200)
class Patch(BaseModel): name: str | None = Field(None, min_length=1, max_length=200); settings: dict | None = None
class Text(BaseModel): text: str = Field(max_length=5_000_000)
class Kind(BaseModel): kind: str = Field(pattern="^(sample|web|print)$")


def fail(code, msg): raise HTTPException(code, msg)


def walk(root):
    """올린 파일 전부. 조판기가 건너뛰는 output 같은 폴더의 그림도 보여 준다."""
    return sorted((p for p in root.rglob("*") if p.is_file() and not any(x.startswith((".", "~$")) or x in ("__MACOSX", "node_modules") for x in p.relative_to(root).parts)), key=lambda p: [natural(x) for x in p.relative_to(root).parts])


def clean(s):
    """웹에서 받을 수 있는 설정만 남긴다. 임의 CSS는 받지 않는다."""
    if bad := set(s) - SETTINGS: raise BookError(f"모르는 항목입니다: {', '.join(sorted(map(str, bad)))}")
    t = s.get("theme") or {}
    if not isinstance(t, dict) or set(t) - THEME: raise BookError("theme에 쓸 수 없는 항목이 있습니다")
    return s


def create(data, signup=True, workers=None):
    st = Store(data, workers)

    @contextlib.asynccontextmanager
    async def life(_): yield; await run_in_threadpool(st.close)
    app = FastAPI(title="bookframe", lifespan=life, docs_url=None, redoc_url=None, openapi_url=None); app.state.store = st; fails, flock = {}, threading.Lock()

    @app.middleware("http")
    async def guard(req: Request, nxt):
        if req.method not in ("GET", "HEAD"):
            o = req.headers.get("origin")                       # 다른 사이트가 로그인된 브라우저로 보내는 요청을 막는다
            if req.headers.get("x-bookframe") != "1" or (o and urlsplit(o).netloc != req.headers.get("host")): return JSONResponse({"error": "허용되지 않은 요청입니다"}, 403)
            n = req.headers.get("content-length")
            if n is None and req.headers.get("transfer-encoding"): return JSONResponse({"error": "Content-Length가 필요합니다"}, 411)
            if n and (not n.isdigit() or int(n) > MAX_BODY): return JSONResponse({"error": f"한 번에 {MAX_BODY >> 20}MB까지 올릴 수 있습니다"}, 413)
        r = await nxt(req)
        r.headers["X-Content-Type-Options"] = "nosniff"; r.headers["Referrer-Policy"] = "same-origin"; r.headers["X-Frame-Options"] = "DENY"
        r.headers["Content-Security-Policy"] = "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'none'; form-action 'self'"
        if req.url.path.startswith("/api/"): r.headers.setdefault("Cache-Control", "no-store")
        return r

    @app.exception_handler(HTTPException)
    async def _(req, e): return JSONResponse({"error": e.detail}, e.status_code)
    @app.exception_handler(BookError)
    async def _(req, e): return JSONResponse({"error": str(e)}, 422)
    @app.exception_handler(HTTPError)
    async def _(req, e): return JSONResponse({"error": str(e)}, e.code)

    def me(req: Request): return st.user(req.cookies.get("bookframe")) or fail(401, "로그인이 필요합니다")
    def mine(book: str, u=Depends(me)): return st.book(u["id"], book) or fail(404, "없는 책입니다")
    def job(render: str, u=Depends(me)): return st.render(u["id"], render) or fail(404, "없는 조판본입니다")

    def enter(req, uid):
        r = JSONResponse({"ok": True}); https = req.url.scheme == "https" or req.headers.get("x-forwarded-proto") == "https"
        r.set_cookie("bookframe", st.session(uid), max_age=SESSION, httponly=True, samesite="lax", secure=https); return r

    # ── 계정 ──
    @app.get("/api/me")
    def _me(req: Request):
        return {"user": st.user(req.cookies.get("bookframe")), "signup": signup, "templates": [{"id": k, **{x: v[x] for x in ("name", "desc", "theme")}} for k, v in config.TEMPLATES.items()],
                "fonts": fonts_available(), "pages": config.PAGES, "defaults": config.DEFAULT["theme"]}

    @app.post("/api/signup")
    def _signup(d: Signup, req: Request):
        if not signup: fail(403, "새 가입을 받지 않습니다")
        e = d.email.strip().lower()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", e): fail(422, "이메일 주소를 확인해 주세요")
        return enter(req, st.signup(e, d.name.strip() or e, d.password) or fail(409, "이미 가입한 이메일입니다"))

    @app.post("/api/login")
    def _login(d: Login, req: Request):
        e, now = d.email.strip().lower(), time.time(); key = (e, req.client.host if req.client else "")
        with flock:
            for k in [k for k, v in fails.items() if v[-1] < now - 900]: del fails[k]
            if len([t for t in fails.get(key, []) if t > now - 900]) >= 8: fail(429, "로그인 시도가 너무 많습니다. 15분 뒤에 다시 해 주세요")
        u = st.login(e, d.password)
        if not u:
            with flock: fails.setdefault(key, []).append(now)
            fail(401, "이메일이나 비밀번호가 맞지 않습니다")
        with flock: fails.pop(key, None)
        return enter(req, u)

    @app.post("/api/logout")
    def _logout(req: Request):
        from .store import digest
        st.run("delete from sessions where token=?", digest(req.cookies.get("bookframe", ""))); r = JSONResponse({"ok": True}); r.delete_cookie("bookframe"); return r

    # ── 책 ──
    def files(b):
        root = st.src(b["id"]); return [{"path": str(p.relative_to(root)), "bytes": p.stat().st_size, "kind": "text" if (x := p.suffix.lower()) in TEXT else "docx" if x == ".docx" else "font" if x in FONT else "image"} for p in walk(root)]

    def view(b):
        r = {"id": b["id"], "name": b["name"], "settings": b["settings"], "files": files(b), "renders": [{k: v for k, v in x.items() if k not in ("settings", "book_id")} | {"stale": x["created"] < b["updated"]} for x in st.renders(b["id"])]}
        try: c = config.load(st.src(b["id"]), b["settings"]); c.pop("output"); r["effective"] = c
        except BookError as e: r["effective"], r["problem"] = None, str(e)
        return r

    @app.get("/api/books")
    def _books(u=Depends(me)):
        L = st.all("select id, name, updated from books where user_id=? order by updated desc", u["id"])
        for b in L: b["render"] = next((x["id"] for x in st.renders(b["id"]) if x["status"] == "done" and x["kind"] == "web"), None) or next((x["id"] for x in st.renders(b["id"]) if x["status"] == "done"), None)
        return L

    @app.post("/api/books", status_code=201)
    def _new(d: NewBook, u=Depends(me)):
        if st.one("select count(*) n from books where user_id=?", u["id"])["n"] >= MAX_BOOKS: fail(409, f"책은 {MAX_BOOKS}권까지 만들 수 있습니다")
        return {"id": st.create_book(u["id"], d.name.strip())}

    @app.get("/api/books/{book}")
    def _book(b=Depends(mine)): return view(b)

    @app.patch("/api/books/{book}")
    def _patch(d: Patch, b=Depends(mine)):
        if d.settings is not None: config.load(st.src(b["id"]), clean(d.settings))
        st.save(b["id"], d.settings, d.name.strip() if d.name else None); return view(st.book(b["user_id"], b["id"]))

    @app.delete("/api/books/{book}")
    def _del(b=Depends(mine)): st.delete_book(b["id"]); return {"ok": True}

    def take(b, ups):
        root = st.src(b["id"]); skipped, n = [], 0; names = [(f.filename or "").replace("\\", "/").lstrip("/") for f in ups]
        tops = {x.split("/")[0] for x in names}; strip = len(tops) == 1 and all("/" in x for x in names)      # 폴더째 올린 것
        have = files(b); total, count = sum(f["bytes"] for f in have), len(have); settings = None
        with tempfile.TemporaryDirectory() as t:
            stage = Path(t) / "s"; stage.mkdir()
            for f, name in zip(ups, names):
                if strip: name = name.split("/", 1)[1]
                if name.lower().endswith(".zip"):
                    z = Path(t) / f"z{n}"; z.mkdir(); top = unzip(f.file, z)
                    for p in walk(top): put(stage, str(p.relative_to(top)), p.read_bytes())
                    if (j := top / "book.json").is_file(): put(stage, "book.json", j.read_bytes())
                else: put(stage, name, f.file.read())
            got = [p for p in stage.rglob("*") if p.is_file()]; total += sum(p.stat().st_size for p in got)
            if total > MAX_BOOK or count + len(got) > MAX_FILES: fail(413, "책 하나에 1GB, 파일 3,000개까지 담을 수 있습니다")
            for p in got:
                rel = str(p.relative_to(stage))
                if rel == "book.json":
                    try: s = json.loads(p.read_text(encoding="utf-8-sig")); s = s if isinstance(s, dict) else {}
                    except ValueError: skipped.append("book.json (형식 오류)"); continue
                    s = {k: v for k, v in s.items() if k in SETTINGS}; s["theme"] = {k: v for k, v in (s.get("theme") or {}).items() if k in THEME}; settings = s
                elif p.suffix.lower() in OK_EXT and not p.name.startswith("."): put(root, rel, p.read_bytes()); n += 1
                else: skipped.append(rel)
        note = ""
        if settings is not None:
            merged = {**b["settings"], **settings}
            try: config.load(root, merged); st.save(b["id"], merged); note = "book.json 설정을 가져왔습니다"
            except BookError as e: note = f"book.json 설정은 가져오지 못했습니다: {e}"
        st.save(b["id"], name=b["name"]); return {"added": n, "skipped": skipped, "note": note}

    @app.post("/api/books/{book}/files")
    async def _upload(files: list[UploadFile] = File(...), b=Depends(mine)): return await run_in_threadpool(take, b, files)

    def at(b, path):
        p = config.inside(st.src(b["id"]), path)
        return p if p.is_file() else fail(404, "없는 파일입니다")

    @app.delete("/api/books/{book}/files/{path:path}")
    def _rm(path: str, b=Depends(mine)): at(b, path).unlink(); return {"ok": True}

    @app.get("/api/books/{book}/text/{path:path}")
    def _text(path: str, b=Depends(mine)):
        p = at(b, path)
        if p.suffix.lower() not in TEXT: fail(422, "글 원고만 여기서 고칠 수 있습니다")
        raw = p.read_bytes()
        for enc in ("utf-8-sig", "cp949"):
            try: return {"text": raw.decode(enc)}
            except UnicodeDecodeError: pass
        fail(422, "글자 인코딩을 알 수 없습니다")

    @app.put("/api/books/{book}/text/{path:path}")
    def _save(path: str, d: Text, b=Depends(mine)):
        if at(b, path).suffix.lower() not in TEXT: fail(422, "글 원고만 여기서 고칠 수 있습니다")
        put(st.src(b["id"]), path, d.text.encode("utf-8")); st.save(b["id"], name=b["name"]); return {"ok": True}

    @app.get("/api/books/{book}/thumb/{path:path}")
    def _thumb(path: str, b=Depends(mine)):
        p = at(b, path)
        if p.suffix.lower() == ".svg": return Response(p.read_bytes(), media_type="image/svg+xml", headers={"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox"})
        try: im = ImageOps.exif_transpose(Image.open(p)).convert("RGB"); im.thumbnail((320, 320))
        except (OSError, ValueError, Image.DecompressionBombError): fail(422, "그림을 읽을 수 없습니다")
        o = io.BytesIO(); im.save(o, "JPEG", quality=80); return Response(o.getvalue(), media_type="image/jpeg")

    @app.get("/api/books/{book}/outline")
    def _outline(b=Depends(mine)):
        o = outline(st.src(b["id"]), b["settings"]); o["palette"] = None
        if o["cover"]:
            with contextlib.suppress(OSError, ValueError, Image.DecompressionBombError): o["palette"] = auto.palette(st.src(b["id"]) / o["cover"])
        return o

    @app.post("/api/books/{book}/auto")
    def _auto(b=Depends(mine)):
        """원고와 표지에 맞춰 디자인을 한 번에 정한다."""
        o = outline(st.src(b["id"]), b["settings"]); rec = auto.recommend(o); theme = {"template": rec["template"], "page": rec["page"]}; why = [rec["why"]]
        if o["cover"]:
            try: theme |= auto.palette(st.src(b["id"]) / o["cover"]); why.append("색은 표지 그림에서 골랐어요")
            except (OSError, ValueError, Image.DecompressionBombError): pass
        old = b["settings"].get("theme") or {}; s = {**b["settings"], "theme": theme | {k: old[k] for k in ("serif",) if k in old}}
        if not s.get("title") and o["title"] == "제목 없음": s["title"] = b["name"]
        config.load(st.src(b["id"]), s); st.save(b["id"], s); return {"why": why, "book": view(st.book(b["user_id"], b["id"]))}

    # ── 조판 ──
    @app.post("/api/books/{book}/renders", status_code=202)
    def _render(d: Kind, b=Depends(mine)):
        config.load(st.src(b["id"]), b["settings"])
        n = st.one("select count(*) n from renders r join books b on b.id=r.book_id where b.user_id=? and r.kind!='sample' and r.status in ('queued','running')", b["user_id"])["n"]
        if d.kind != "sample" and n >= MAX_JOBS: fail(429, "이미 조판 중인 책이 있습니다. 끝난 뒤에 다시 눌러 주세요")
        return {"id": st.start(b["id"], d.kind, b["settings"])}

    @app.get("/api/renders/{render}")
    def _state(r=Depends(job)): return {k: v for k, v in r.items() if k != "settings"}

    @app.delete("/api/renders/{render}")
    def _cancel(r=Depends(job)): st.cancel(r["id"]); return {"ok": True}

    def pdf(r, which):
        p = st.out(r) / f"{which}.pdf"
        return p if r["status"] == "done" and p.is_file() else fail(404, "PDF가 없습니다")

    @app.get("/api/renders/{render}/{which}.pdf")
    def _pdf(which: str, r=Depends(job)):
        if which not in ("book", "cover"): fail(404, "PDF가 없습니다")
        tail = "표지" if which == "cover" else {"print": "인쇄용", "sample": "견본"}.get(r["kind"], ""); name = " ".join(filter(None, [r["report"]["title"], tail])).replace("/", "_") + ".pdf"
        return FileResponse(pdf(r, which), media_type="application/pdf", headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name, safe='')}"})

    @app.get("/api/renders/{render}/{which}/{n}.png")
    def _page(which: str, n: int, w: int = 900, r=Depends(job)):
        if which not in ("book", "cover"): fail(404, "PDF가 없습니다")
        p = pdf(r, which); w = max(80, min(w, 1800))
        with MU, pymupdf.open(p) as doc:
            if not 1 <= n <= doc.page_count: fail(404, "없는 쪽입니다")
            pg = doc[n - 1]; z = w / pg.rect.width; data = pg.get_pixmap(matrix=pymupdf.Matrix(z, z)).tobytes("jpeg", jpg_quality=88)
        return Response(data, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400, immutable"})

    app.mount("/", StaticFiles(directory=HERE / "static", html=True)); return app
