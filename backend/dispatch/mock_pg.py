"""모의 PG. 실제 결제사 대신 시험 카드에 따라 정해진 결과만 돌려준다.

우리 DB를 읽거나 쓰지 않는다. 실제 PG로 바꿀 때는 charge()와 lookup()을 바꾸면 된다.
"""

import hashlib
from dataclasses import dataclass

CARDS = [
    ("APPROVE", "승인되는 시험 카드"),
    ("DECLINE", "거절되는 시험 카드"),
    ("NO_RESPONSE", "응답이 오지 않는 시험 카드. 다시 확인하면 승인된다"),
]


class NoResponse(Exception):
    """PG가 결제를 받았는지 알 수 없다. 거절로 처리하지 말고 lookup()으로 확인한다."""


@dataclass(frozen=True)
class Result:
    transaction_id: str
    failure_reason: str | None = None

    @property
    def approved(self):
        return self.failure_reason is None


def charge(order_id, amount_krw, card):
    """결제를 요청한다."""
    if card == "NO_RESPONSE":
        raise NoResponse
    return lookup(order_id, amount_krw, card)


def lookup(order_id, amount_krw, card):
    """앞서 요청한 결제의 결과를 묻는다. 같은 주문 번호에는 늘 같은 답을 준다."""
    transaction_id = f"MOCK-{hashlib.sha256(order_id.encode()).hexdigest()[:16].upper()}"
    return Result(transaction_id, "카드사에서 승인을 거절했습니다." if card == "DECLINE" else None)
