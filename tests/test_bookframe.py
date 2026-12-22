import io, json, shutil, subprocess, tempfile, threading, unittest, urllib.error, urllib.request, zipfile
from pathlib import Path

import pymupdf
from PIL import Image

from bookframe import build, config
from bookframe.layout import move
from bookframe.manuscript import Source, parse, structure
from bookframe.server import make


def folder(d, files):
    for n, s in files.items():
        p = Path(d) / n; p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(s) if isinstance(s, bytes) else p.write_text(s, encoding="utf-8")
    return Path(d)


def png(w=600, h=400):
    b = io.BytesIO(); Image.new("RGB", (w, h), "#88aaee").save(b, "PNG"); return b.getvalue()


def read(files, over=None):
    with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as t:
        cfg = config.load(folder(d, files), over); src = Source(d, cfg, t)
        N, notes, log = parse(src, cfg, lambda p: p.name)
        return structure(N, cfg, src.warn), notes, log, src.warn, cfg


def boxkey(doc, n, k): return [float(x) for x in doc.xref_get_key(doc[n].xref, k)[1].strip("[]").split()]


class Publish(unittest.TestCase):
    """출판용: 인쇄 본문, 표지 펼침면, 판권지, 디자인 틀."""
    BOOK = {"a.md": "# 저자 소개\n\n## 아무개\n\n쓴 사람.\n\n\\newpage\n\n# 목차\n\n- 하나\n- 둘\n\n# Part 1. 처음\n\n\\newpage\n\n## 1. 하나\n\n" + "글입니다.\n\n" * 60 + "![](a.png){width=100%}\n\n## 2. 둘\n\n끝입니다.\n", "a.png": png(300, 200), "cover.png": png(600, 900)}

    def test_manual_toc_newpage_and_author(self):
        S, *_ = read(self.BOOK)
        self.assertEqual([(c["label"], c["title"]) for c in S], [("AUTHOR", "저자 소개"), ("PART 01", "처음"), ("", "하나"), ("", "둘")]); self.assertNotIn("intro", S[1])

    def test_print_edition(self):
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as o:
            r = build(folder(d, self.BOOK), f"{o}/b.pdf", {"title": "책", "output": "print", "colophon": [["발행처", "어느 출판사"]], "figures": {"a.png": "small"}}, lambda s: None, f"{o}/c.pdf")
            with pymupdf.open(f"{o}/b.pdf") as b:
                self.assertEqual(b.page_count % 4, 0); self.assertEqual(b.page_count, r["pages"])
                self.assertTrue(all(x["page"] % 2 for x in r["outline"]), r["outline"])            # 장은 모두 오른쪽 쪽
                for x in r["outline"]: self.assertIn(x["title"].split()[-1], b[x["page"] - 1].get_text())
                x0, y0, x1, y1 = boxkey(b, 5, "TrimBox"); self.assertAlmostEqual((x1 - x0) / 72 * 25.4, 148, 1); self.assertAlmostEqual((y1 - y0) / 72 * 25.4, 210, 1)
                self.assertTrue(any("어느 출판사" in p.get_text() for p in b))
            with pymupdf.open(f"{o}/c.pdf") as c:
                x0, _, x1, _ = boxkey(c, 0, "TrimBox"); self.assertAlmostEqual((x1 - x0) / 72 * 25.4, 296 + r["spine_mm"], 1)
            self.assertTrue(any("해상도" in w for w in r["warnings"]))

    def test_templates_build_and_bad_values_refused(self):
        for bad in ({"theme": {"template": "x"}}, {"theme": {"body_font": "x"}}, {"output": "x"}, {"print": {"bleed": 99}}, {"theme": {"gutter": 20}, "output": "print"}):
            with self.assertRaises(config.BookError), tempfile.TemporaryDirectory() as d: build(folder(d, {"a.md": "# 장\n\n글."}), f"{d}/o.pdf", bad, lambda s: None)
        for t in config.TEMPLATES:
            with tempfile.TemporaryDirectory() as d: self.assertGreater(build(folder(d, {"a.md": "# 장\n\n글."}), f"{d}/o.pdf", {"theme": {"template": t}}, lambda s: None)["pages"], 1)


class Parse(unittest.TestCase):
    def test_parts_and_specials(self):
        S, *_ = read({"a.md": "# 프롤로그\n\n여는 제목\n\n본문.\n\n# Part 1. 하나\n\n## 1. 첫 장\n\n글.\n\n# 부록 (Appendix)\n\n## 덧붙임\n\n글.\n"})
        self.assertEqual([(c["t"], c["label"], c["title"]) for c in S], [("chapter", "PROLOGUE", "여는 제목"), ("part", "PART 01", "하나"), ("chapter", "", "첫 장"), ("part", "APPENDIX", "부록"), ("chapter", "", "덧붙임")])

    def test_files_become_chapters_in_natural_order(self):
        S, *_ = read({"10_끝.md": "글.", "2_둘.md": "글.", "1_하나.md": "# 하나\n\n글.", "README.md": "무시"})
        self.assertEqual([c["title"] for c in S], ["하나", "둘", "끝"])

    def test_text_before_first_heading_is_kept(self):
        S, *_ = read({"a.md": "앞글입니다.\n\n# 장\n\n본문."})
        self.assertEqual(S[0]["nodes"][0][1], ["앞글입니다."])

    def test_join_only_when_asked(self):
        t = {"a.md": "# 장\n\n완성된 제품보다\n\n과정이 중요하다.\n\n에너지\n\n집중도\n\n끝이다."}
        self.assertEqual(len(read(t)[0][0]["nodes"]), 5)
        n = read(t, {"join_broken_lines": True})[0][0]["nodes"]
        self.assertEqual([x[1] for x in n], [["완성된 제품보다 과정이 중요하다."], ["에너지", "집중도"], ["끝이다."]])

    def test_bold_before_particle_and_unsafe_input(self):
        n = read({"a.md": '# 장\n\n**"구조"**는 <script>x</script> [나쁜](javascript:alert) 글.'})[0][0]["nodes"][0][1][0]
        self.assertIn("<strong>&quot;구조&quot;</strong>는", n); self.assertNotIn("<script", n); self.assertNotIn("<a class", n)

    def test_images_found_by_name_and_missing_reported(self):
        S, _, _, warn, _ = read({"글/a.md": "# 장\n\n![](x/그림.png)\n\n설명\n\n![](없음.png)\n\n끝.", "삽화/그림.png": png()})
        self.assertEqual((S[0]["nodes"][0][0], S[0]["nodes"][0][2]), ("fig", "설명")); self.assertTrue(any("없음.png" in w for w in warn))

    def test_outside_paths_refused(self):
        with self.assertRaises(config.BookError): config.inside("/tmp", "../etc/hosts")
        S, _, _, warn, _ = read({"a.md": "# 장\n\n![](/etc/hosts)\n\n글."}); self.assertTrue(warn)

    def test_bad_config(self):
        for c in ({"titel": "x"}, {"theme": {"page": "A9"}}, {"theme": {"accent": "red;}"}}, {"join_broken_lines": "yes"}):
            with self.assertRaises(config.BookError): read({"a.md": "글."}, c)

    def test_stray_hash_in_heading(self):
        self.assertEqual(read({"a.md": "# 장\n\n### # 1) 절\n\n글."})[0][0]["nodes"][0][2], "1) 절")

    def test_empty_section_warns(self):
        self.assertTrue(any("본문이 없는 절" in w for w in read({"a.md": "# 장\n\n## 빈 절\n\n## 다음\n\n글.\n\n# 둘째 장\n\n글."})[3]))

    def test_move_keeps_figure_order(self):
        N = [("fig", 0, "", "f1"), ("p", ["a"]), ("h", 1, "", ""), ("p", ["b"]), ("fig", 0, "", "f2")]
        self.assertEqual([n[0] for n in move(N, {"f1": 9})], ["p", "h", "p", "fig", "fig"])
        self.assertEqual([n[0] for n in move(N, {"f1": 1})][:2], ["p", "fig"])


class Render(unittest.TestCase):
    MD = "# 책 제목\n\n## 1. 첫 장\n\n가나다라 문장입니다.[^1]\n\n![](그림.png)\n\n- 하나\n- 둘\n\n1. 가\n2. 나\n\n```\ncode <x>\n```\n\n| 가 | 나 |\n|---|---|\n| 1 | 2 |\n\n[^1]: 주석 내용\n\n## 2. 둘째 장\n\n끝 문장.\n"

    def test_pdf(self):
        with tempfile.TemporaryDirectory() as d:
            folder(d, {"a.md": self.MD, "그림.png": png()}); r = build(d, Path(d) / "o.pdf", {"theme": {"page": "46판"}}, lambda s: None)
            with pymupdf.open(Path(d) / "o.pdf") as p:
                t = "".join(x.get_text() for x in p); toc = p.get_toc()
                self.assertEqual((r["title"], [x[1] for x in toc]), ("책 제목", ["1. 첫 장", "2. 둘째 장"]))
                self.assertIn("둘째 장", p[toc[1][2] - 1].get_text()); self.assertAlmostEqual(p[0].rect.width / 72 * 25.4, 128, delta=.5)
                for w in ("주석 내용", "code <x>", "끝 문장."): self.assertIn(w, t)
                self.assertFalse(any("mark.invalid" in (l.get("uri") or "") for x in p for l in x.get_links()))


    @unittest.skipUnless(shutil.which("pandoc"), "pandoc 없음")
    def test_word_with_image(self):
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as o:
            folder(o, {"a.md": "# 워드 장\n\n본문입니다.\n\n![](그림.png)\n", "그림.png": png()})
            subprocess.run(["pandoc", "a.md", "-o", str(Path(d) / "원고.docx")], cwd=o, check=True)
            r = build(d, Path(o) / "o.pdf", None, lambda s: None)
            self.assertEqual((r["title"], r["images"], r["warnings"]), ("워드 장", 1, []))


class Api(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.s = make(port=0, token=""); threading.Thread(target=cls.s.serve_forever, daemon=True).start(); cls.u = f"http://127.0.0.1:{cls.s.server_port}"

    @classmethod
    def tearDownClass(cls): cls.s.shutdown(); cls.s.server_close()

    def call(self, path, data=None, **h):
        try:
            with urllib.request.urlopen(urllib.request.Request(self.u + path, data=data, headers=h), timeout=100) as r: return r.status, r.read()
        except urllib.error.HTTPError as e: return e.code, e.read()

    def zip(self, files):
        b = io.BytesIO()
        with zipfile.ZipFile(b, "w") as z: [z.writestr(k, v) for k, v in files.items()]
        return b.getvalue()

    def test_zip_wait(self):
        c, b = self.call("/v1/books?wait=1", self.zip({"내 책/원고.md": "# 하나\n\n글.\n\n# 둘\n\n글.", "내 책/그림.png": png()}), **{"Content-Type": "application/zip"})
        self.assertEqual((c, b[:5]), (200, b"%PDF-"))

    def test_multipart_job(self):
        b = "XX"; body = (f'--{b}\r\nContent-Disposition: form-data; name="files"; filename="원고.md"\r\n\r\n# 장\n\n글.\r\n'
                          f'--{b}\r\nContent-Disposition: form-data; name="config"\r\n\r\n{{"title":"API 책"}}\r\n--{b}--\r\n').encode()
        c, r = self.call("/v1/books", body, **{"Content-Type": f"multipart/form-data; boundary={b}"}); self.assertEqual(c, 202); i = json.loads(r)["id"]
        self.s.RequestHandlerClass.jobs.jobs[i]["done"].wait(100); j = json.loads(self.call(f"/v1/books/{i}")[1])
        self.assertEqual((j["status"], j["report"]["title"]), ("done", "API 책")); self.assertEqual(self.call(j["pdf"])[1][:5], b"%PDF-")

    def test_refusals(self):
        z = {"Content-Type": "application/zip"}
        self.assertEqual(self.call("/v1/books", self.zip({"../x.md": "글"}), **z)[0], 400)
        self.assertEqual(self.call("/v1/books", b"nope", **z)[0], 400)
        self.assertEqual(self.call("/v1/books?wait=1", self.zip({"a.png": png()}), **z)[0], 422)
        self.assertEqual(self.call("/", Origin="https://evil.example")[0], 403)
        self.assertEqual(self.call("/", Host="evil.example")[0], 403)
        self.assertEqual(self.call("/v1/books/none")[0], 404)

    def test_public_needs_token(self):
        with self.assertRaises(config.BookError): make("0.0.0.0", 0, "")


if __name__ == "__main__":
    unittest.main()
