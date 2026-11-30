from paperparse.util import overlap, slim_html, words


def test_slim_html():
    s = "<table border=1 style='margin: auto;'><tbody><tr><td style='text-align: center;' colspan=\"3\">a</td><td rowspan=\"1\">b</td></tr></tbody></table>"
    assert slim_html(s) == '<table><tr><td colspan="3">a</td><td>b</td></tr></table>'
    assert slim_html('<small><span class="x" style="color:#6b7280">note</span></small>') == "note"


def test_words_korean_spacing_insensitive():
    a, b = words("컵의무늬가보이는시점"), words("컵의 무늬가 보이는 시점")
    assert overlap(a, b) == (1.0, 1.0)
