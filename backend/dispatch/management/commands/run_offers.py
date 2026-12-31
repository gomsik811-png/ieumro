import time

from django.core.management.base import BaseCommand
from django.db import close_old_connections

from dispatch import add_ons, offers


WAITING_EVERY = 10


class Command(BaseCommand):
    help = "만료된 추천 콜을 닫고 다음 등급 공개를 앞당긴다. 기사 기다리기를 켠 요청은 새 기사를 찾는다. 서버와 함께 계속 실행한다."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="한 번만 정리하고 끝낸다.")
        parser.add_argument("--interval", type=float, default=2, help="정리 간격(초)")

    def handle(self, *args, **options):
        if options["once"]:
            add_ons.expire()
            offers.search_waiting()
            self.stdout.write(f"요청 {offers.refresh_all()}건을 확인했습니다.")
            return
        searched = 0.0
        self.stdout.write(f"{options['interval']}초마다 추천 콜을 정리합니다. Ctrl+C로 끝냅니다.")
        while True:
            close_old_connections()
            try:
                offers.refresh_all()
                add_ons.expire()
                # 기사 전체를 다시 평가하므로 콜 정리보다 드물게 한다.
                if time.monotonic() - searched >= WAITING_EVERY:
                    searched = time.monotonic()
                    offers.search_waiting()
            except Exception as exc:  # DB가 잠시 끊겨도 계속 돈다.
                self.stderr.write(f"정리 실패, 다시 시도합니다: {type(exc).__name__}")
            time.sleep(options["interval"])
