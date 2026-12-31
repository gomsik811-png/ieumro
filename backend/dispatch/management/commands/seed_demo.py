import csv
import io
import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.utils import timezone
from PIL import Image, ImageDraw

from dispatch import add_ons, fare_items, payments, proofs, receipts, services
from dispatch.lanes import LANES, PATHS
from dispatch.models import (
    Availability,
    CargoItem,
    Contract,
    DeliveryProof,
    DemoMessage,
    Driver,
    DriverPreferredRegion,
    Hub,
    Offer,
    Request,
    RequestRevision,
    Shipper,
    Source,
    Vehicle,
)

DATA = Path(__file__).resolve().parents[2] / "demo"
CSV_DATE = date(2026, 12, 24)
MARKETS = {"DJ", "GJ"}
# 기획서 시나리오 6. 서울·천안·대구는 정한 거점이 없어 주소와 좌표가 없는 가상 거점을 쓴다.
ADD_ON_HUBS = {"SE": ("서울", "11000"), "CA": ("천안", "44130"), "DG": ("대구", "27000")}
ADD_ON_LEGS = [("CA", 90, 80), ("DJ", 75, 60), ("DG", 150, 120), ("BS", 110, 90)]
# 요청, 상차지, 하차지, 중량, 상차 시작, 상차 마감, 배송 마감, 운임, 종류
ADD_ON_ORDERS = [
    ("1051", "SE", "BS", 2000, "08:00", "08:30", "16:00", 230000, "AMBIENT_FOOD"),
    ("1052", "CA", "DG", 1000, "09:30", "10:30", "14:30", 130000, "AMBIENT_FOOD"),
    ("1053", "DJ", "BS", 1500, "10:30", "11:30", "16:00", 150000, "AMBIENT_FOOD"),
]
ADD_ON_REQUESTS = [
    ("1061", "CA", "DG", 500, "09:00", "12:00", "18:00", 80000, "AMBIENT_FOOD"),
    ("1062", "DG", "BS", 1000, "12:00", "15:00", "18:00", 60000, "AMBIENT_FOOD"),
    ("1063", "CA", "DG", 501, "09:00", "12:00", "18:00", 82000, "AMBIENT_FOOD"),
    ("1064", "DG", "DJ", 300, "12:00", "15:00", "18:00", 50000, "AMBIENT_FOOD"),
    ("1065", "DJ", "BS", 200, "10:00", "13:00", "18:00", 40000, "CHEMICAL"),
]
# 진행 중인 화면까지 보여 줄 자료. 기사, 구간, 차종, 적재 한도, 적재 부피, 형태, 톤급, 적재함(m)
# 1042와 1043의 기사 수와 이유가 바뀌지 않게 대전 → 부산과 광주 → 강릉에는 기사를 더하지 않는다.
# 화성 → 용인으로 돌아오는 시간이 등록돼 있지 않아 한 기사가 하루에 한 운행만 맡는다.
SHOWCASE_DRIVERS = [
    ("J", "YI", "HS", "DRY", 3000, 20, "WING", "T3_5", ("4.6", "2.1", "2.1")),
    ("K", "YI", "HS", "COLD", 1000, 6, "BOX", "T1", ("2.5", "1.5", "1.6")),
    ("L", "YI", "HS", "DRY", 5000, 30, "CARGO", "T5", ("6.0", "2.3", "2.2")),
    ("M", "YI", "HS", "DRY", 3000, 20, "WING", "T3_5", ("4.6", "2.1", "2.1")),
    ("N", "YI", "HS", "DRY", 3000, 20, "WING", "T3_5", ("4.6", "2.1", "2.1")),
]
# 요청, 구간, 차종, 품명, 종류, 중량, 상차 시각, 운임
SHOWCASE_REQUESTS = [
    ("1031", "YI", "HS", "DRY", "쌀 20kg 포대", "AMBIENT_FOOD", 800, "07:00", 88000),
    ("1032", "DJ", "BS", "DRY", "생활용품", "GENERAL", 1500, "09:30", 330000),
    ("1033", "YI", "HS", "COLD", "냉장 두부", "CHILLED_FOOD", 600, "07:30", 130000),
    ("1034", "YI", "HS", "DRY", "사과 10kg 박스", "PRODUCE", 2000, "10:00", 115000),
    ("1035", "YI", "HS", "DRY", "생수", "AMBIENT_FOOD", 3500, "08:00", 150000),
    ("1036", "YI", "HS", "DRY", "포장 자재", "GENERAL", 1200, "13:00", 95000),
    ("1037", "DJ", "BS", "DRY", "과자", "AMBIENT_FOOD", 700, "13:00", 250000),
    ("1038", "YI", "HS", "DRY", "배추 망", "PRODUCE", 500, "15:00", 92000),
    ("1039", "DJ", "BS", "DRY", "통조림", "AMBIENT_FOOD", 1000, "13:30", 300000),
]
RECEIVER = {"receiver_name": "김인수", "receiver_phone": "010-0000-0000"}
SEOUL = "11000"
PREFERENCES = {"1": True, "0": False, "": None}  # 빈칸은 비선호가 아니라 미설정


def rows(name):
    with open(DATA / f"{name}.csv", encoding="utf-8-sig", newline="") as file:
        return list(csv.DictReader(file))


class Command(BaseCommand):
    help = "팀 시연 자료(거점 6곳, 기사 8명, 요청 1041~1043)를 넣는다."

    def add_arguments(self, parser):
        parser.add_argument("--date", type=date.fromisoformat, help="시연일. 기본값은 내일")
        parser.add_argument("--reset", action="store_true", help="업무 데이터를 모두 지우고 다시 넣는다. 되돌릴 수 없다.")
        parser.add_argument("--no-input", action="store_true", help="--reset에서 지울 자료를 보여 준 뒤 확인을 묻지 않는다.")
        parser.add_argument("--delete-public", action="store_true", help="--reset에서 공공 자료(APC 거점)도 지운다. 다시 적재해야 한다.")

        parser.add_argument("--add-ons", action="store_true", help="혼적 시연(시나리오 6)의 기사 G, 운행 1건, 요청 8건도 넣는다.")

        parser.add_argument("--showcase", action="store_true", help="진행 단계마다 요청 9건과 기사 J~N을 더 넣고, 모든 요청에 받는 사람을 넣는다.")

    def handle(self, *args, **options):
        if settings.DATA_MODE != "DEMO":
            raise CommandError("DATA_MODE가 DEMO일 때만 실행할 수 있습니다.")
        if not settings.DEMO_PASSWORD:
            raise CommandError(".env의 DEMO_PASSWORD를 입력하세요.")
        options["date"] = options["date"] or timezone.localdate() + timedelta(days=1)
        if (options["add_ons"] or options["showcase"]) and options["date"] <= timezone.localdate():
            raise CommandError("이 자료는 출발 전 운행이 필요합니다. --date에 내일 이후를 적으세요.")
        self.shift = options["date"] - CSV_DATE
        if options["reset"]:
            self.confirm_reset(options)
        with transaction.atomic():
            if options["reset"]:
                self.reset(options["delete_public"])
            elif Request.objects.filter(request_id__in=["1041", "1042", "1043"]).exists():
                raise CommandError("이미 시연 자료가 있습니다. 처음부터 다시 넣으려면 --reset을 붙이세요.")
            self.seed()
            if options["add_ons"]:
                self.seed_add_ons()
            if options["showcase"]:
                self.seed_showcase()
        self.stdout.write(f"시연일 {options['date']}. 화주 shipper, 기사 d1 d3 a b c d e f 계정을 만들었습니다.")
        if options["add_ons"]:
            self.stdout.write("혼적 시연: 기사 g, 추가 요청의 화주 shipper2 계정을 만들었습니다.")
        if options["showcase"]:
            self.stdout.write("진행 단계별 자료: 요청 1031~1039, 기사 j k l m n 계정을 만들었습니다.")
        if options["date"] <= timezone.localdate():
            self.stdout.write(self.style.WARNING("시연일이 오늘이거나 지났습니다. 지난 상차 시각의 콜은 수락할 수 없습니다."))

    def stored(self):
        """초기화하면 비울 테이블마다 (전체, 실제 자료, 공공 자료) 건수."""
        with connection.cursor() as cursor:
            # 코드표와 혼적 규칙은 마이그레이션이 채우므로 남긴다.
            cursor.execute(
                "SELECT t.tablename, EXISTS (SELECT FROM information_schema.columns c WHERE c.table_schema='freight'"
                " AND c.table_name=t.tablename AND c.column_name='data_mode') FROM pg_tables t"
                " WHERE t.schemaname='freight' AND t.tablename NOT IN"
                " ('cargo_categories','cargo_compatibility','body_types','tonnage_classes','regions') ORDER BY 1"
            )
            parts = []
            for table, marked in cursor.fetchall():
                kinds = [f"count(*) FILTER (WHERE data_mode='{mode}')" if marked else "0" for mode in ("REAL", "PUBLIC")]
                parts.append(f"SELECT '{table}', count(*), {', '.join(kinds)} FROM freight.\"{table}\"")
            cursor.execute(" UNION ALL ".join(parts))
            return {table: counts for table, *counts in cursor.fetchall()}

    def check_reset(self, stored, delete_public):
        """시연 자료가 아닌 것이 섞여 있으면 하나도 지우지 않는다."""
        if real := [f"{table} {n}건" for table, (_, n, _) in stored.items() if n]:
            raise CommandError(f"실제 데이터가 있어 지우지 않았습니다: {', '.join(real)}")
        public = [f"{table} {n}건" for table, (_, _, n) in stored.items() if n]
        if public and not delete_public:
            raise CommandError(
                f"공공 자료가 있어 지우지 않았습니다: {', '.join(public)}. "
                "지우고 APC를 다시 적재하려면 --delete-public을 붙이세요."
            )

    def confirm_reset(self, options):
        stored = self.stored()
        self.check_reset(stored, options["delete_public"])
        if options["verbosity"] == 0:
            return
        filled = [f"  {table} {total}건" for table, (total, *_) in stored.items() if total]
        database = connection.settings_dict
        self.stdout.write(f"DB {database['NAME']} ({database['HOST'] or '로컬'}), 사진 폴더 {settings.MEDIA_ROOT}")
        self.stdout.write("\n".join(["지울 자료:", *filled, f"  로그인 계정 {len(self.accounts())}개"] if filled else ["지울 자료가 없습니다."]))
        # 터미널에서 사람이 실행할 때만 묻는다. 시험과 스크립트는 멈추지 않는다.
        if filled and not options["no_input"] and sys.stdin.isatty():
            if input("모두 지우고 다시 넣을까요? 되돌릴 수 없습니다. [y/N] ").strip().lower() != "y":
                raise CommandError("취소했습니다. 지운 자료는 없습니다.")

    @staticmethod
    def accounts():
        found = [
            *Shipper.objects.exclude(account_id=None).values_list("account_id", flat=True),
            *Driver.objects.exclude(account_id=None).values_list("account_id", flat=True),
        ]
        return [int(a) for a in found if a.isdigit()]

    def reset(self, delete_public):
        stored = self.stored()
        self.check_reset(stored, delete_public)  # 확인을 기다리는 사이에 들어온 자료
        accounts = self.accounts()
        photos = list(DeliveryProof.objects.values_list("file_path", flat=True))
        with connection.cursor() as cursor:
            cursor.execute("TRUNCATE " + ",".join(f'freight."{table}"' for table in stored))
        User.objects.filter(pk__in=accounts).delete()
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
                region_id=row["region_code"],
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
            availability = Availability.objects.create(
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
            # 도착지를 선호하는 시연 기사는 그 거점의 지역을, 아닌 기사는 상·하차지가 아닌 서울을 선호 지역으로 고른 것으로 본다.
            # 비워 두면 선호 점수가 5점이 되고, 그 시간대 전체가 모델 대신 점수식으로 계산된다.
            if availability.prefers_destination is not None:
                region = Hub.objects.get(pk=row["destination"]).region_id if availability.prefers_destination else SEOUL
                DriverPreferredRegion.objects.create(driver=driver, region_id=region)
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

    def seed_add_ons(self, *, vehicle_type="DRY"):
        """확정된 주문 3건의 운행을 실제 수락과 같은 함수로 만들고, 함께 실을 수 있는지 볼 요청 5건을 넣는다."""
        for key, (name, region) in ADD_ON_HUBS.items():
            Hub.objects.create(
                hub_id=key, hub_type="WAREHOUSE", name=f"{name} 가상 거점", address=f"{name} (가상)", area=name,
                region_id=region, data_mode="DEMO",
            )  # fmt: skip
        driver = Driver.objects.create(
            driver_id="G", display_name="기사 G", account_id=self.user("g"),
            accepting_calls=True, approval_status="APPROVED", data_mode="DEMO",
        )  # fmt: skip
        vehicle = Vehicle.objects.create(
            vehicle_id="V-G", plate_no="시연09가0009", vehicle_type=vehicle_type, capacity_kg=5000, capacity_volume_m3=30,
            body_type_id="BOX" if vehicle_type == "COLD" else "WING", tonnage_class_id="T5",
            cargo_bay_length_m=7, cargo_bay_width_m="2.3", cargo_bay_height_m="2.3",
            door_width_m="2.2", door_height_m="2.1",
        )  # fmt: skip
        Availability.objects.create(
            availability_id="AV-G", driver=driver, vehicle=vehicle, origin_hub_id="SE", destination_hub_id="BS",
            available_from=self.clock("07:00"), available_to=self.clock("18:00"),
            deadhead_km=5, approach_min=10, data_mode="DEMO",
        )  # fmt: skip
        DriverPreferredRegion.objects.create(driver=driver, region_id="26000")
        first, *others = ADD_ON_ORDERS
        shipper = Shipper.objects.get(pk="S1")
        self.add_on_request(shipper, *first, vehicle_type=vehicle_type)
        assignment, _ = services.accept_call(first[0], driver, legs=ADD_ON_LEGS)
        for row in others:
            self.add_on_request(shipper, *row, vehicle_type=vehicle_type)
            add_ons.find(assignment.trip_id, driver)
            offer = Offer.objects.get(request_id=row[0], response="PENDING")
            add_ons.respond(driver, offer.offer_id, "ACCEPTED")
        other = Shipper.objects.create(shipper_id="S2", display_name="시연 화주 2", account_id=self.user("shipper2"))
        for row in ADD_ON_REQUESTS:
            self.add_on_request(other, *row, vehicle_type=vehicle_type)

    def clock(self, text):
        return self.at(f"{CSV_DATE}T{text}:00+09:00")

    def add_on_request(self, shipper, key, origin, destination, kg, start, latest, deadline, fare, category, *, vehicle_type="DRY"):
        hubs = ["SE", *(hub for hub, _, _ in ADD_ON_LEGS)]
        between = ADD_ON_LEGS[hubs.index(origin) : hubs.index(destination)]
        if not between:  # 반대 방향
            between = ADD_ON_LEGS[hubs.index(destination) : hubs.index(origin)]
        cargo = {"cargo_category": "화학제품" if category == "CHEMICAL" else "식품", "weight_kg": kg}
        boxes = kg // 100
        request = Request.objects.create(request_id=key, shipper=shipper, data_mode="DEMO")
        RequestRevision.objects.create(
            request=request, revision=1, origin_hub_id=origin, destination_hub_id=destination, required_type=vehicle_type,
            volume_m3=boxes / 2, preferred_at=self.clock(start), selected_pickup_at=self.clock(start),
            latest_at=self.clock(latest), delivery_deadline_at=self.clock(deadline), step_min=30,
            load_min=15, unload_min=15, drive_min=sum(m for _, _, m in between), route_km=sum(km for _, km, _ in between),
            fare_krw=fare, time_source="DEMO", dispatch_mode="DIRECT", allow_consolidation=True, **cargo,
        )  # fmt: skip
        CargoItem.objects.create(
            cargo_item_id=services.new_id("cargo"), request=request, revision=1, category_id=category,
            # 0.5㎥ 단품 부피는 유지한다. 기존 1×1×0.5m 박스는 최초 20개를 바닥에 놓을 수 없었다.
            # 시연용 포장 단위는 0.5×0.5×2m로 두어 5톤 차량에서 50개도 비적층 배치가 가능하다.
            quantity=boxes, volume_m3=boxes / 2, length_m="0.5", width_m="0.5", height_m=2, **cargo,
        )  # fmt: skip

    def seed_showcase(self):
        """화주 목록의 상태가 고루 보이게 요청을 실제 수락·서명·하차와 같은 함수로 진행시킨다."""
        drivers = {"D": Driver.objects.get(pk="D")}
        for number, (key, origin, destination, kind, kg, volume, body, tonnage, bay) in enumerate(SHOWCASE_DRIVERS, 21):
            driver = drivers[key] = Driver.objects.create(
                driver_id=key, display_name=f"기사 {key}", account_id=self.user(key.lower()),
                accepting_calls=True, approval_status="APPROVED", data_mode="DEMO",
            )  # fmt: skip
            vehicle = Vehicle.objects.create(
                vehicle_id=f"V-{key}", plate_no=f"시연{number}가{number:04d}", vehicle_type=kind, capacity_kg=kg,
                capacity_volume_m3=volume, body_type_id=body, tonnage_class_id=tonnage,
                cargo_bay_length_m=bay[0], cargo_bay_width_m=bay[1], cargo_bay_height_m=bay[2],
            )  # fmt: skip
            Availability.objects.create(
                availability_id=f"AV-{key}", driver=driver, vehicle=vehicle, origin_hub_id=origin,
                destination_hub_id=destination, available_from=self.clock("06:00"), available_to=self.clock("20:00"),
                deadhead_km=5, approach_min=12, data_mode="DEMO",
            )  # fmt: skip
            region = Hub.objects.get(pk=destination).region_id
            DriverPreferredRegion.objects.create(driver=driver, region_id=region)
        shipper = Shipper.objects.get(pk="S1")
        for row in SHOWCASE_REQUESTS:
            self.showcase_request(shipper, *row)
        Request.objects.update(**RECEIVER)

        def pay(assignment):
            total = payments.summary(assignment, "SHIPPER")["shipper"]["total_krw"]
            payments.pay(assignment, f"showcase-{assignment.request_id}", total, "APPROVE")

        # 정산까지 마침, 비용을 반려하고 결제가 남음, 승인할 비용이 남음
        done = self.drive("1031", drivers["J"], "COMPLETED")
        self.cost(shipper, done, "대기료", 20000, "상차지에서 1시간 대기", "APPROVED")
        pay(done)
        done = self.drive("1032", drivers["D"], "COMPLETED")
        self.cost(shipper, done, "통행료", 13900, "고속도로 통행료", "REJECTED", "영수증을 함께 올려 주세요.")
        self.cost(shipper, self.drive("1033", drivers["K"], "COMPLETED"), "수작업비", 30000, "지게차가 없어 손으로 내림")
        # 번호를 받지 못해 화주의 승인을 기다림
        waiting = self.drive("1034", drivers["M"], "IN_TRANSIT")
        receipts.arrive(waiting)
        waiting.refresh_from_db()
        proofs.add_proof(waiting, self.photo())
        receipts.ask_shipper(waiting, "받는 사람이 없음. 창고 입구에 내려 두었습니다")
        # 운송 중. 지도에 가상 위치가 보인다
        moving = self.drive("1035", drivers["L"], "IN_TRANSIT")
        lat, lon = PATHS["YI", "HS"][len(PATHS["YI", "HS"]) // 2]
        services.record_location(moving, lat, lon, simulated=True)
        # 기사만 서명함
        self.sign(services.accept_call("1036", drivers["N"])[0], "DRIVER")
        services.cancel_request("1037", shipper)

    def showcase_request(self, shipper, key, origin, destination, kind, name, category, kg, start, fare):
        km, minutes = LANES[origin, destination]
        request = Request.objects.create(request_id=key, shipper=shipper, data_mode="DEMO")
        places = {}
        if key == "1038":  # 주소로 등록한 요청. 카카오를 부르지 않게 미리 확인한 값을 쓴다.
            km, minutes = 60.1, 58
            for side, hub in (("origin", origin), ("destination", destination)):
                hub = Hub.objects.get(pk=hub)
                places |= {f"{side}_address": hub.address, f"{side}_lat": hub.lat, f"{side}_lon": hub.lon}
        at = self.clock(start)
        cargo = {"cargo_category": name, "weight_kg": kg}
        RequestRevision.objects.create(
            request=request, revision=1, origin_hub_id=origin, destination_hub_id=destination, required_type=kind,
            preferred_at=at, latest_at=at, selected_pickup_at=at, step_min=30, load_min=15, unload_min=15,
            drive_min=minutes, route_km=km, fare_krw=fare, time_source="DEMO", dispatch_mode="DIRECT", **cargo, **places,
        )  # fmt: skip
        CargoItem.objects.create(
            cargo_item_id=services.new_id("cargo"), request=request, revision=1, category_id=category, quantity=1, **cargo
        )

    def sign(self, assignment, *roles):
        contract = Contract.objects.exclude(status="SUPERSEDED").get(assignment=assignment)
        accounts = {"DRIVER": assignment.driver.account_id, "SHIPPER": assignment.request.shipper.account_id}
        for role in roles:
            services.sign_contract(assignment, role, accounts[role], contract.content_sha256)

    def drive(self, key, driver, until):
        assignment, _ = services.accept_call(key, driver)
        self.sign(assignment, "DRIVER", "SHIPPER")
        for status in ("LOADED", "IN_TRANSIT"):
            services.change_status(assignment, status)
        if until == "COMPLETED":
            receipts.arrive(assignment)
            body = DemoMessage.objects.filter(request_id=key).latest("sent_at").body
            receipts.verify(assignment, "".join(re.search(r"인수 번호 (\d{3}) (\d{3})", body).groups()))
        assignment.refresh_from_db()
        return assignment

    def cost(self, shipper, assignment, name, krw, reason, status=None, reject_reason=None):
        item, _ = fare_items.add(assignment, assignment.driver.account_id, item_type=name, amount_krw=krw, reason=reason)
        if status:
            fare_items.decide(shipper, item.pk, status, reject_reason)

    @staticmethod
    def photo():
        """내린 화물을 그린 그림. 실제 사진은 쓰지 않는다."""
        image = Image.new("RGB", (960, 640), "#c7d0cc")
        draw = ImageDraw.Draw(image)
        draw.rectangle((0, 470, 960, 640), fill="#8d9893")
        for left, top in ((180, 330), (350, 330), (520, 330), (265, 180), (435, 180)):
            draw.rectangle((left, top, left + 160, top + 145), fill="#b98f55", outline="#5e4a28", width=5)
            draw.line((left + 80, top, left + 80, top + 145), fill="#e6cf9f", width=12)
        file = io.BytesIO()
        image.save(file, "JPEG", quality=88)
        return ContentFile(file.getvalue(), "demo.jpg")
