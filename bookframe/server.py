"""HTTP API. 원고 묶음을 받아 조판하고 PDF를 돌려준다. 표준 라이브러리만 쓴다.

POST   /v1/books            zip 본문, 또는 multipart(files=@…, config=JSON) → 작업 번호. ?wait=1이면 PDF를 바로 돌려준다
GET    /v1/books/{id}       상태와 결과 보고
GET    /v1/books/{id}/pdf   PDF
DELETE /v1/books/{id}       결과 지우기
"""
import hmac, json, os, re, shutil, tempfile, threading, time, traceback, uuid, zipfile
from concurrent.futures import ThreadPoolExecutor
from email.parser import BytesParser
from email.policy import HTTP
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PurePosixPath
from urllib.parse import parse_qs, urlsplit

from .config import BookError
from .layout import build

MAX_BODY, MAX_FILES, MAX_RAW = 300 << 20, 5000, 1 << 30
KEEP = 24 * 3600                      # 끝난 작업을 남겨 두는 시간(초)
LOCAL = {"127.0.0.1", "localhost", "::1"}


class HTTPError(Exception):
    def __init__(self, code, msg): super().__init__(msg); self.code = code


class Jobs:
    def __init__(self):
        self.dir = Path(tempfile.mkdtemp(prefix="bookframe_jobs_")); self.jobs = {}; self.lock = threading.Lock()
        self.pool = ThreadPoolExecutor(int(os.environ.get("BOOKFRAME_WORKERS", "2")))

    def new(self):
        now = time.time()
        with self.lock: old = [k for k, j in self.jobs.items() if j.get("finished", now) < now - KEEP]
        for k in old: self.drop(k)
        k = uuid.uuid4().hex; d = self.dir / k; (d / "src").mkdir(parents=True); return k, d

    def start(self, k, config):
        j = {"id": k, "status": "queued", "log": [], "done": threading.Event()}
        with self.lock: self.jobs[k] = j

        def run():
            j["status"] = "running"
            try: j["report"] = build(self.dir / k / "src", self.dir / k / "book.pdf", config, j["log"].append); j["status"] = "done"
            except BookError as e: j.update(status="failed", error=str(e), user_error=True)
            except Exception as e: traceback.print_exc(); j.update(status="failed", error=f"조판 중 오류: {type(e).__name__}: {e}")
            finally: shutil.rmtree(self.dir / k / "src", ignore_errors=True); j["finished"] = time.time(); j["done"].set()
        self.pool.submit(run); return j

    def drop(self, k):
        with self.lock: self.jobs.pop(k, None)
        shutil.rmtree(self.dir / k, ignore_errors=True)


def put(root, name, data):
    name = name.replace("\\", "/"); parts = PurePosixPath(name).parts
    if not parts or name.startswith("/") or ".." in parts or ":" in parts[0] or "\0" in name: raise HTTPError(400, f"쓸 수 없는 파일 이름입니다: {name[:80]}")
    p = root.joinpath(*parts); p.parent.mkdir(parents=True, exist_ok=True)
    t = p.with_name(f".{uuid.uuid4().hex}.part"); t.write_bytes(data); t.replace(p)      # 조판 중인 사본(하드링크)을 건드리지 않게 갈아 끼운다


def unzip(f, root):
    try: z = zipfile.ZipFile(f)
    except zipfile.BadZipFile: raise HTTPError(400, "zip 파일이 아닙니다")
    with z:
        infos = [i for i in z.infolist() if not i.is_dir()]
        if len(infos) > MAX_FILES or sum(i.file_size for i in infos) > MAX_RAW: raise HTTPError(413, "묶음이 너무 큽니다")
        for i in infos:
            name = i.filename
            if not i.flag_bits & 0x800:                    # UTF-8 표시가 없는 한글 이름
                raw = name.encode("cp437", "replace")
                for enc in ("utf-8", "cp949"):
                    try: name = raw.decode(enc); break
                    except UnicodeDecodeError: pass
            try: put(root, name, z.read(i))
            except (RuntimeError, zipfile.BadZipFile, NotImplementedError): raise HTTPError(400, f"zip 안의 파일을 읽을 수 없습니다: {name[:80]}")
    top = [p for p in root.iterdir() if p.name not in ("__MACOSX", ".DS_Store")]
    return top[0] if len(top) == 1 and top[0].is_dir() else root      # 폴더째 묶은 zip


def multipart(ctype, body, root):
    m = BytesParser(policy=HTTP).parsebytes(b"Content-Type: " + ctype.encode("latin-1") + b"\r\n\r\n" + body); config, n = None, 0
    if not m.is_multipart(): raise HTTPError(400, "multipart 본문을 읽을 수 없습니다")
    for part in m.iter_parts():
        field = part.get_param("name", header="content-disposition"); fn = part.get_filename(); data = part.get_payload(decode=True) or b""
        if field == "config" : config = data
        elif fn:
            try: fn = fn.encode("latin-1").decode("utf-8")
            except UnicodeError: fn = fn.encode("utf-8", "surrogateescape").decode("utf-8", "replace")
            n += 1
            if fn.lower().endswith(".zip"):
                z = root.parent / f"up{n}.zip"; z.write_bytes(data); unzip(z, root); z.unlink()
            else: put(root, fn, data)
    if not n: raise HTTPError(400, "파일이 없습니다. files=@원고.md 처럼 보내 주세요")
    return config


class Handler(BaseHTTPRequestHandler):
    server_version = "bookframe"; protocol_version = "HTTP/1.1"; jobs = None; token = ""; local = True

    def log_message(self, *a): pass

    def send(self, code, data, ctype="application/json; charset=utf-8", extra=()):
        if not isinstance(data, bytes): data = json.dumps(data, ensure_ascii=False, indent=1).encode()
        self.send_response(code); self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(len(data)))
        for k, v in extra: self.send_header(k, v)
        if self.close_connection: self.send_header("Connection", "close")
        self.end_headers(); self.wfile.write(data)

    def guard(self):
        host = re.sub(r":\d+$", "", self.headers.get("Host", "")).strip("[]")
        if self.local and host not in LOCAL: raise HTTPError(403, "이 주소로는 열 수 없습니다")
        if self.headers.get("Origin"): raise HTTPError(403, "브라우저 페이지에서 보내는 요청은 받지 않습니다")
        if self.token and not hmac.compare_digest(self.headers.get("Authorization", "").encode(), f"Bearer {self.token}".encode()): raise HTTPError(401, "토큰이 필요합니다")

    def handle_all(self):
        try:
            self.guard(); u = urlsplit(self.path); parts = [x for x in u.path.split("/") if x]
            if self.command == "GET" and not parts: return self.send(200, {"service": "bookframe", "usage": __doc__.strip().split("\n")})
            if parts[:2] != ["v1", "books"] or len(parts) > 4: raise HTTPError(404, "없는 주소입니다")
            if self.command == "POST" and len(parts) == 2: return self.create(parse_qs(u.query))
            j = self.jobs.jobs.get(parts[2]) if len(parts) > 2 else None
            if not j: raise HTTPError(404, "없는 작업입니다")
            if self.command == "DELETE" and len(parts) == 3:
                if not j["done"].is_set(): raise HTTPError(409, "아직 조판 중입니다")
                self.jobs.drop(j["id"]); return self.send(200, {"id": j["id"], "status": "deleted"})
            if self.command == "GET" and len(parts) == 3: return self.send(200, self.view(j))
            if self.command == "GET" and parts[3:] == ["pdf"]: return self.pdf(j)
            raise HTTPError(405, "지원하지 않는 요청입니다")
        except HTTPError as e:
            self.close_connection = True; self.send(e.code, {"error": str(e)})
        except (BrokenPipeError, ConnectionResetError): self.close_connection = True

    do_GET = do_POST = do_DELETE = handle_all

    def view(self, j):
        v = {k: j[k] for k in ("id", "status", "log", "error", "report") if k in j}
        if j["status"] == "done": v["pdf"] = f"/v1/books/{j['id']}/pdf"
        return v

    def pdf(self, j):
        if j["status"] == "failed": raise HTTPError(422 if j.get("user_error") else 500, j["error"])
        if j["status"] != "done": raise HTTPError(409, "아직 조판 중입니다")
        self.send(200, (self.jobs.dir / j["id"] / "book.pdf").read_bytes(), "application/pdf",
                  [("Content-Disposition", 'attachment; filename="book.pdf"'), ("X-Bookframe-Id", j["id"]), ("X-Bookframe-Warnings", str(len(j["report"]["warnings"])))])

    def create(self, query):
        try: n = int(self.headers.get("Content-Length", ""))
        except ValueError: raise HTTPError(411, "Content-Length가 필요합니다")
        if not 0 < n <= MAX_BODY: raise HTTPError(413, f"본문은 {MAX_BODY >> 20}MB까지입니다")
        body = self.rfile.read(n); k, d = self.jobs.new(); root = d / "src"; config = None
        try:
            ct = self.headers.get("Content-Type", "")
            if ct.startswith("multipart/form-data"): config = multipart(ct, body, root)
            else:
                (d / "up.zip").write_bytes(body); top = unzip(d / "up.zip", root); (d / "up.zip").unlink()
                if top != root: top.rename(d / "top"); shutil.rmtree(root); (d / "top").rename(root)
                config = query.get("config", [None])[0]
            try: config = json.loads(config) if config else None
            except ValueError as e: raise HTTPError(400, f"config JSON 오류: {e}")
            if config is not None and not isinstance(config, dict): raise HTTPError(400, "config는 JSON 객체여야 합니다")
        except BaseException: self.jobs.drop(k); raise
        j = self.jobs.start(k, config)
        if query.get("wait", ["0"])[0] in ("1", "true"): j["done"].wait(); return self.pdf(j)
        self.send(202, self.view(j), extra=[("Location", f"/v1/books/{k}")])


def make(host="127.0.0.1", port=8765, token=None):
    token = os.environ.get("BOOKFRAME_TOKEN", "") if token is None else token
    if host not in LOCAL and not token: raise BookError("밖에서 접속할 수 있게 열려면 BOOKFRAME_TOKEN을 먼저 정해 주세요")
    H = type("H", (Handler,), {"jobs": Jobs(), "token": token, "local": host in LOCAL})
    s = ThreadingHTTPServer((host, port), H); s.daemon_threads = True; return s


def serve(host, port):
    s = make(host, port); print(f"bookframe API: http://{host}:{s.server_port}/v1/books", flush=True)
    try: s.serve_forever()
    except KeyboardInterrupt: pass
    finally: shutil.rmtree(s.RequestHandlerClass.jobs.dir, ignore_errors=True)
