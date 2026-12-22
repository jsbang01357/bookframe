import io, json, tempfile, time, unittest, warnings, zipfile

from PIL import Image

warnings.filterwarnings("ignore")
from fastapi.testclient import TestClient

from bookframe import auto
from bookframe.web.app import create

H = {"X-Bookframe": "1"}
MD = "# Part 1. 처음\n\n## 1. 하나\n\n" + "글입니다.\n\n" * 20 + "![](그림.png)\n\n## 2. 둘\n\n끝입니다.\n"


def png(c="#224488", s=(600, 850)): b = io.BytesIO(); Image.new("RGB", s, c).save(b, "PNG"); return b.getvalue()


class Web(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(); cls.app = create(cls.tmp.name); cls.ctx = TestClient(cls.app, headers=H); cls.ctx.__enter__(); cls.a, cls.b = cls.join("a@example.com"), cls.join("b@example.com")

    @classmethod
    def tearDownClass(cls): cls.ctx.__exit__(None, None, None); cls.tmp.cleanup()

    @classmethod
    def join(cls, mail):
        c = TestClient(cls.app, headers=H); assert c.post("/api/signup", json={"email": mail, "name": "출판사", "password": "test-pass-1"}).status_code == 200; return c

    def book(self, c, files=None):
        k = c.post("/api/books", json={"name": "시험"}).json()["id"]
        r = c.post(f"/api/books/{k}/files", files=[("files", (n, d)) for n, d in (files or {"책/글.md": MD.encode(), "책/그림.png": png(), "책/cover.png": png("#AA3311")}).items()]); self.assertEqual(r.status_code, 200, r.text); return k

    def wait(self, c, k):
        for _ in range(240):
            r = c.get(f"/api/renders/{k}").json()
            if r["status"] not in ("queued", "running"): return r
            time.sleep(.25)
        self.fail("조판이 끝나지 않음")

    def test_login_and_cross_site(self):
        c = TestClient(self.app); self.assertEqual(c.get("/api/books").status_code, 401)
        self.assertEqual(c.post("/api/login", json={"email": "a@example.com", "password": "test-pass-1"}).status_code, 403)               # 헤더 없음
        self.assertEqual(c.post("/api/login", headers=H | {"Origin": "https://evil.example"}, json={"email": "a@example.com", "password": "test-pass-1"}).status_code, 403)
        r = c.post("/api/login", headers=H, json={"email": "A@example.com ", "password": "test-pass-1"}); self.assertEqual(r.status_code, 200); self.assertIn("httponly", r.headers["set-cookie"].lower())
        self.assertEqual(c.get("/api/books").status_code, 200); c.post("/api/logout", headers=H); self.assertEqual(c.get("/api/books").status_code, 401)
        codes = [c.post("/api/login", headers=H, json={"email": "b@example.com", "password": "x"}).status_code for _ in range(9)]; self.assertEqual((codes[0], codes[-1]), (401, 429))
        self.assertEqual(c.post("/api/signup", headers=H, json={"email": "a@example.com", "name": "x", "password": "test-pass-1"}).status_code, 409)

    def test_other_users_books_are_invisible(self):
        k = self.book(self.a); r = self.a.post(f"/api/books/{k}/renders", json={"kind": "sample"}).json()["id"]
        for m, u in (("get", f"books/{k}"), ("get", f"books/{k}/outline"), ("delete", f"books/{k}"), ("get", f"books/{k}/text/글.md"), ("get", f"renders/{r}"), ("get", f"renders/{r}/book.pdf"), ("get", f"renders/{r}/book/1.png"), ("delete", f"renders/{r}")):
            self.assertEqual(getattr(self.b, m)(f"/api/{u}").status_code, 404, u)
        self.assertNotIn(k, [x["id"] for x in self.b.get("/api/books").json()]); self.assertEqual(self.wait(self.a, r)["status"], "done")

    def test_paths_and_settings_stay_inside(self):
        k = self.book(self.a)
        for p in ("..%2F..%2Fapp.db", "%2Fetc%2Fhosts"): self.assertIn(self.a.get(f"/api/books/{k}/text/{p}").status_code, (404, 422))
        z = io.BytesIO()
        with zipfile.ZipFile(z, "w") as f: f.writestr("../../x.md", "x")
        self.assertEqual(self.a.post(f"/api/books/{k}/files", files=[("files", ("a.zip", z.getvalue()))]).status_code, 400)
        for s in ({"theme": {"css": "x.css"}}, {"output": "print"}, {"theme": {"navy": "red;}"}}, {"theme": {"font_size": "9"}}, {"title": 3}, {"print": {"bleed": 99}}, {"figures": {"a": "huge"}}):
            self.assertEqual(self.a.patch(f"/api/books/{k}", json={"settings": s}).status_code, 422, s)
        self.a.patch(f"/api/books/{k}", json={"settings": {"theme": {"serif": {"400": "../../app.db"}}}}); r = self.a.post(f"/api/books/{k}/renders", json={"kind": "sample"})
        self.assertEqual(self.wait(self.a, r.json()["id"])["status"], "failed")

    def test_drop_to_print_pdf(self):
        k = self.book(self.a); o = self.a.get(f"/api/books/{k}/outline").json(); self.assertEqual([c["title"] for c in o["sections"]], ["처음", "하나", "둘"]); self.assertEqual(o["figures"], ["그림.png"])
        r = self.a.post(f"/api/books/{k}/auto").json(); self.assertEqual(r["book"]["settings"]["title"], "시험")
        for kind in ("web", "print"):
            i = self.a.post(f"/api/books/{k}/renders", json={"kind": kind}).json()["id"]; v = self.wait(self.a, i); self.assertEqual(v["status"], "done", v["error"])
            p = self.a.get(f"/api/renders/{i}/book.pdf"); self.assertTrue(p.content.startswith(b"%PDF")); self.assertEqual(self.a.get(f"/api/renders/{i}/book/1.png?w=99999").headers["content-type"], "image/jpeg")
            self.assertEqual(self.a.get(f"/api/renders/{i}/cover.pdf").status_code, 200 if kind == "print" else 404); self.assertEqual(self.a.get(f"/api/renders/{i}/book/999.png").status_code, 404)
        self.a.put(f"/api/books/{k}/text/글.md", json={"text": "# 새 장\n\n글."}); self.assertTrue(all(x["stale"] for x in self.a.get(f"/api/books/{k}").json()["renders"]))
        self.assertEqual(self.a.delete(f"/api/books/{k}").status_code, 200); self.assertFalse((self.app.state.store.dir / "books" / k).exists())

    def test_book_json_is_imported_without_css(self):
        k = self.book(self.a, {"글.md": MD.encode(), "book.json": json.dumps({"title": "제목", "output": "print", "theme": {"css": "a.css", "accent": "#112233"}}).encode()})
        s = self.a.get(f"/api/books/{k}").json()["settings"]; self.assertEqual(s, {"title": "제목", "theme": {"accent": "#112233"}})

    def test_auto_palette_is_readable(self):
        for c in ("#FFEE22", "#FFFFFF", "#101010", "#2288FF"):
            p = auto.palette(io.BytesIO(png(c, (60, 80)))); a = tuple(int(p["accent"][i:i + 2], 16) / 255 for i in (1, 3, 5)); self.assertGreaterEqual(1.05 / (auto.lum(a) + .05), 3.9)


if __name__ == "__main__": unittest.main()
