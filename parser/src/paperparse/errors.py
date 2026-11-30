"""오류 종류. 모든 오류에 바뀌지 않는 기계용 code가 있다(CLI·앱·에이전트가 code로 갈래를 탄다)."""
from __future__ import annotations

from typing import Any


class PaperparseError(Exception):
    """paperparse 오류의 바탕. code는 바뀌지 않는 식별자, message는 사람이 읽는 글, detail은 JSON으로 옮길 수 있는 덧붙임."""

    code = "error"

    def __init__(self, message: str = "", *, code: str | None = None, **detail: Any):
        super().__init__(message)
        if code:
            self.code = code
        self.message = message
        self.detail = detail

    def to_dict(self) -> dict:
        out = {"code": self.code, "message": self.message}
        if self.detail:
            out["detail"] = {k: (str(v) if not isinstance(v, (str, int, float, bool, type(None), list, dict)) else v)
                             for k, v in self.detail.items()}
        return out


class InputNotFound(PaperparseError):
    code = "input_not_found"


class UnsupportedInput(PaperparseError):
    code = "unsupported_input"


class InvalidOption(PaperparseError):
    code = "invalid_option"


class UnknownComponent(PaperparseError):
    """등록되지 않은 입력기·처리기·출력기 이름."""

    code = "unknown_component"


class MinerUFailed(PaperparseError):
    code = "mineru_failed"


class MinerUOutputInvalid(PaperparseError):
    """MinerU zip이 없거나 structured_content.json이 없다."""

    code = "mineru_output_invalid"


class ArxivUnavailable(PaperparseError):
    code = "arxiv_unavailable"


class ConversionError(PaperparseError):
    """arXiv HTML(LaTeXML) 변환 실패."""

    code = "arxiv_conversion_failed"


class LatexConversionFailed(ConversionError):
    """LaTeX 원본(arXiv e-print, 로컬 .tex) 변환 실패."""

    code = "latex_conversion_failed"


class PandocMissing(ConversionError):
    code = "pandoc_missing"


class SchemaError(PaperparseError):
    """document.json의 스키마 버전을 읽을 수 없다."""

    code = "schema_unsupported"


ERROR_CODES = sorted({c.code for c in (PaperparseError, InputNotFound, UnsupportedInput, InvalidOption, UnknownComponent,
                                        MinerUFailed, MinerUOutputInvalid, ArxivUnavailable, ConversionError, PandocMissing,
                                        LatexConversionFailed,
                                        SchemaError)} | {"internal_error"})
