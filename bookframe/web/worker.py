"""조판 하나를 맡는 별도 프로세스. 표준 출력에 한 줄에 하나씩 JSON을 낸다."""
import json, sys, traceback

from ..config import BookError
from ..layout import build


def main():
    spec = json.loads(sys.stdin.read()); say = lambda **k: print(json.dumps(k, ensure_ascii=False), flush=True)
    try:
        r = build(spec["src"], spec["out"], spec["config"], lambda s: say(log=s), spec.get("cover"), spec.get("sample", False)); say(report=r)
    except BookError as e: say(error=str(e))
    except Exception as e: traceback.print_exc(); say(error=f"조판 중 오류가 났습니다 ({type(e).__name__})")


if __name__ == "__main__": main()
