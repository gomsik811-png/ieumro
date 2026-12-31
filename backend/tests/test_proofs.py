"""인수증 사진: 하차 완료 뒤 기사만 올리고, 배차 당사자만 본다."""

import io
from pathlib import Path

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from PIL import Image

from dispatch import proofs as proofs_module

from .test_api import login_as, signup
from .test_dispatch import ACCEPT, confirm_receipt, race


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path)
    return tmp_path


def photo(fmt="JPEG", size=(80, 40), color=(200, 30, 30), **save):
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, fmt, **save)
    return SimpleUploadedFile(f"receipt.{fmt.lower()}", out.getvalue())


def send(client, url, image=None, **extra):
    return client.post(url, {"image": image or photo(), **extra}, format="multipart")


def files(folder):
    return [p for p in Path(folder).rglob("*") if p.is_file()]


@pytest.fixture
def delivered(login):
    d3, shipper = login("d3"), login("shipper")
    base = f"/api/assignments/{d3.post(ACCEPT).data['assignment_id']}"
    sha = {"content_sha256": d3.get(f"{base}/contract/").data["content_sha256"]}
    for client in (d3, shipper):
        client.post(f"{base}/contract/sign/", sha)
    for status in ("LOADED", "IN_TRANSIT", "COMPLETED"):
        if status == "COMPLETED":
            confirm_receipt(base)
        d3.post(f"{base}/status/", {"status": status})
    return d3, shipper, base


def test_driver_uploads_and_both_parties_see_it(delivered):
    d3, shipper, base = delivered
    assert shipper.get(f"{base}/").data["proofs"] == []
    created = send(d3, f"{base}/proofs/")
    assert created.status_code == 201, created.data
    assert set(created.data) == {"proof_id", "url", "registered_at"}
    for client in (d3, shipper):
        assert client.get(f"{base}/").data["proofs"] == [created.data]
        response = client.get(created.data["url"], HTTP_ACCEPT="image/*")
        assert (response.status_code, response["Content-Type"]) == (200, "image/jpeg")
        assert response["Cache-Control"] == "private, no-store"
        assert Image.open(io.BytesIO(b"".join(response.streaming_content))).size == (80, 40)


def test_other_people_cannot_see_or_upload(delivered, login):
    d3, shipper, base = delivered
    url = send(d3, f"{base}/proofs/").data["url"]
    signup("SHIPPER", "other")
    for client in (login("d1"), login_as("other")):
        assert client.get(url).status_code == 404
    assert send(login("d1"), f"{base}/proofs/").status_code == 404
    assert send(shipper, f"{base}/proofs/").status_code == 403
    d3.credentials()
    assert d3.get(url).status_code == 401


def test_only_after_unloading(login, media):
    d3 = login("d3")
    base = f"/api/assignments/{d3.post(ACCEPT).data['assignment_id']}"
    response = send(d3, f"{base}/proofs/")
    assert (response.status_code, response.data["code"]) == (409, "NOT_ARRIVED")
    assert files(media) == []


def test_location_is_removed_and_rotation_is_applied(delivered, media):
    d3, _, base = delivered
    exif = Image.Exif()
    exif[0x0112] = 6  # 휴대폰을 세로로 들고 찍은 사진
    exif.get_ifd(0x8825)[1] = "N"
    assert send(d3, f"{base}/proofs/", photo(exif=exif)).status_code == 201
    saved = Image.open(files(media)[0])
    assert saved.size == (40, 80)
    assert not saved.getexif() and not saved.getexif().get_ifd(0x8825)


def test_png_is_accepted_and_large_photo_is_reduced(delivered, media):
    d3, _, base = delivered
    assert send(d3, f"{base}/proofs/", photo("PNG", (6000, 1000))).status_code == 201
    assert Image.open(files(media)[0]).size == (3000, 500)


@pytest.mark.parametrize(
    "name, content", [("a.jpg", b"<html>not a photo</html>"), ("a.svg", b"<svg/>"), ("cut.jpg", None), ("a.gif", "GIF")]
)
def test_other_files_are_refused(delivered, media, name, content):
    d3, _, base = delivered
    if content is None:
        content = photo(size=(300, 300)).read()[:400]
    elif content == "GIF":
        content = photo("GIF").read()
    response = send(d3, f"{base}/proofs/", SimpleUploadedFile(name, content))
    assert (response.status_code, response.data["code"]) == (400, "INVALID_IMAGE")
    assert files(media) == []


def test_limits(delivered, monkeypatch):
    d3, _, base = delivered
    monkeypatch.setattr(proofs_module, "MAX_BYTES", 10)
    assert send(d3, f"{base}/proofs/").data["code"] == "FILE_TOO_LARGE"
    monkeypatch.undo()
    monkeypatch.setattr(proofs_module, "MAX_PIXELS", 100)
    assert send(d3, f"{base}/proofs/").data["code"] == "FILE_TOO_LARGE"
    monkeypatch.undo()
    monkeypatch.setattr(proofs_module, "MAX_PER_ASSIGNMENT", 1)
    assert send(d3, f"{base}/proofs/", submission_id="1").status_code == 201
    assert send(d3, f"{base}/proofs/").data["code"] == "TOO_MANY_PROOFS"
    assert send(d3, f"{base}/proofs/", submission_id="1").status_code == 200
    assert d3.post(f"{base}/proofs/", {}, format="multipart").data["code"] == "INVALID_INPUT"


@pytest.mark.parametrize("attempt", range(3))
def test_sending_twice_at_once_saves_one_photo(delivered, media, attempt):
    d3, _, base = delivered

    class Submit:
        def post(self, url):
            return send(d3, url, submission_id="photo-1")

    results = race([(Submit(), f"{base}/proofs/"), (Submit(), f"{base}/proofs/")])
    assert sorted(r.status_code for r in results) == [200, 201]
    assert results[0].data == results[1].data
    assert len(files(media)) == 1


def test_demo_reset_removes_photos(delivered, media, demo):
    d3, _, base = delivered
    send(d3, f"{base}/proofs/")
    assert len(files(media)) == 1
    call_command("seed_demo", reset=True, date=demo, verbosity=0)
    assert files(media) == []
