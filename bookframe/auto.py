"""원고와 표지를 보고 디자인을 골라 준다."""
import colorsys

from PIL import Image


def recommend(o):
    """outline() 결과 → 디자인 틀·판형과 그 까닭."""
    k, n = o["kinds"], max(1, sum(o["kinds"].values())); figs = k.get("fig", 0)
    heads, tables = k.get("h", 0), k.get("table_open", 0); code = k.get("fence", 0) + k.get("code_block", 0)
    lists = k.get("bullet_list_open", 0) + k.get("ordered_list_open", 0); chars = sum(c["chars"] for c in o["sections"])
    if code >= 3 or tables + k.get("info", 0) >= 8 or (lists + heads) / n > .22:
        why = "코드·표·목록·소제목이 많은 실용서 원고예요"; t, page = "practical", "신국판" if tables or code else "A5"
    elif o["notes"] >= 15 and o["notes"] * 4000 > chars: why = f"각주가 {o['notes']}개인 인문·학술 원고예요"; t, page = "academic", "신국판"
    elif heads / n < .01 and figs / n < .01 and chars > 20000: why = "소제목과 그림이 거의 없는 이야기 글이에요"; t, page = "literary", "46판"
    else: why = "짧은 문단과 그림이 어우러진 에세이·교양 원고예요"; t, page = "modern", "A5"
    return {"template": t, "page": page, "why": why}


def lum(c):
    f = lambda v: v / 12.92 if v <= .03928 else ((v + .055) / 1.055) ** 2.4
    return .2126 * f(c[0]) + .7152 * f(c[1]) + .0722 * f(c[2])


def palette(path):
    """표지 그림 → 제목색(어두운 색)·강조색·바탕색. 흰 종이에서 읽히는 대비를 지킨다."""
    im = Image.open(path).convert("RGB"); im.thumbnail((160, 160)); q = im.quantize(24).convert("RGB"); total = q.width * q.height
    cols = [(n / total, tuple(v / 255 for v in c)) for n, c in q.getcolors(100)]
    hls = [(n, *colorsys.rgb_to_hls(*c)) for n, c in cols]
    hexa = lambda c: "#" + "".join(f"{round(v * 255):02X}" for v in c)
    main = max(hls, key=lambda x: x[0] * (.2 + x[3]) * (1.6 if x[2] < .45 else 1)); h = main[1]
    navy = colorsys.hls_to_rgb(h, .19, min(.55, main[3]))
    away = lambda x: min(abs(x[1] - h), 1 - abs(x[1] - h))
    a = max(hls, key=lambda x: x[3] * (1 - abs(2 * x[2] - 1)) * (.25 + away(x)) * min(1, x[0] * 25 + .15))
    if a[3] < .2: a = (0, h, .4, .35)
    l, s = min(a[2], .5), min(.85, a[3])
    while 1.05 / (lum(colorsys.hls_to_rgb(a[1], l, s)) + .05) < 4 and l > .1: l -= .02
    return {"navy": hexa(navy), "accent": hexa(colorsys.hls_to_rgb(a[1], l, s)), "paper": hexa(colorsys.hls_to_rgb(h, .966, .3)), "line": hexa(colorsys.hls_to_rgb(h, .89, .25))}
