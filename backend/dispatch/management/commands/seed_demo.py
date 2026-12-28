import csv
from datetime import date, datetime, timedelta
from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.utils import timezone

from dispatch import proofs, services
from dispatch.models import (
    Availability,
    CargoItem,
    DeliveryProof,
    Driver,
    Hub,
    Request,
    RequestRevision,
    Shipper,
    Source,
    Vehicle,
)

DATA = Path(__file__).resolve().parents[2] / "demo"
CSV_DATE = date(2026, 12, 24)
MARKETS = {"DJ", "GJ"}
PREFERENCES = {"1": True, "0": False, "": None}  # 빈칸은 비선호가 아니라 미설정


def rows(name):
    with open(DATA / f"{name}.csv", encoding="utf-8-sig", newline="") as file:
        return list(csv.DictReader(file))


class Command(BaseCommand):
    help = "팀 시연 자료(거점 6곳, 기사 8명, 요청 1041~1043)를 넣는다."

    def add_arguments(self, parser):
        parser.add_argument("--date", type=date.fromisoformat, default=CSV_DATE, help="시연일. 기본값 2026-12-24")
        parser.add_argument("--reset", action="store_true", help="업무 데이터를 모두 지우고 다시 넣는다. 되돌릴 수 없다.")

    def handle(self, *args, **options):
        if settings.DATA_MODE != "DEMO":
            raise CommandError("DATA_MODE가 DEMO일 때만 실행할 수 있습니다.")
        if not settings.DEMO_PASSWORD:
            raise CommandError(".env의 DEMO_PASSWORD를 입력하세요.")
        self.shift = options["date"] - CSV_DATE
        with transaction.atomic():
            if options["reset"]:
                self.reset()
            elif Request.objects.filter(request_id__in=["1041", "1042", "1043"]).exists():
                raise CommandError("이미 시연 자료가 있습니다. 처음부터 다시 넣으려면 --reset을 붙이세요.")
            self.seed()
        self.stdout.write(f"시연일 {options['date']}. 화주 shipper, 기사 d1 d3 a b c d e f 계정을 만들었습니다.")
        if options["date"] <= timezone.localdate():
            self.stdout.write(self.style.WARNING("시연일이 오늘이거나 지났습니다. 지난 상차 시각의 콜은 수락할 수 없습니다."))

    def reset(self):
        if Driver.objects.filter(data_mode="REAL").exists() or Request.objects.filter(data_mode="REAL").exists():
            raise CommandError("실제 데이터가 있어 지우지 않았습니다.")
        accounts = [
            *Shipper.objects.exclude(account_id=None).values_list("account_id", flat=True),
            *Driver.objects.exclude(account_id=None).values_list("account_id", flat=True),
        ]
        photos = list(DeliveryProof.objects.values_list("file_path", flat=True))
        with connection.cursor() as cursor:
            # 코드표와 혼적 규칙은 마이그레이션이 채우므로 남긴다.
            cursor.execute(
                "SELECT string_agg(format('freight.%I', tablename), ',') FROM pg_tables"
                " WHERE schemaname='freight' AND tablename NOT IN"
                " ('cargo_categories','cargo_compatibility','body_types','tonnage_classes')"
            )
            cursor.execute(f"TRUNCATE {cursor.fetchone()[0]}")
        User.objects.filter(pk__in=[int(a) for a in accounts if a.isdigit()]).delete()
        # DB 변경이 확정된 뒤에 지운다. 되돌려지면 사진도 남는다.
        transaction.on_commit(lambda: [proofs.storage().delete(path) for path in photos])

    def at(self, text):
        return datetime.fromisoformat(text) + self.shift

    def user(self, username):
        if User.objects.filter(username=username).exists():
            raise CommandError(f"이미 {username} 계정이 있습니다. --reset으로 다시 넣거나 계정을 확인하세요.")
        return str(User.objects.create_user(username, password=settings.DEMO_PASSWORD).pk)

    def seed(self):
        source = Source.objects.create(
            source_id="DEMO-HUBS",
            title="팀 시연 자료의 거점 6곳",
            snapshot_id="2026-12-15",
            collected_at=datetime(2026, 12, 15, tzinfo=timezone.get_default_timezone()),
        )
        for row in rows("hubs"):
            Hub.objects.create(
                hub_id=row["hub_id"],
                hub_type="MARKET" if row["hub_id"] in MARKETS else "APC",
                name=row["name"],
                address=row["address"],
                area=row["area"],
                lat=round(float(row["lat"]), 6),
                lon=round(float(row["lon"]), 6),
                coordinate_status="CANDIDATE",
                coordinate_source=source,
                data_mode="DEMO",
            )
        for number, row in enumerate(rows("drivers"), 1):
            key = row["driver_id"]
            driver = Driver.objects.create(
                driver_id=key,
                display_name=f"기사 {key}",
                account_id=self.user(key.lower()),
                accepting_calls=True,
                approval_status="APPROVED",
                data_mode="DEMO",
            )
            vehicle = Vehicle.objects.create(
                vehicle_id=f"V-{key}",
                plate_no=f"시연{number:02d}가{number:04d}",
                vehicle_type=row["vehicle_type"],
                body_type_id=row["body_type"],
                tonnage_class_id=row["tonnage_class"],
                capacity_kg=int(row["capacity_kg"]),
                capacity_volume_m3=row["capacity_volume_m3"],
                cargo_bay_length_m=row["cargo_bay_length_m"],
                cargo_bay_width_m=row["cargo_bay_width_m"],
                cargo_bay_height_m=row["cargo_bay_height_m"],
            )
            Availability.objects.create(
                availability_id=f"AV-{key}",
                driver=driver,
                vehicle=vehicle,
                origin_hub_id=row["origin"],
                destination_hub_id=row["destination"],
                available_from=self.at(row["available_from"]),
                available_to=self.at(row["available_to"]),
                deadhead_km=row["deadhead_km"],
                approach_min=int(row["approach_min"]),
                prefers_destination=PREFERENCES[row["prefers_destination"].strip()],
                data_mode="DEMO",
            )
        shipper = Shipper.objects.create(
            shipper_id="S1", display_name="시연 화주", account_id=self.user("shipper")
        )
        for row in rows("requests"):
            request = Request.objects.create(request_id=row["request_id"], shipper=shipper, data_mode="DEMO")
            preferred = self.at(row["preferred_at"])
            RequestRevision.objects.create(
                request=request,
                revision=1,
                origin_hub_id=row["origin"],
                destination_hub_id=row["destination"],
                required_type=row["required_type"],
                weight_kg=int(row["weight_kg"]),
                cargo_category="식품",
                preferred_at=preferred,
                latest_at=self.at(row["latest_at"]),
                selected_pickup_at=preferred,
                step_min=int(row["step_min"]),
                load_min=int(row["load_min"]),
                drive_min=int(row["drive_min"]),
                unload_min=int(row["unload_min"]),
                route_km=row["route_km"],
                fare_krw=int(row["fare_krw"]),
                time_source="DEMO",
                # 기획서 시나리오 5: 1041은 직접 배차, 나머지는 자동 추천
                dispatch_mode="DIRECT" if row["request_id"] == "1041" else "AUTO",
            )
            CargoItem.objects.create(
                cargo_item_id=services.new_id("cargo"),
                request=request,
                revision=1,
                cargo_category="식품",
                weight_kg=int(row["weight_kg"]),
            )
