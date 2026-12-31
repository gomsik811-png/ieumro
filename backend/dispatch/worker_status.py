"""콜 작업자(run_offers)의 상태를 남기고 점검한다.

작업자는 오류가 나도 계속 다시 시도하므로 프로세스가 살아 있는 것만으로는 일하고 있는지 알 수 없다.
상태는 DB가 멈춰도 남도록 파일에 적는다. 작업자와 점검 명령을 같은 서버에서 실행해야 한다.
"""

import json
import logging
import os
import time
import urllib.request
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.db import Error as DbError
from django.db.models import Count, Min

from . import offers
from .models import Offer

log = logging.getLogger(__name__)

JOBS = {"clean": "콜 정리", "search": "기다리는 요청의 기사 찾기"}
STALE_SEC = 60  # 마지막 성공이 이보다 오래되면 멈춘 것으로 본다. 정리는 2초, 기사 찾기는 10초마다 한다.
OVERDUE_SEC = 60  # 만료된 콜이 이보다 오래 열려 있으면 밀린 것으로 본다.


def _read(path):
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
        return found if isinstance(found, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(path, value):
    """읽는 쪽이 쓰다 만 내용을 보지 않게 새 파일로 바꿔치기한다."""
    draft = path.with_name(path.name + ".tmp")
    draft.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    os.replace(draft, path)


def _state_path():
    return Path(settings.OFFER_WORKER_STATE)


class Recorder:
    """작업마다 마지막 성공 시각과 연속 실패 횟수를 남긴다. 다시 켜도 앞의 기록에 이어서 센다."""

    def __init__(self):
        saved = _read(_state_path())
        self.jobs = {name: {"succeeded_at": None, "failures": 0, "error": None} | saved.get(name, {}) for name in JOBS}
        self.writable = True

    def run(self, name, work):
        job = self.jobs[name]
        try:
            work()
        except Exception as exc:  # DB가 잠시 끊겨도 계속 돈다.
            job["failures"] += 1
            job["error"] = type(exc).__name__
            # 같은 실패가 되풀이되면 원인은 처음 한 번만 남긴다.
            first = job["failures"] == 1
            log.error("%s 실패 %d번째, 다시 시도합니다: %s", JOBS[name], job["failures"], job["error"], exc_info=first)
        else:
            job.update(succeeded_at=time.time(), failures=0, error=None)
        self._save()

    def _save(self):
        try:
            _write(_state_path(), self.jobs)
            self.writable = True
        except OSError as exc:  # 기록하지 못해도 콜 정리는 계속한다. 점검에서는 멈춘 것으로 보인다.
            if self.writable:
                log.error("작업자 상태를 기록하지 못했습니다: %s", type(exc).__name__)
            self.writable = False


def overdue():
    """작업자가 닫아야 하는데 아직 열려 있는 만료된 콜의 수와 가장 오래 밀린 시간(초)."""
    at = offers.now()
    count, oldest = 0, at
    # 작업자가 실제로 정리하는 대상과 같아야 한다. 최초 콜과 혼적 제안의 정리 조건이 다르다.
    for rows in (offers.pending_requests(), Offer.objects.filter(match_mode="ADD_ON", response="PENDING")):
        found = rows.filter(expires_at__lte=at).aggregate(n=Count("pk", distinct=True), oldest=Min("expires_at"))
        count += found["n"]
        oldest = min(oldest, found["oldest"] or at)
    return count, (at - oldest) // timedelta(seconds=1)


def check():
    """(현재 상태, 문제) 목록. 요청 번호나 사람 정보는 넣지 않아 밖으로 보내도 된다."""
    lines, problems = [], []
    state = _read(_state_path())
    for name, label in JOBS.items():
        job = state.get(name) or {}
        failures = job.get("failures", 0)
        if job.get("succeeded_at") is None:
            line = f"{label}: 성공한 기록이 없음"
            bad = True
        else:
            age = max(0, int(time.time() - job["succeeded_at"]))
            line = f"{label}: 마지막 성공 {age}초 전"
            bad = age > STALE_SEC
        if failures:
            line += f", 연속 실패 {failures}번({job.get('error')})"
        lines.append(line)
        # DB를 재시작할 때처럼 잠깐 실패한 것은 알리지 않는다. 실패가 이어지면 마지막 성공이 오래돼 걸린다.
        if bad:
            problems.append(line)
    try:
        count, late = overdue()
    except DbError as exc:
        line = f"만료된 콜: DB를 읽지 못함({type(exc).__name__})"
        problems.append(line)
    else:
        line = f"만료됐는데 열려 있는 콜: {count}건" + (f", 가장 오래된 것 {late}초" if count else "")
        if late > OVERDUE_SEC:
            problems.append(line)
    return [*lines, line], problems


def notify(problems):
    """정상과 이상이 바뀔 때만 Discord에 알린다. 보내지 못하면 다음 점검에서 다시 보낸다. 보냈으면 True."""
    path = _state_path().with_suffix(".alert.json")
    if not settings.ALERT_WEBHOOK_URL or bool(problems) == _read(path).get("alerted", False):
        return False
    text = "\n".join(["콜 작업자에 문제가 있습니다.", *problems]) if problems else "콜 작업자가 정상으로 돌아왔습니다."
    request = urllib.request.Request(
        settings.ALERT_WEBHOOK_URL,
        data=json.dumps({"content": text}).encode(),
        # Discord는 파이썬 기본 User-Agent를 막는다.
        headers={"Content-Type": "application/json", "User-Agent": "offer-worker-check/1.0"},
    )
    with urllib.request.urlopen(request, timeout=5):
        pass
    _write(path, {"alerted": bool(problems)})
    return True
