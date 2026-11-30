"""출력기 시험용 작은 합성 Document."""
import struct
import zlib

from paperparse.core.document import Asset, Block, Document, Meta, Reference, Span


def tiny_png() -> bytes:
    """1×1 흰 PNG."""
    def chunk(t, data):
        return struct.pack(">I", len(data)) + t + data + struct.pack(">I", zlib.crc32(t + data) & 0xFFFFFFFF)

    raw = b"\x00\xff\xff\xff"
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


SPAN_TABLE = ("<table><tr><td colspan=\"2\">Group A</td><td rowspan=\"2\">Err<sup>2</sup></td></tr>"
              "<tr><td>x</td><td>$\\alpha$</td></tr><tr><td>1 &amp; 2</td><td>50%</td><td>#3</td></tr></table>")


def sample_doc() -> Document:
    doc = Document(meta=Meta(title="A Test Paper", route="mineru", input="t.pdf", pages=2))
    doc.assets.append(Asset("images/fig 1.png", "image", media_type="image/png", data=tiny_png()))
    add = doc.add
    add(Block("title", "A Test Paper", level=1, page=1, bbox=[0.1, 0.05, 0.9, 0.1]))
    add(Block("header", "Running head", page=1))
    add(Block("heading", "1. Intro & Scope", level=2, page=1))
    add(Block("paragraph", "Costs 50% & $5 for #1 item_a ~ ^ \\ {x} with **bold**, *it*, H<sub>2</sub>O, "
                           "x<sup>2</sup> and [a link](http://example.com/a_b?x=1&y=2#frag)[^1].",
              page=1, bbox=[0.1, 0.2, 0.9, 0.3]))
    add(Block("paragraph", "한글 문단과 수식 $x_{한}$이 섞인다.", page=1, bbox=[0.1, 0.3, 0.9, 0.35]))
    add(Block("equation", "E = mc^2 \\tag{3}", page=1, bbox=[0.3, 0.4, 0.7, 0.45]))
    add(Block("paragraph", "Items:\n1.  first $a$\n2.  second\n    - nested", page=1))
    t = add(Block("table", SPAN_TABLE, page=2, bbox=[0.1, 0.1, 0.9, 0.3]))
    add(Block("caption", "Table 1: Spans.", page=2, parent=t.id, extra={"position": "above"}), doc.blocks.index(t))
    f = add(Block("figure", "images/fig 1.png", page=2, bbox=[0.2, 0.4, 0.8, 0.6]))
    add(Block("caption", "Figure 1: A tiny figure.", page=2, parent=f.id, extra={"position": "below"}))
    add(Block("paragraph", "Long paragraph spans pages.", page=1,
              spans=[Span(1, [0.1, 0.8, 0.9, 0.9], "Long paragraph"), Span(2, [0.1, 0.7, 0.9, 0.75], "spans pages.")]))
    add(Block("footnote", "<sup>2</sup>A MinerU footnote.", page=2))
    add(Block("footnote", "An arXiv note with $y$.", label="1", extra={"group": "notes"}))
    add(Block("code", "for i in range(3):\n    print(i)", page=2))
    add(Block("heading", "References", level=2, page=2))
    add(Block("references", page=2))
    add(Block("page_number", "2", page=2))
    doc.references = [
        Reference("[1] G. Bae et al., “3nm GAA technology,” in Proc. IEEE IEDM, Dec. 2018, pp. 28.7.1–28.7.4, doi: 10.1109/IEDM.2018.8614629.", page=2, bbox=[0.1, 0.8, 0.9, 0.82]),
        Reference("[2] Y. Bengio, P. Simard, and P. Frasconi. Learning long-term dependencies with gradient descent is difficult. IEEE Transactions on Neural Networks , 5(2):157–166, 1994.", page=2),
        Reference("[3] A. Cattan et al. Dragged into conflicts. arXiv preprint arXiv:2506.08500 , 2025.", page=2),
    ]
    return doc
