"""인수증 사진. 이름과 서명이 찍힐 수 있어 공개 주소로 내보내지 않고 배차 당사자에게만 보여 준다."""

import hashlib
import io

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import FileSystemStorage
from django.db import transaction
from PIL import Image, ImageOps

from .errors import Conflict
from .models import Assignment, DeliveryProof
from .services import new_id

MAX_BYTES = 10 * 1024 * 1024
MAX_PIXELS = 60_000_000
MAX_SIDE = 3000
MAX_PER_ASSIGNMENT = 10


def storage():
    return FileSystemStorage(location=settings.MEDIA_ROOT)


def clean_image(upload):
    """사진인지 내용으로 확인하고 JPEG로 다시 저장한다. 이때 촬영 위치 같은 부가 정보가 지워진다."""
    if upload.size > MAX_BYTES:
        raise Conflict("FILE_TOO_LARGE", "사진은 10MB까지 올릴 수 있습니다.", status=400)
    bad = Conflict("INVALID_IMAGE", "JPG나 PNG 사진만 올릴 수 있습니다.", status=400)
    try:
        image = Image.open(upload, formats=["JPEG", "PNG"])
        if image.width * image.height > MAX_PIXELS:
            raise Conflict("FILE_TOO_LARGE", "사진의 가로세로 크기가 너무 큽니다.", status=400)
        image = ImageOps.exif_transpose(image).convert("RGB")
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        raise bad from exc
    image.thumbnail((MAX_SIDE, MAX_SIDE))
    clean = Image.new("RGB", image.size)
    clean.paste(image)
    out = io.BytesIO()
    clean.save(out, "JPEG", quality=88)
    return ContentFile(out.getvalue())


def add_proof(assignment, upload, submission_id=None):
    """(인수증, 새로 저장했는지)를 돌려준다. submission_id가 같으면 처음 올린 사진을 돌려준다."""
    if submission_id:
        key = f"{assignment.assignment_id}\n{submission_id}".encode()
        proof_id = f"proof-{hashlib.sha256(key).hexdigest()[:32]}"
        if done := DeliveryProof.objects.filter(pk=proof_id).first():
            return done, False
    else:
        proof_id = new_id("proof")
    content = clean_image(upload)
    files, name = storage(), None
    try:
        with transaction.atomic():
            # 같은 배차의 사진은 차례로 저장한다.
            Assignment.objects.select_for_update().get(pk=assignment.pk)
            if done := DeliveryProof.objects.filter(pk=proof_id).first():
                return done, False
            if assignment.arrived_at is None and assignment.request.status != "COMPLETED":
                raise Conflict("NOT_ARRIVED", "하차지에 도착한 뒤 사진을 올려 주세요.")
            if DeliveryProof.objects.filter(assignment=assignment).count() >= MAX_PER_ASSIGNMENT:
                raise Conflict("TOO_MANY_PROOFS", f"인수증은 배차마다 {MAX_PER_ASSIGNMENT}장까지 올릴 수 있습니다.")
            name = files.save(f"proofs/{proof_id}.jpg", content)
            return DeliveryProof.objects.create(proof_id=proof_id, assignment=assignment, file_path=name), True
    except BaseException:
        if name:
            files.delete(name)
        raise
