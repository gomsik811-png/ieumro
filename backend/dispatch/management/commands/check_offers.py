from django.core.management.base import BaseCommand, CommandError

from dispatch import worker_status


class Command(BaseCommand):
    help = "콜 작업자(run_offers)가 제때 일하는지 본다. 문제가 있으면 종료 코드 1로 끝난다."

    def add_arguments(self, parser):
        parser.add_argument("--notify", action="store_true", help="정상과 이상이 바뀌면 ALERT_WEBHOOK_URL로 알린다.")

    def handle(self, *args, **options):
        lines, problems = worker_status.check()
        self.stdout.write("\n".join(lines))
        if options["notify"]:
            try:
                worker_status.notify(problems)
            except (OSError, ValueError) as exc:  # 주소가 비밀값이라 오류 내용은 남기지 않는다.
                self.stderr.write(f"알림을 보내지 못했습니다. 다음 점검에서 다시 보냅니다: {type(exc).__name__}")
        if problems:
            raise CommandError("콜 작업자를 확인하세요. " + " / ".join(problems))
        self.stdout.write("정상")
