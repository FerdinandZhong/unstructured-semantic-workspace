"""T-1 to T-10 of plan 2026-12-08-v2-zh-tw-ui: Traditional Chinese (Taiwan) as the third UI language.

T-1 to T-4 read the three zh-TW dictionaries and the two frozen fixtures that Task 1 writes; a missing file is a
failure, never a skip. T-5 and T-6 read the page sources. T-7 to T-10 use scripted chats: no provider is called.
"""
import ast
import json
import re
from contextlib import contextmanager
from pathlib import Path

import pytest

from semantic_pipeline_v2 import ask_actions, guardrails, ui_lang, workspace_server
from semantic_pipeline_v2.ask_agent import _amended
from semantic_pipeline_v2.ask_agent import loop

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "docs/design/v2-workspace"
PKG = ROOT / "semantic_pipeline_v2"
FIX = Path(__file__).resolve().parent / "fixtures/zh_tw"
AREAS = ("pipeline", "server", "shell")
PLACEHOLDER = re.compile(r"[{｛](\w+)[}｝]")


def entries(code, area):
    path = WEB / f"i18n/{code}.{area}.js"
    assert path.is_file(), f"missing dictionary file {path.relative_to(ROOT)}"
    text = path.read_text(encoding="utf-8")
    start = text.index("{", text.index("register("))
    end = text.rindex("}")
    return json.loads(text[start:end + 1])


def fixture(name):
    path = FIX / name
    assert path.is_file(), f"missing fixture {path.relative_to(ROOT)}"
    return path.read_text(encoding="utf-8")


@contextmanager
def language(value):
    token = ui_lang.use(value)
    try:
        yield
    finally:
        ui_lang.reset(token)


# ---------------------------------------------------------------- T-1 to T-4: the dictionaries

@pytest.mark.parametrize("area", AREAS)
def test_t1_the_key_sets_equal_those_of_zh_cn(area):
    cn, tw = entries("zh-CN", area), entries("zh-TW", area)
    assert set(tw) == set(cn), (sorted(set(cn) - set(tw))[:5], sorted(set(tw) - set(cn))[:5])


@pytest.mark.parametrize("area", AREAS)
def test_t2_every_value_keeps_the_placeholders_of_its_key(area):
    cn, tw = entries("zh-CN", area), entries("zh-TW", area)
    bad = [k for k, v in tw.items() if set(PLACEHOLDER.findall(v)) != set(PLACEHOLDER.findall(k))
           or set(PLACEHOLDER.findall(v)) != set(PLACEHOLDER.findall(cn.get(k, k)))]
    assert not bad, bad[:5]


@pytest.mark.parametrize("area", AREAS)
def test_t3_no_simplified_only_character_is_left(area):
    simplified = set("".join(fixture("simplified_only.txt").split()))
    assert len(simplified) > 200      # a frozen list, not an empty one
    bad = {k: sorted(simplified & set(v)) for k, v in entries("zh-TW", area).items() if simplified & set(v)}
    assert not bad, list(bad.items())[:5]


def mainland():
    data = json.loads(fixture("mainland_terms.json"))
    rows = data.items() if isinstance(data, dict) else ((r.get("term") or r.get("mainland"), r) for r in data)
    out = {}
    for term, row in rows:
        row = row if isinstance(row, dict) else {"taiwan": row}
        out[term] = set(row.get("exempt") or row.get("exempt_keys") or row.get("exempted") or ())
    return out


@pytest.mark.parametrize("area", AREAS)
def test_t4_no_mainland_term_where_the_taiwan_term_applies(area):
    terms = mainland()
    assert {"數據", "軟件", "服務器", "信息", "用戶"} <= set(terms)
    bad = [(k, t) for k, v in entries("zh-TW", area).items() for t, exempt in terms.items()
           if t in v and k not in exempt]
    assert not bad, bad[:5]


# ---------------------------------------------------------------- T-5 and T-6: the page sources

def test_t5_the_language_table_has_three_languages():
    source = (WEB / "i18n.js").read_text(encoding="utf-8")
    table = re.search(r"const LANGS = \{(.*?)\};", source, re.S).group(1)
    assert re.findall(r"'?(en|zh-CN|zh-TW)'?\s*:\s*'([^']+)'", table) == [
        ("en", "English"), ("zh-CN", "简体中文"), ("zh-TW", "繁體中文")]
    assert "LANGS[localStorage.getItem('v2.lang')] ? localStorage.getItem('v2.lang') : 'en'" in source   # unknown -> en
    assert "lang === 'en' ? 'en-GB' : lang" in source                                                   # zh-TW formats as zh-TW


def test_t5_the_switch_shows_every_language_of_the_table():
    source = (WEB / "workspace.js").read_text(encoding="utf-8")
    assert "Object.entries(V2I18n.languages)" in source and "data-lang=" in source


def test_t6_the_dictionaries_are_loaded_and_served():
    html = (WEB / "index.html").read_text(encoding="utf-8")
    scripts = re.findall(r'<script src="(i18n[^"]*)"', html)
    expect = ["i18n.js"] + [f"i18n/zh-{c}.{a}.js" for c in ("CN", "TW") for a in AREAS]
    assert scripts[:len(expect)] == expect
    assert all(s in workspace_server.ASSETS for s in expect)


# ---------------------------------------------------------------- T-7: the server knows the language

def test_t7_the_header_value_zh_tw_is_accepted():
    assert ui_lang.of("zh-TW") == "zh-TW" and ui_lang.of(" zh-TW ") == "zh-TW"
    assert ui_lang.of("zh-CN") == "zh-CN" and ui_lang.ZH == "zh-CN" and ui_lang.ZH_TW == "zh-TW"
    for value in (None, "", "en", "fr", "zh", "zh-tw", "zh-TW;q=1"):
        assert ui_lang.of(value) == "en", value


def test_t7_chinese_ui_is_true_for_both_and_false_otherwise():
    for value, expect in (("zh-CN", True), ("zh-TW", True), ("en", False), (None, False)):
        with language(value):
            assert ui_lang.chinese_ui() is expect, value


def test_t7_only_three_way_sites_compare_the_language_with_zh_cn():
    """A comparison with ZH alone must sit beside a ZH_TW branch (Simplified text); every other site uses chinese_ui()."""
    hits = {}
    for p in PKG.rglob("*.py"):
        text = p.read_text(encoding="utf-8")
        if p.name != "ui_lang.py" and re.search(r"current\(\)\s*[!=]=\s*(?:ui_lang\.)?ZH\b", text):
            hits[p.name] = "ZH_TW" in text
    assert hits == {"ask_actions.py": True, "__init__.py": True}, hits


def test_t7_the_chinese_branches_are_taken_on_the_zh_tw_path():
    for value in ("zh-CN", "zh-TW"):
        with language(value):
            assert loop._say("en", "cn", "tw") == ("cn" if value == "zh-CN" else "tw")
            assert ui_lang.is_chinese("合同总额") is True
    import semantic_pipeline_v2.answer_path as ap
    with language("zh-TW"):
        assert ap._adds_figure("共5億", {"5"}) is True          # a converted figure counts on the Traditional path too
    with language("en"):
        assert ap._adds_figure("共5億", {"5"}) is False
        assert ui_lang.is_chinese("合約總額") is False
        assert loop._say("en", "cn", "tw") == "en"


# ---------------------------------------------------------------- T-8: model-written text

def test_t8_chinese_wording_per_language():
    prompt = "Summarise the passage."
    with language("zh-CN"):
        cn = ui_lang.chinese(prompt, "the summary")
    assert cn == (prompt + "\nWrite the summary in Simplified Chinese. Copy identifiers, file names, table and column "
                  "names, numbers, units and dates exactly as written in the input. Use Arabic digits. Do not "
                  "convert units and do not write 万 or 亿.")
    with language("zh-TW"):
        tw = ui_lang.chinese(prompt, "the summary")
    assert tw.startswith(prompt + "\n") and "Traditional Chinese as written in Taiwan" in tw and "Simplified" not in tw
    assert "the summary" in tw
    assert tw == (prompt + "\nWrite the summary in Traditional Chinese as written in Taiwan. Copy identifiers, file "
                  "names, table and column names, numbers, units and dates exactly as written in the input. Use Arabic "
                  "digits. Do not convert units and do not write 萬, 億, 万 or 亿. Use Taiwan vocabulary (for example "
                  "資料, 檔案, 預設) and 「」 quotes.")
    with language("en"):
        assert ui_lang.chinese(prompt, "the summary") is prompt


# ---------------------------------------------------------------- T-9: fixed server sentences

def simplified():
    return set("".join(fixture("simplified_only.txt").split()))


def test_t9_the_guard_notice_has_a_traditional_twin():
    verdict = {"violations": [{"card": "prompt_injection"}]}
    assert guardrails.blocked_result({}, verdict, zh=True)["summary"] == "已被安全规则拦截：prompt_injection"
    assert guardrails.blocked_result({}, verdict)["summary"] == "Blocked by guardrail: prompt_injection"
    tw = guardrails.blocked_result({}, verdict, tw=True)["summary"]
    assert tw == "已被安全規則攔截：prompt_injection" and not simplified() & set(tw)


def test_t9_the_amended_line_has_a_traditional_twin():
    a = {"source": "MFG-1", "earlier": "10", "in_force": "12"}
    with language("zh-CN"):
        assert _amended(a) == "MFG-1 将 10 变更为 12：现行有效的是 12，10 是变更前的值。"
    with language("zh-TW"):
        assert _amended(a) == "MFG-1 將 10 變更為 12：現行有效的是 12，10 是變更前的值。"
    with language("en"):
        assert _amended(a).startswith("MFG-1 changes 10 to 12")


def test_t9_every_say_call_in_the_loop_has_a_twin_and_the_twin_is_traditional():
    tree = ast.parse((PKG / "ask_agent/loop.py").read_text(encoding="utf-8"))
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "_say"]
    assert len(calls) >= 18
    bad = [n.lineno for n in calls if len(n.args) != 3]
    assert not bad, bad
    banned = simplified() if (FIX / "simplified_only.txt").is_file() else set("这与关数据档请选择统计无对为没会过")
    for n in calls:
        for part in ast.walk(n.args[2]):
            if isinstance(part, ast.Constant) and isinstance(part.value, str):
                assert not banned & set(part.value), (n.lineno, part.value)
        # the Traditional text is not the Simplified one
        assert ast.dump(n.args[2]) != ast.dump(n.args[1]) or not any(
            isinstance(p, ast.Constant) and re.search(r"[一-鿿]", str(p.value)) for p in ast.walk(n.args[1]))


def test_t9_the_out_of_time_refusal_reads_in_each_language():
    seen = {}
    for value in ("en", "zh-CN", "zh-TW"):
        with language(value):
            seen[value] = ask_actions._out_of_time("manufacturing", "q", failed=True)["reason"]
    assert seen["en"].startswith("No answer passed") and seen["zh-CN"].startswith("没有答案通过检查")
    assert seen["zh-TW"].startswith("沒有答案通過檢查") and "請重新提問" in seen["zh-TW"]
    with language("zh-CN"):
        assert ask_actions._out_of_time("manufacturing", "q")["reason"].startswith("在 ")


# ---------------------------------------------------------------- T-10: the question rewrite

class Chat:
    def __init__(self, reply):
        self.reply, self.calls = reply, []

    def complete(self, system, user):
        self.calls.append((system, user))
        return json.dumps(self.reply)


def test_t10_a_traditional_question_is_rewritten_like_a_simplified_one():
    simp, trad = "QX7 变速箱的保修期是多少小时？", "QX7 變速箱的保固期是多少小時？"
    for value in ("zh-CN", "zh-TW"):
        with language(value):
            for text in (simp, trad):
                chat = Chat({"english": "How many hours is the warranty of the QX7 gearbox?"})
                assert ui_lang.english(chat, text) == "How many hours is the warranty of the QX7 gearbox?"
                assert chat.calls and chat.calls[0][1] == text


def test_t10_the_checks_hold_for_traditional_text():
    text = "「QX7」的 2025年5月 保固期？"
    with language("zh-TW"):
        with pytest.raises(ui_lang.NotUnderstood):
            ui_lang.english(Chat({"english": "What is the warranty?"}), text)        # drops QX7 and the date digits
        with pytest.raises(ui_lang.NotUnderstood):
            ui_lang.english(None, text)
        assert ui_lang.english(Chat({"english": "x"}), "no Chinese here") is None
    with language("en"):
        assert ui_lang.english(Chat({"english": "x"}), text) is None


def test_t10_follows_magnitude_and_standalone_read_traditional():
    history = [{"status": "answered", "text": "How many QX7 gearboxes?", "understood": "How many QX7 gearboxes?"}]
    with language("zh-TW"):
        assert ui_lang.follows("那 QX8 呢？該怎麼算", history) is True
        assert ui_lang.magnitude("共五億元") and ui_lang.magnitude("3萬") and not ui_lang.magnitude("3000")
        chat = Chat({"english": "What about QX8?", "standalone": "How many QX8 gearboxes?"})
        out = ui_lang.standalone(chat, "那 QX8 呢？", history)
        assert out == {"english": "What about QX8?", "standalone": "How many QX8 gearboxes?"}
        assert "QX8" in chat.calls[0][1]
    with language("en"):
        assert ui_lang.is_chinese("那 QX8 呢？該怎麼算") is False       # no Chinese path in English


# ---------------------------------------------------------------- review A3: Traditional cue words

@pytest.mark.parametrize("name,simplified,traditional", [
    ("_MEDIAN", ["收入的中位数"], ["收入的中位數"]),
    ("_SHARE", ["各地区的占比", "市场份额"], ["各地區的佔比", "市場份額"]),
    ("_RANKING_ZH", ["收入最高的5个产品"], ["收入最高的5個產品", "最少的3個客戶"]),
    ("_WHY", ["为什么下降", "为何减少"], ["為什麼下降", "為何減少"]),
    ("_NEVER", ["从未下单的客户", "从来没有订单"], ["從未下單的客戶", "從來沒有訂單"]),
    ("_GROW", ["收入增长了吗"], ["收入增長了嗎"]),
    ("_HOW_MUCH", ["增长多少"], ["增長多少"]),
])
def test_review_a3_traditional_cues_match_like_simplified(name, simplified, traditional):
    import semantic_pipeline_v2.answer_path as ap
    pattern = getattr(ap, name)
    for text in simplified + traditional:
        assert pattern.search(text), (name, text)
    if name == "_RANKING_ZH":
        assert pattern.search("最高的5個產品").group(3) == "5"


@pytest.mark.parametrize("unit,simplified,traditional", [
    ("month", ["每个月的收入", "每月收入"], ["每個月的收入"]),
    ("quarter", ["每个季度的收入", "每季度收入"], ["每個季度的收入"]),
])
def test_review_a3_traditional_bucket_cues(unit, simplified, traditional):
    import semantic_pipeline_v2.answer_path as ap
    for text in simplified + traditional:
        assert ap._BUCKET_ZH[unit].search(text), (unit, text)
