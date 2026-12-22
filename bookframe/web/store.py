"""계정·책·조판 작업 저장소. SQLite와 폴더 하나로 끝낸다."""
import hashlib, hmac, json, os, secrets, shutil, sqlite3, subprocess, sys, threading, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SCHEMA = """
create table if not exists users(id text primary key, email text unique not null, name text not null, pw text not null, created real not null);
create table if not exists sessions(token text primary key, user_id text not null references users(id) on delete cascade, expires real not null);
create table if not exists books(id text primary key, user_id text not null references users(id) on delete cascade, name text not null, settings text not null default '{}', created real not null, updated real not null);
create table if not exists renders(id text primary key, book_id text not null references books(id) on delete cascade, kind text not null, status text not null, log text not null default '[]', report text, error text, settings text not null, created real not null, finished real);
create index if not exists books_user on books(user_id); create index if not exists renders_book on renders(book_id, created);
"""
SESSION = 30 * 86400
KEEP = 4                                   # 책마다 종류별로 남길 조판본 수


def new_id(): return secrets.token_urlsafe(12).replace("-", "x").replace("_", "y")
def digest(t): return hashlib.sha256(t.encode()).hexdigest()


def hash_pw(pw, salt=None):
    salt = salt or secrets.token_bytes(16); return salt.hex() + "$" + hashlib.scrypt(pw.encode(), salt=salt, n=2 ** 14, r=8, p=1).hex()


def check_pw(pw, stored): return hmac.compare_digest(hash_pw(pw, bytes.fromhex(stored.split("$")[0])), stored)


DUMMY = hash_pw("bookframe")               # 없는 계정도 같은 시간이 걸리게


class Store:
    def __init__(self, data, workers=None):
        self.dir = Path(data).expanduser().resolve(); self.dir.mkdir(parents=True, exist_ok=True); os.chmod(self.dir, 0o700)
        self.lock = threading.RLock(); self.db = sqlite3.connect(self.dir / "app.db", check_same_thread=False); self.db.row_factory = sqlite3.Row
        self.db.executescript("pragma journal_mode=wal; pragma foreign_keys=on;" + SCHEMA)
        self.run("update renders set status='failed', error='서버가 다시 시작돼 멈췄습니다. 다시 눌러 주세요', finished=? where status in ('queued','running')", time.time())
        n = workers or int(os.environ.get("BOOKFRAME_WORKERS", "2"))
        self.pools = {"full": ThreadPoolExecutor(n), "sample": ThreadPoolExecutor(n)}; self.procs = {}

    def run(self, q, *a):
        with self.lock, self.db: return self.db.execute(q, a).rowcount
    def all(self, q, *a):
        with self.lock: return [dict(r) for r in self.db.execute(q, a).fetchall()]
    def one(self, q, *a): return next(iter(self.all(q, *a)), None)

    # ── 계정 ──
    def signup(self, email, name, pw):
        try: u = new_id(); self.run("insert into users values(?,?,?,?,?)", u, email, name, hash_pw(pw), time.time()); return u
        except sqlite3.IntegrityError: return None

    def login(self, email, pw):
        u = self.one("select * from users where email=?", email); ok = check_pw(pw, u["pw"] if u else DUMMY); return u["id"] if u and ok else None

    def session(self, user):
        t = secrets.token_urlsafe(32); self.run("delete from sessions where expires<?", time.time())
        self.run("insert into sessions values(?,?,?)", digest(t), user, time.time() + SESSION); return t

    def user(self, token): return self.one("select u.id, u.email, u.name from sessions s join users u on u.id=s.user_id where s.token=? and s.expires>?", digest(token), time.time()) if token else None

    # ── 책 ──
    def src(self, book): return self.dir / "books" / book / "src"

    def book(self, user, book):
        b = self.one("select * from books where id=? and user_id=?", book, user)
        if b: b["settings"] = json.loads(b["settings"])
        return b

    def create_book(self, user, name):
        k, t = new_id(), time.time(); self.src(k).mkdir(parents=True); self.run("insert into books values(?,?,?,?,?,?)", k, user, name, "{}", t, t); return k

    def save(self, book, settings=None, name=None):
        if settings is not None: self.run("update books set settings=?, updated=? where id=?", json.dumps(settings, ensure_ascii=False), time.time(), book)
        if name is not None: self.run("update books set name=?, updated=? where id=?", name, time.time(), book)

    def delete_book(self, book):
        for r in self.all("select id from renders where book_id=?", book): self.cancel(r["id"])
        self.run("delete from books where id=?", book); shutil.rmtree(self.dir / "books" / book, ignore_errors=True)

    # ── 조판 ──
    def out(self, r): return self.dir / "books" / r["book_id"] / "renders" / r["id"]

    def render(self, user, k):
        r = self.one("select r.* from renders r join books b on b.id=r.book_id where r.id=? and b.user_id=?", k, user); return self.open(r)

    @staticmethod
    def open(r):
        if r: r["log"] = json.loads(r["log"]); r["report"] = json.loads(r["report"]) if r["report"] else None; r["settings"] = json.loads(r["settings"])
        return r

    def renders(self, book): return [self.open(r) for r in self.all("select * from renders where book_id=? order by created desc", book)]

    def start(self, book, kind, settings):
        if kind == "sample":
            for r in self.all("select id from renders where book_id=? and kind='sample' and status in ('queued','running')", book): self.cancel(r["id"])
        k = new_id(); self.run("insert into renders(id,book_id,kind,status,settings,created) values(?,?,?,?,?,?)", k, book, kind, "queued", json.dumps(settings, ensure_ascii=False), time.time())
        self.pools["sample" if kind == "sample" else "full"].submit(self.work, k); return k

    def cancel(self, k):
        self.run("update renders set status='cancelled', finished=? where id=? and status in ('queued','running')", time.time(), k)
        with self.lock: p = self.procs.get(k)
        if p: p.terminate()

    def work(self, k):
        if not self.run("update renders set status='running' where id=? and status='queued'", k): return
        r = self.open(self.one("select * from renders where id=?", k)); d = self.out(r); snap, log, report, error = d / "src", [], None, None
        try:
            shutil.copytree(self.src(r["book_id"]), snap, copy_function=os.link)       # 조판하는 동안 원고가 바뀌어도 흔들리지 않게
            kind = r["kind"]; cfg = {**r["settings"], "output": "print" if kind == "print" else "web"}
            p = subprocess.Popen([sys.executable, "-m", "bookframe.web.worker"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8")
            with self.lock: self.procs[k] = p
            if self.one("select status from renders where id=?", k)["status"] != "running": p.terminate()
            stop = threading.Timer(1200, p.kill); stop.start()
            try:
                p.stdin.write(json.dumps({"src": str(snap), "out": str(d / "book.pdf"), "cover": str(d / "cover.pdf") if kind == "print" else None, "config": cfg, "sample": kind == "sample"})); p.stdin.close()
                for line in p.stdout:
                    m = json.loads(line)
                    if "log" in m: log.append(m["log"]); self.run("update renders set log=? where id=?", json.dumps(log, ensure_ascii=False), k)
                    report, error = m.get("report", report), m.get("error", error)
                p.wait()
            finally: stop.cancel()
            if not report and not error: error = "조판이 끝나지 않았습니다. 다시 눌러 주세요"
        except Exception as e: print(f"render {k}: {type(e).__name__}: {e}", file=sys.stderr); error = "조판을 시작하지 못했습니다"
        finally:
            with self.lock: self.procs.pop(k, None)
            shutil.rmtree(snap, ignore_errors=True)
            self.run("update renders set status=?, report=?, error=?, finished=? where id=? and status='running'", "done" if report else "failed", json.dumps(report, ensure_ascii=False) if report else None, error, time.time(), k)
            for old in self.all("select * from renders where book_id=? and kind=? and status not in ('queued','running') order by created desc", r["book_id"], r["kind"])[KEEP if r["kind"] != "sample" else 1:]:
                self.run("delete from renders where id=?", old["id"]); shutil.rmtree(self.out(old), ignore_errors=True)
            if not self.one("select id from books where id=?", r["book_id"]): shutil.rmtree(self.dir / "books" / r["book_id"], ignore_errors=True)

    def close(self):
        with self.lock: ps = list(self.procs.values())
        for p in ps: p.terminate()
        for x in self.pools.values(): x.shutdown(wait=True, cancel_futures=True)
        self.db.close()
