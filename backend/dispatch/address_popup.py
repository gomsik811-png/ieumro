"""도로명주소 검색 팝업이 고른 주소를 돌려주는 곳. 로그인 정보나 DB는 쓰지 않는다.

도로명주소 사이트는 고른 주소를 이 주소로 POST한다. 화면(SPA)은 POST를 받을 수 없으므로,
같은 주소의 등록 화면에 값을 넘기고 닫히는 작은 페이지를 돌려준다.
"""

import json

from django.http import HttpResponse
from django.views.decorators.http import require_POST

FIELDS = {"address": "roadAddrPart1", "detail": "addrDetail"}
# </script>나 태그로 읽히지 않게 바꾼다. 누구나 이 주소로 아무 값이나 보낼 수 있다.
UNSAFE = {ord("<"): "\\u003C", ord(">"): "\\u003E", ord("&"): "\\u0026", 0x2028: "\\u2028", 0x2029: "\\u2029"}
PAGE = """<!doctype html><html lang="ko"><meta charset="utf-8"><title>주소 선택</title>
<p>주소를 등록 화면에 넣었습니다. 이 창을 닫아 주세요.</p>
<script>
const channel = new BroadcastChannel('ieumro-address')
channel.postMessage(%s)
setTimeout(() => window.close(), 100)
</script></html>"""


@require_POST
def chosen(request):
    # 등록 화면이 만든 번호를 그대로 돌려준다. 화면은 자기가 연 팝업의 답만 받는다.
    found = {name: request.POST.get(sent, "").strip()[:200] for name, sent in FIELDS.items()}
    found["ticket"] = request.GET.get("ticket", "")[:64]
    response = HttpResponse(PAGE % json.dumps(found, ensure_ascii=False).translate(UNSAFE))
    response["Cache-Control"] = "no-store"
    # 기본값(same-origin)이면 스스로 닫지 못한다.
    response["Cross-Origin-Opener-Policy"] = "unsafe-none"
    return response
