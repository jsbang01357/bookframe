# bookframe

마크다운(.md .txt)이나 Word(.docx) 원고와 삽화를 폴더째 넘기면 책 PDF를 만드는 공통 조판기. 『가능성의 부채』 조판에서 출발했고 『의세계에 전생한 공학자는 자꾸 모델을 만든다』로 검증했다.

하는 일: 표지·속표지·차례·부 표제지·장·부록 구성, 머리말과 쪽번호, PDF 책갈피, 각주(장 끝), 그림 크기와 용량 맞춤.
그림이 밀려 생긴 큰 빈칸과 몇 줄뿐인 마지막 쪽은 여러 번 다시 조판하며 줄이고, 남은 것은 `warnings`로 알려 준다.

## 설치

Python 3.11 이상과 Chrome이 필요하다. Word 원고에는 pandoc도 필요하다. 글꼴은 KoPubWorld 바탕과 Pretendard를 쓴다.

```bash
git clone https://github.com/jsbang01357/bookframe.git && cd bookframe
python3 -m venv .venv && .venv/bin/pip install -e .
```

## 명령줄

```bash
.venv/bin/bookframe build 원고폴더 -o 책.pdf
```

## API

```bash
.venv/bin/bookframe serve
```

파일을 그냥 던지기. 그림은 이름으로 찾으므로 폴더 구조가 달라도 된다.

```bash
curl -F files=@1장.md -F files=@2장.md -F files=@그림.png -F 'config={"title":"책 제목","author":"지은이"}' "http://127.0.0.1:8765/v1/books?wait=1" -o 책.pdf
```

폴더를 zip으로 던지기.

```bash
curl -H "Content-Type: application/zip" --data-binary @원고.zip "http://127.0.0.1:8765/v1/books?wait=1" -o 책.pdf
```

`?wait=1`을 빼면 작업 번호를 바로 돌려준다. `GET /v1/books/{id}`로 상태와 경고를, `/v1/books/{id}/pdf`로 PDF를 받고, `DELETE`로 지운다. 끝난 작업은 다음 요청이 올 때 24시간이 지난 것부터 지우고, 서버를 끄면 모두 지운다.

기본은 이 컴퓨터에서만 접속할 수 있다. `--host`로 밖에 열려면 환경 변수 `BOOKFRAME_TOKEN`을 정해야 하고, 요청에 `Authorization: Bearer 토큰`을 붙인다. 암호화는 하지 않으므로 외부 공개에는 HTTPS 프록시를 앞에 둔다.

## book.json

원고 폴더에 두거나 API의 `config`로 보낸다. 모두 생략할 수 있고, 전체 항목과 기본값은 `bookframe/config.py`에 있다.

| 항목 | 뜻 |
|---|---|
| `title` `subtitle` `author` `lang` | 책 정보 |
| `manuscript` | 원고 파일 목록. 비우면 폴더 안 원고 전부를 이름순으로 |
| `cover` `back_cover` | 비우면 `표지` `cover` `뒤표지` `back` 이름의 그림을 찾는다 |
| `theme.page` | `A5` `B5` `B6` `신국판` `46판` `A4` 또는 `[가로, 세로]` mm |
| `theme.accent` `navy` `paper` `font_size` `css` | 색, 글자 크기, 덧붙일 CSS 파일 |
| `soft_breaks` | 문단 안 줄바꿈을 `space`(잇기) 또는 `break`(살리기) |
| `join_broken_lines` | 문장 중간에서 끊긴 문단을 잇는다. 블로그에서 옮긴 원고용이며, 이은 곳은 결과의 `joined_lines`에 남는다 |

`# Part 1. 제목`이 있으면 그 아래 `##`가 장이 되고, 없으면 `#`가 장이 된다. 다르게 하려면 `chapter_level`을 정한다.

수식과 인터넷 주소로 된 그림은 지원하지 않는다.

## 시험

```bash
.venv/bin/python -m unittest tests.test_bookframe
```
