import json
import zipfile

import pytest


def block(t, content="", **kw):
    return {"type": t, "content": content, "bbox": kw.pop("bbox", [0.1, 0.5, 0.9, 0.6]), **kw}


def make_zip(path, sc, images=None):
    """작은 합성 MinerU 결과 zip."""
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("structured_content.json", json.dumps(sc))
        for name, data in (images or {}).items():
            zf.writestr(name, data)
    return path


@pytest.fixture
def sc_small():
    return {
        "metadata": {"producer": {"name": "mineru", "version": "9.9"}, "document": {"authors": ["A. Author"]}},
        "extensions": {"mineru": {"tier": "standard", "parse_mode": "txt"},
                       "docvortex_layout": {"pages": [{"page_idx": 0, "width_pt": 600, "height_pt": 800},
                                                      {"page_idx": 1, "width_pt": 600, "height_pt": 800}]}},
        "pages": [
            {"page_idx": 0, "blocks": [
                block("doc_title", "A Small Paper", level=1),
                block("text", "Intro text that goes on to the next pa-"),
                block("page_number", "1"),
            ]},
            {"page_idx": 1, "blocks": [
                block("text", "ge and ends here.", continues_prev=True),
                block("image", "", image_source="images/fig1.jpg", bbox=[0.1, 0.1, 0.9, 0.3],
                      captions=[{"content": "Figure 1: A figure.", "bbox": [0.1, 0.32, 0.9, 0.35]}]),
                block("paragraph_title", "References", level=2),
                block("ref_text", "[1] B. Author. A book."),
            ]},
        ],
    }
