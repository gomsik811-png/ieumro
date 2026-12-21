"""원본 없이 돌리는 전처리 시험과 선택적 원본 대조."""

import io
import os
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import preprocess_apc as apc

DOCS = Path(__file__).resolve().parents[1] / "docs"
ORIGINAL = os.environ.get("APC_ORIGINAL")
SAMPLE = """유통센터명,소재지도로명주소,소재지지번주소,위도,경도,주요품목명,설립연도,전화번호,관리기관명,데이터기준일자,제공기관코드,제공기관명
 가  센터 , 진북특별자치도  가길 1 ,다른 주소,33.1234565,132.0000,배  사과,,비공개,기관,2026-01-01,,
나,  ,진북특별자치도 가길 1,35,,,,비공개,기관,,,
다,경기 나길 2,,39,124,"배, 감",,비공개,기관,2026-02-01,,
라,강원측별자치도 다길 3,,,,감,,비공개,기관,,,
"""


def examples():
    return apc.screen(io.StringIO(SAMPLE))


class ScreeningTest(unittest.TestCase):
    def test_fields_and_flags(self):
        a, b, c, d = examples()
        self.assertEqual(a.raw_name, " 가  센터 ")
        self.assertEqual(a.raw_address, " 진북특별자치도  가길 1 ")
        self.assertEqual(a.public["name"], "가 센터")
        self.assertEqual(a.public["items"], "배  사과")
        self.assertEqual(a.public["address_type"], "ROAD")
        self.assertEqual(a.public["address"], b.public["address"])
        self.assertEqual(b.public["address_type"], "LOT")
        self.assertEqual([r.public["qa"] for r in (a, b, c, d)], [
            "SHARED_ADDRESS|CHECK_REGION", "NO_COORD|SHARED_ADDRESS|CHECK_REGION",
            "PREVIEW", "NO_COORD|CHECK_REGION"])
        self.assertEqual(c.public["source_row"], "APC-003")
        self.assertNotIn("비공개", repr(a))
        self.assertEqual(tuple(a.public), apc.FIELDS)

    def test_range_report(self):
        warnings = io.StringIO()
        with redirect_stderr(warnings):
            apc.screen(io.StringIO(SAMPLE.replace("39,124", "39.1,123")))
        self.assertEqual(warnings.getvalue().count("APC-003"), 2)
        self.assertEqual(len(warnings.getvalue().splitlines()), 2)

    def test_wrong_digest(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "가상.csv"
            path.write_bytes(SAMPLE.encode("cp949"))
            with self.assertRaisesRegex(ValueError, "SHA-256 불일치"):
                apc.read_original(path)

    def test_comparison(self):
        with TemporaryDirectory() as folder:
            output = Path(folder) / "결과.csv"
            archive = Path(folder) / "기준.zip"
            rows = examples()
            apc.write_csv(rows, output)
            with ZipFile(archive, "w") as zipped:
                zipped.write(output, "apc_screened.csv")
            self.assertNotIn("비공개", output.read_text(encoding="utf-8-sig"))
            self.assertEqual(apc.compare(output, archive), 0)
            rows[0].public["lon"] = "132"
            apc.write_csv(rows[:-1], output)
            with redirect_stderr(io.StringIO()):
                self.assertEqual(apc.compare(output, archive), 11)

    @unittest.skipUnless(ORIGINAL, "APC_ORIGINAL 미지정")
    def test_original(self):
        records = apc.read_original(Path(ORIGINAL))
        self.assertEqual(apc.summary(records), {
            "전체": 363, "좌표 있음": 274, "NO_COORD": 89, "SHARED_ADDRESS": 62,
            "좌표 누락·주소 공유 중복": 24, "CHECK_REGION": 2, "PREVIEW": 234,
        })
        with TemporaryDirectory() as folder:
            output = Path(folder) / "결과.csv"
            apc.write_csv(records, output)
            self.assertEqual(apc.compare(output, DOCS / "화물매칭_시연자료.zip"), 0)


if __name__ == "__main__":
    unittest.main()
