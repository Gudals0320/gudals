from paperparse.checks import collapse_repetitions, find_repetitions, garbled_cell, table_is_garbled

# ResNet 표 1을 MinerU auto 모드가 글자층에서 읽은 셀(괄호 안에 쌓인 글자가 섞였다)
GARBLED = (
    '<table><tr><td>conv2 x</td><td>56×56</td></tr>'
    '<tr><td>33××33,, 6644×<sup>2</sup></td><td>113×××113,,,2665446×<sup>3</sup></td>'
    '<td>131×××131,,, 115221882×<sup>4</sup></td></tr></table>'
)
CLEAN = (
    "| 레벨(요청) | 성공 | 목표 위(%) |\n| --- | --- | --- |\n| L1 (280) | 167 | 72.1 |\n"
    "| 전체 (546) | 1,000,000 | 2000 |\n| conv3_x | 3×3, 128 | stride 2 |"
)


def test_garbled_table_detected():
    assert table_is_garbled(GARBLED)


def test_clean_table_not_flagged():
    assert not table_is_garbled(CLEAN)
    assert not garbled_cell("1,000,000")
    assert not garbled_cell("Llama 33B ‖ 88.0")


def test_repetition_found_and_collapsed():
    text = "식 (1)을 보자.\n\n" + "절,\n\n" * 60 + "끝."
    reps = find_repetitions(text)
    assert reps and reps[0].unit.startswith("절") and reps[0].count >= 50
    out, _ = collapse_repetitions(text)
    assert len(out) < 60 and "repeated" in out and out.endswith("끝.")


def test_normal_text_and_small_matrix_not_flagged():
    assert not find_repetitions("The residual block adds the input to the output. " * 2)
    matrix = r"\begin{pmatrix}" + " & ".join(["0"] * 10) + r"\end{pmatrix}"
    assert not find_repetitions(matrix, min_count=20)
