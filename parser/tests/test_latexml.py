import shutil

import pytest

from paperparse.latexml import convert

pytestmark = pytest.mark.skipif(shutil.which("pandoc") is None, reason="pandoc 없음")

HTML = r"""<html><body><nav>menu</nav><article class="ltx_document">
<h1 class="ltx_title ltx_title_document">A Paper</h1>
<div class="ltx_abstract"><h6 class="ltx_title ltx_title_abstract">Abstract</h6><p class="ltx_p">We study <math alttext="x^{2}" display="inline"><mi>x</mi></math>.</p></div>
<section class="ltx_section"><h2 class="ltx_title ltx_title_section"><span class="ltx_tag">1 </span>Intro</h2>
<p class="ltx_p">See <a href="#bib.1">[1]</a>.<span class="ltx_note ltx_role_footnote"><sup class="ltx_note_mark">1</sup><span class="ltx_note_outer"><span class="ltx_note_content"><sup class="ltx_note_mark">1</sup>A note.</span></span></span></p>
<table class="ltx_equationgroup ltx_eqn_align ltx_eqn_table"><tbody>
<tr class="ltx_equation ltx_eqn_row"><td class="ltx_eqn_cell"><math alttext="\displaystyle a" display="inline"></math></td><td class="ltx_eqn_cell"><math alttext="\displaystyle=b+c" display="inline"></math></td><td class="ltx_eqn_eqno"><span class="ltx_tag ltx_tag_equation">(1)</span></td></tr>
<tr class="ltx_equation ltx_eqn_row"><td class="ltx_eqn_cell"></td><td class="ltx_eqn_cell"><math alttext="\displaystyle=d" display="inline"></math></td></tr>
</tbody></table>
<table class="ltx_equation ltx_eqn_table"><tr class="ltx_equation ltx_eqn_row"><td class="ltx_eqn_cell"><math alttext="\displaystyle L" display="inline"></math></td><td class="ltx_eqn_cell"><math alttext="\displaystyle\simeq M" display="inline"></math></td><td class="ltx_eqn_eqno"><span class="ltx_tag ltx_tag_equation">(2)</span></td></tr></table>
<p class="ltx_p"><math alttext="\left[\text{3$\times$3, 64}\right]" display="inline"></math></p>
<figure class="ltx_table"><figcaption class="ltx_caption">Table 1: Results.</figcaption>
<table class="ltx_tabular"><tr><td class="ltx_td">model</td><td class="ltx_td">acc</td></tr><tr><td class="ltx_td">ours</td><td class="ltx_td"><math alttext="90\%" display="inline"></math></td></tr></table></figure>
<figure class="ltx_figure"><img src="x1.png" class="ltx_graphics"/><figcaption class="ltx_caption">Figure 1: A plot.</figcaption></figure>
</section>
<section class="ltx_bibliography"><h2>References</h2><ul><li class="ltx_bibitem"><span class="ltx_tag">[1]</span> <span class="ltx_bibblock">A. Author. Title.</span></li></ul></section>
</article></body></html>"""


def test_convert():
    c = convert(HTML, "2401.00001v1")
    md = c.markdown
    assert c.title == "A Paper" and "menu" not in md
    assert "## Abstract" in md and "$x^{2}$" in md
    assert "## 1 Intro" in md
    assert "$$\\begin{aligned}a & =b+c \\\\ =d\\end{aligned} \\tag{1}$$" in md
    assert "$L \\simeq M \\tag{2}$" in md
    assert "$\\left[\\text{3}\\times\\text{3, 64}\\right]$" in md
    assert "Table 1: Results." in md and "| model | acc |" in md and "| ours | $90\\%$ |" in md
    assert "![](https://arxiv.org/html/2401.00001v1/x1.png)" in md and "Figure 1: A plot." in md
    assert c.references == ["[1] A. Author. Title."]
    assert "*References: 1 entries in references.md*" in md
    assert "[^1]" in md and md.rstrip().endswith("[^1]: A note.")


def test_tidy():
    from paperparse.latexml import tidy

    md = "See \\[41\\] and $\\left[\\begin{array}[]{c}a\\\\[-1.00006pt] b\\end{array}\\right]$ and $$x\\[y\\]$$"
    assert tidy(md) == "See [41] and $\\left[\\begin{array}{c}a\\\\ b\\end{array}\\right]$ and $$x\\[y\\]$$\n"
