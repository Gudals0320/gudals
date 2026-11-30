"""그림 파일(PNG·JPG·TIFF·WebP·BMP·GIF) → 쪽마다 그림 하나인 PDF → MinerU(standard, VLM).

MinerU에 그림을 바로 넣은 결과와 PDF로 감싸 넣은 결과가 블록·좌표까지 같아서(2026-11-30, ResNet 1쪽 150dpi),
PDF로 감싸 PDF 경로를 그대로 탄다. 그래서 결과 화면의 원문(쪽 ⇆ 블록, bbox)과 재처리도 그대로 된다.
여러 쪽 TIFF는 쪽마다 한 쪽. WebP는 MuPDF가 못 읽어 Pillow가 있으면 PNG로 바꿔 넣는다.
"""
from __future__ import annotations

import io
from pathlib import Path

from ..core.document import Document
from ..core.registry import register
from ..errors import UnsupportedInput
from .mineru_pdf import from_structured, load_structured

IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp", ".bmp", ".gif")
MAX_PAGES = 500


def _pillow_png_frames(path: Path) -> list[bytes]:
    try:
        from PIL import Image, ImageSequence
    except ImportError:
        raise UnsupportedInput(f"이 그림 형식은 Pillow가 있어야 읽는다(pip install pillow): {path.name}",
                               input=str(path)) from None
    frames = []
    try:
        im = Image.open(path)
    except Exception:  # noqa: BLE001
        raise UnsupportedInput(f"그림을 읽을 수 없다(깨졌거나 그림이 아님): {path.name}", input=str(path)) from None
    with im:
        for fr in ImageSequence.Iterator(im):
            buf = io.BytesIO()
            fr.convert("RGB").save(buf, "PNG")
            frames.append(buf.getvalue())
            if len(frames) >= MAX_PAGES:
                break
    return frames


def to_pdf(path: Path, dest: Path) -> tuple[Path, int]:
    """그림 → PDF(쪽마다 그림 하나, 그림 크기 그대로). (PDF 경로, 쪽 수)."""
    import pymupdf

    path = Path(path)
    out = pymupdf.open()
    try:
        try:
            with pymupdf.open(path) as img:
                if img.is_pdf:
                    raise UnsupportedInput(f"그림이 아니라 PDF다: {path.name}", input=str(path))
                if img.page_count > MAX_PAGES:
                    raise UnsupportedInput(f"쪽이 너무 많은 그림이다({img.page_count}쪽): {path.name}", input=str(path))
                with pymupdf.open("pdf", img.convert_to_pdf()) as pdf:
                    out.insert_pdf(pdf)
        except UnsupportedInput:
            raise
        except Exception:  # noqa: BLE001  MuPDF가 못 읽는 형식(WebP 등)
            for data in _pillow_png_frames(path):
                with pymupdf.open("png", data) as img, pymupdf.open("pdf", img.convert_to_pdf()) as pdf:
                    out.insert_pdf(pdf)
        if out.page_count < 1:
            raise UnsupportedInput(f"그림을 읽을 수 없다: {path.name}", input=str(path))
        dest.parent.mkdir(parents=True, exist_ok=True)
        out.save(dest, garbage=3, deflate=True)
        return dest, out.page_count
    finally:
        out.close()


@register("importer", label="그림(MinerU)", kinds=("image",), extensions=list(IMAGE_EXTS), tools=[],
          requires=["mineru"],
          description="스캔·사진·화면 갈무리 그림을 PDF로 감싸 MinerU(standard, OCR/VLM)로 읽는다. 여러 쪽 TIFF는 쪽마다",
          when="Use for page images (scans, photos, screenshots); uses the GPU via MinerU, one page per image frame.")
class ImageInput:
    """그림 → PDF(prepare) → MinerU zip → Document(load)."""

    name = "image"
    kinds = ("image",)

    def prepare(self, path: Path, dest: Path) -> tuple[Path, int]:
        return to_pdf(Path(path), Path(dest))

    def load(self, zip_path: Path, *, pdf: Path | None = None, source: Path | None = None, input: str | None = None,
             structured: dict | None = None) -> Document:
        sc = structured if structured is not None else load_structured(zip_path)
        doc = from_structured(sc, zip_path=zip_path, pdf=pdf, input=input)
        doc.meta.extra.update(input_kind="image", source_file=str(source) if source else None)
        return doc
