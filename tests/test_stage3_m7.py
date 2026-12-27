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


def test_term_requires_complete_chinese_triple():
    from scripts.stage3_m7 import scoped_terms

    def unit(text):
        return {
            "role": "term",
            "review_reasons": ["ambiguous_term"],
            "text": text,
            "sources": [{"physical_page": 1}] * 3,
        }

    text = "7.2\n横洞\n为连接相邻两条隧道设置的横向通道。"
    x = unit(text)
    assert scoped_terms({"units": [x]}, [text]) == {"横洞"}
    assert x["term"]["definition"] == text.splitlines()[2]
    for bad in [
        text[:-1],
        text.replace("横洞", "洞、口"),
        text.replace("横洞", "横洞\n横通道"),
    ]:
        assert not scoped_terms({"units": [unit(bad)]}, [bad])
    assert not scoped_terms({"units": [unit(text)]}, [text.replace("相邻", "远处")])
    x = unit(text)
    x["sources"][-1] = {"physical_page": 2}
    assert not scoped_terms({"units": [x]}, [text, text])


def test_title_and_number():
    from scripts.stage3_m7 import corroborate

    title = "隧道施工质量检测工作技术规范"
    code = "DB11/T 1234—2020"

    def part(t, p, k):
        return {
            "role": "heading",
            "text": t,
            "sources": [{"physical_page": p, "type": k}],
        }

    units = [
        part(title, 1, "text"),
        part(code, 1, "text"),
        part(code, 2, "header"),
        part(title, 2, "text"),
    ]
    pages = [title + "\n" + code, code + "\n" + title]
    assert corroborate(title.replace("工作", "工") + ".pdf", units, pages) == title
    assert not corroborate(title.replace("工作", "") + ".pdf", units, pages)
    assert not corroborate(
        title + ".pdf", units, [pages[0], pages[1].replace("2020", "2021")]
    )
    assert not corroborate("DB11T1234-2021" + title + ".pdf", units, pages)
    assert not corroborate(title + ".pdf", units, [pages[0], code])


def test_variant_and_volume():
    from scripts.stage3_m7 import conflicting_term, volume

    assert conflicting_term("隧道结构，隧到净空值。", {"隧道"}, "隧道净空值")
    assert not conflicting_term("隧道结构，隧道净空值。", {"隧道"}, "隧道净空值")
    expr = r"$4\mathrm{m}^{3}\sim 9\mathrm{m}^{3}$"
    assert volume(expr) == "4 m³～9 m³"
    assert volume(expr.replace("3", "2")) == expr.replace("3", "2")
