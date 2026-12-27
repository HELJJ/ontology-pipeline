from scripts.stage3_m7 import verify_rows


def test_span():
    data = [["序号", "频率"], ["1", "每次"], [None, "每模"]]
    html = '<table><tbody><tr><td>序号</td><td>频率</td></tr><tr><td rowspan="2">1</td><td>每次</td></tr><tr><td>每模</td></tr></tbody></table>'
    assert verify_rows(html, data)
    for a, b in [
        ("每次", "每模"),
        ("2", "1"),
        ("2", "3"),
        ("频率", "频次"),
        ("rowspan", "colspan"),
    ]:
        assert not verify_rows(html.replace(a, b), data)
