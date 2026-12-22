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
    "theme": {
        "page": "A5", "margin": [19, 15, 18, 15], "font_size": 9.2, "line_height": 1.76,
        "navy": "#14233C", "accent": "#D9583F", "paper": "#F6F4EE", "line": "#E2E8F0", "comic_bg": "#05080F",
        "serif": {}, "sans": "Pretendard", "css": "",
    },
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
        else: out[k] = v
    return out


def load(root, override=None):
    f = Path(root) / "book.json"
    data = {}
    if f.exists():
        try: data = json.loads(f.read_text(encoding="utf-8"))
        except ValueError as e: raise BookError(f"book.json을 읽을 수 없습니다: {e}")
        if not isinstance(data, dict): raise BookError("book.json은 객체여야 합니다")
    cfg = merge(merge(DEFAULT, data), override or {}, "config")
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
    if cfg["chapter_level"] not in ("auto", 1, 2, 3): raise BookError("chapter_level은 auto, 1, 2, 3 중 하나입니다")
    if cfg["soft_breaks"] not in ("space", "break"): raise BookError("soft_breaks는 space 또는 break입니다")
    return cfg


def inside(root, rel):
    """root 밖을 가리키는 경로는 거절한다."""
    root = Path(root).resolve(); p = (root / rel).resolve()
    if p != root and root not in p.parents: raise BookError(f"원고 폴더 밖의 경로입니다: {rel}")
    return p
