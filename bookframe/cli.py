import argparse, json, sys
from pathlib import Path

from .config import BookError


def main():
    ap = argparse.ArgumentParser(prog="bookframe", description="원고 폴더를 책 PDF로 조판합니다")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="폴더 하나를 PDF로"); b.add_argument("folder"); b.add_argument("-o", "--out", default="book.pdf")
    b.add_argument("--config", help="book.json을 덮어쓸 JSON 문자열"); b.add_argument("--report", help="결과 보고를 쓸 JSON 파일")
    s = sub.add_parser("serve", help="HTTP API 열기"); s.add_argument("--host", default="127.0.0.1"); s.add_argument("--port", type=int, default=8765)
    w = sub.add_parser("web", help="웹앱 열기"); w.add_argument("--host", default="127.0.0.1"); w.add_argument("--port", type=int, default=8780)
    w.add_argument("--data", default=str(Path.home() / ".bookframe"), help="계정·원고·PDF를 둘 폴더"); w.add_argument("--no-signup", action="store_true", help="새 가입을 막기")
    a = ap.parse_args()
    try:
        if a.cmd == "serve":
            from .server import serve
            return serve(a.host, a.port)
        if a.cmd == "web":
            try: import uvicorn; from .web.app import create
            except ImportError: raise BookError("웹앱에는 추가 꾸러미가 필요합니다: pip install 'bookframe[web]'")
            print(f"bookframe 웹앱: http://{a.host}:{a.port}", flush=True)
            return uvicorn.run(create(a.data, signup=not a.no_signup), host=a.host, port=a.port, log_level="warning")
        from .layout import build
        try: over = json.loads(a.config) if a.config else None
        except ValueError as e: raise BookError(f"--config JSON 오류: {e}")
        r = build(a.folder, a.out, over)
        if a.report: Path(a.report).write_text(json.dumps(r, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"{a.out}: {r['pages']}쪽, {r['bytes'] / 1e6:.1f}MB")
        for w in r["warnings"]: print("  주의:", w)
    except BookError as e: sys.exit(f"오류: {e}")


if __name__ == "__main__":
    main()
