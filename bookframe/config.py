"""book.json 읽기와 기본값. 모든 항목은 생략할 수 있다."""
import copy, json, re
from pathlib import Path

DEFAULT = {
    "title": "", "title_lines": [], "subtitle": "", "author": "", "lang": "ko",
    "manuscript": [],            # 원고 파일/글롭. 비우면 폴더 안 .md .txt .docx 전부(경로순)
    "cover": "", "back_cover": "",  # 비우면 cover/표지 · back/뒤표지 이름의 그림을 찾는다
    "chapter_level": "auto",     # 장으로 볼 제목 단계(1 또는 2)
    "title_quote_from": "",      # 속표지에 옮겨 실을 원고 문단의 첫 줄
    "soft_breaks": "space",      # 문단 안 줄바꿈: space(이어 붙임) | break(살림)
    "join_broken_lines": False,  # 문장 중간에서 끊긴 문단 잇기(블로그에서 옮긴 원고용)
    "renumber_sections": False,  # "1) 제목" 절 번호를 순서대로 다시 매김
    "opening_images_full_page": False,  # 여는 글 앞머리 그림을 전면 쪽으로
    "caption_max": 60,
    "info_keys": [], "info_titles": [],  # "형태: …" 같은 줄을 정보 상자로 묶을 이름들
    "drop": [], "drop_tail": [], "split_before": [], "split_after": [],
    "edition": "",               # 속표지 아래 판 표시
    "colophon": [], "copyright": "",  # 판권지: [["발행일", "2026-01-01"], …]
    "figures": {},               # 그림 파일 이름 → small | medium | large | page
    "output": "web",             # web(표지 포함, 화면·전자책용) | print(본문만, 인쇄소용)
    "print": {"bleed": 3, "marks": True, "chapter_start": "right", "pad": 4, "sheet_mm": 0.12},
    "theme": {
        "template": "modern", "body_font": "kopub-batang", "gutter": 4, "header": True,
        "line_break": "word",    # 줄바꿈: word(어절) | char(글자, 줄 끝이 고르다)
        "page": "A5", "margin": [19, 15, 18, 15], "font_size": 9.2, "line_height": 1.76,
        "navy": "#14233C", "accent": "#D9583F", "paper": "#F6F4EE", "line": "#E2E8F0", "comic_bg": "#05080F",
        "serif": {}, "sans": "Pretendard", "css": "",
    },
}
TEMPLATES = {
    "modern": {"name": "모던 에세이", "desc": "고딕 제목과 색 띠. 에세이·교양서", "theme": {}},
    "literary": {"name": "문학", "desc": "명조 제목, 들여쓰기 문단. 소설·산문", "theme": {"font_size": 9.6, "line_height": 1.85, "margin": [22, 17, 20, 18], "accent": "#7A4B3A", "navy": "#2A2320", "paper": "#F7F3EC", "line": "#E4DCCF"}},
    "practical": {"name": "실용서", "desc": "굵은 색면 장 머리와 강조 상자. 실용·자기계발·IT", "theme": {"body_font": "kopub-dotum", "font_size": 9, "line_height": 1.72, "accent": "#1F7A5C", "navy": "#12382D", "paper": "#EEF6F2", "line": "#CFE3DA"}},
    "academic": {"name": "인문·학술", "desc": "절제된 흑백, 촘촘한 본문. 인문·학술서", "theme": {"font_size": 9.3, "line_height": 1.7, "margin": [20, 17, 20, 19], "accent": "#3C4A5C", "navy": "#1C222B", "paper": "#F4F4F2", "line": "#D9DBDD"}},
}
FONTS = {   # 본문 글꼴: 이름, 굵기별 파일 이름 틀
    "kopub-batang": ("KoPubWorld 바탕", {"400": "KoPubWorld Batang*Medium.*", "700": "KoPubWorld Batang*Bold.*"}),
    "kopub-dotum": ("KoPubWorld 돋움", {"400": "KoPubWorld Dotum*Medium.*", "700": "KoPubWorld Dotum*Bold.*"}),
    "pretendard": ("Pretendard", {"400": "Pretendard-Regular.*", "700": "Pretendard-Bold.*"}),
    "noto-serif": ("본명조 (Noto Serif KR)", {"400": "NotoSerif*KR*Regular.*", "700": "NotoSerif*KR*Bold.*"}),
    "nanum-myeongjo": ("나눔명조", {"400": "NanumMyeongjo.*", "700": "NanumMyeongjoBold.*"}),
    "ridi-batang": ("리디바탕", {"400": "RIDIBatang.*", "700": "RIDIBatang.*"}),
}
PAGES = {"A5": (148, 210), "B5": (176, 250), "B6": (125, 176), "신국판": (152, 225), "46판": (128, 188), "국판": (148, 210), "A4": (210, 297)}


class BookError(Exception):
    """사용자가 고칠 수 있는 입력 문제."""


def merge(a, b, where="book.json"):
    out = copy.deepcopy(a)
    for k, v in b.items():
        if k.startswith("_"): continue
        if k not in a: raise BookError(f"{where}: 모르는 항목 '{k}'")
        d = a[k]
        if isinstance(d, dict):
            if not isinstance(v, dict): raise BookError(f"{where}: '{k}'는 객체여야 합니다")
            out[k] = merge(d, v, f"{where}.{k}") if d else v
        elif isinstance(d, bool) and not isinstance(v, bool): raise BookError(f"{where}: '{k}'는 true/false여야 합니다")
        elif isinstance(d, list) and not isinstance(v, list): raise BookError(f"{where}: '{k}'는 목록이어야 합니다")
        elif isinstance(d, str) and k != "page" and not isinstance(v, str) and k != "chapter_level": raise BookError(f"{where}: '{k}'는 글자여야 합니다")
        elif isinstance(d, list) and k not in ("margin", "colophon") and not all(isinstance(x, str) for x in v): raise BookError(f"{where}: '{k}'에는 글자만 넣을 수 있습니다")
        elif isinstance(d, (int, float)) and not isinstance(d, bool) and (isinstance(v, bool) or not isinstance(v, (int, float))): raise BookError(f"{where}: '{k}'는 숫자여야 합니다")
        else: out[k] = v
    return out


def load(root, override=None):
    f = Path(root) / "book.json"
    data = {}
    if f.exists():
        try: data = json.loads(f.read_text(encoding="utf-8"))
        except ValueError as e: raise BookError(f"book.json을 읽을 수 없습니다: {e}")
        if not isinstance(data, dict): raise BookError("book.json은 객체여야 합니다")
    name = ((override or {}).get("theme") or {}).get("template") or (data.get("theme") or {}).get("template") or "modern"
    if name not in TEMPLATES: raise BookError(f"디자인 틀 '{name}'을 모릅니다. {', '.join(TEMPLATES)}")
    base = merge(DEFAULT, {"theme": TEMPLATES[name]["theme"]})
    cfg = merge(merge(base, data), override or {}, "config")
    t = cfg["theme"]
    p = t["page"]
    t["size"] = PAGES.get(p) if isinstance(p, str) else tuple(p) if isinstance(p, list) and len(p) == 2 else None
    if not t["size"] or not all(isinstance(x, (int, float)) and 80 <= x <= 400 for x in t["size"]):
        raise BookError(f"판형 '{p}'을 모릅니다. {', '.join(PAGES)} 또는 [가로mm, 세로mm]")
    if len(t["margin"]) != 4 or not all(isinstance(x, (int, float)) and 0 <= x <= 60 for x in t["margin"]):
        raise BookError("theme.margin은 [위, 오른쪽, 아래, 왼쪽] mm입니다")
    for k in ("navy", "accent", "paper", "line", "comic_bg"):
        if not re.fullmatch(r"#[0-9A-Fa-f]{6}", str(t[k])): raise BookError(f"theme.{k}는 #RRGGBB 꼴이어야 합니다")
    for k in ("font_size", "line_height"):
        if not isinstance(t[k], (int, float)) or not 1 <= t[k] <= 20: raise BookError(f"theme.{k} 값이 이상합니다")
    if not re.fullmatch(r"[\w \-]+", t["sans"]): raise BookError("theme.sans는 글꼴 이름이어야 합니다")
    pr = cfg["print"]
    if not all(isinstance(v, str) for v in t["serif"].values()): raise BookError("theme.serif는 굵기별 글꼴 파일 경로입니다")
    if t["body_font"] not in FONTS: raise BookError(f"본문 글꼴 '{t['body_font']}'을 모릅니다")
    if t["line_break"] not in ("word", "char"): raise BookError("theme.line_break는 word 또는 char입니다")
    if cfg["output"] not in ("web", "print"): raise BookError("output은 web 또는 print입니다")
    if pr["chapter_start"] not in ("any", "right"): raise BookError("print.chapter_start는 any 또는 right입니다")
    num = lambda v, a, b: isinstance(v, (int, float)) and not isinstance(v, bool) and a <= v <= b
    if not (num(pr["bleed"], 0, 10) and num(pr["sheet_mm"], .03, .5) and num(t["gutter"], 0, 20)): raise BookError("도련·종이 두께·안쪽 여백 값이 이상합니다")
    if pr["pad"] not in (1, 2, 4, 8, 16): raise BookError("print.pad는 1, 2, 4, 8, 16 중 하나입니다")
    if not all(v in ("small", "medium", "large", "page") for v in cfg["figures"].values()): raise BookError("figures 값은 small, medium, large, page 중 하나입니다")
    if not all(isinstance(r, list) and len(r) == 2 and all(isinstance(x, str) for x in r) for r in cfg["colophon"]): raise BookError("colophon은 [항목, 내용] 목록입니다")
    if cfg["chapter_level"] not in ("auto", 1, 2, 3): raise BookError("chapter_level은 auto, 1, 2, 3 중 하나입니다")
    if cfg["soft_breaks"] not in ("space", "break"): raise BookError("soft_breaks는 space 또는 break입니다")
    return cfg


def inside(root, rel):
    """root 밖을 가리키는 경로는 거절한다."""
    root = Path(root).resolve(); p = (root / rel).resolve()
    if p != root and root not in p.parents: raise BookError(f"원고 폴더 밖의 경로입니다: {rel}")
    return p
