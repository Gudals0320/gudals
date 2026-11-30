from paperparse.arxiv import parse_id


def test_parse_id():
    assert parse_id("1512.03385") == "1512.03385"
    assert parse_id("arXiv:1512.03385v1") == "1512.03385v1"
    assert parse_id("https://arxiv.org/abs/2611.22461v1") == "2611.22461v1"
    assert parse_id("https://arxiv.org/pdf/2611.22461") == "2611.22461"
    assert parse_id("hep-th/9901001v2") == "hep-th/9901001v2"
    assert parse_id("paper.pdf") is None
