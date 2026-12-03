"""Chinese document helpers for Pipeline A (V2_ZH_LINKING, off by default; plan 2026-11-25-v2-zh-contract-linking).

General rules for Chinese business text, never for one file: full-width forms and Chinese dates become the ASCII and
ISO forms the tables use; a short glossary of common business words gives retrieval an English gloss of a Chinese
passage, because the definitions of the model are English; and Chinese entity words may label an identifier.
"""
import os
import re

CJK = re.compile(r"[㐀-鿿]")
_FULL = {**{chr(0xFF10 + n): str(n) for n in range(10)}, "：": ":", "，": ",", "．": ".", "－": "-", "／": "/",
         "（": "(", "）": ")", "　": " "}
_DATE = re.compile(r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日")
_THOUSANDS = re.compile(r"(?<=\d),(?=\d{3}\b)")

# Common Chinese business words and their English sense. A gloss is added to a retrieval query, never to a prompt.
# ponytail: a fixed glossary of general contract and order words; a model-made gloss if coverage proves short.
GLOSSARY = {
    "数量": "quantity", "订购数量": "order quantity", "单价": "unit price", "价格": "price", "金额": "amount line total",
    "总额": "total amount", "总价": "total amount", "合计": "subtotal total", "小计": "subtotal", "税额": "tax amount", "不含税": "excluding tax subtotal",
    "运费": "freight", "名称": "name", "产品": "product", "商品": "product", "物料": "product material",
    "规格": "specification product number", "型号": "model product number", "编号": "number identifier",
    "颜色": "color", "尺寸": "size", "重量": "weight", "计量单位": "unit of measure",
    "交货": "delivery due date", "交付": "delivery", "交货期限": "due date", "到货": "receipt delivery",
    "发货": "ship date", "订单": "order", "销售订单": "sales order", "采购订单": "purchase order", "采购": "purchase",
    "订货": "order", "日期": "date", "签订日期": "order date", "生效": "effective date", "客户": "customer",
    "买方": "customer buyer", "买受人": "customer buyer", "卖方": "seller vendor", "出卖人": "seller", "甲方": "party",
    "供应商": "vendor supplier", "供货商": "vendor supplier", "门店": "store", "商店": "store", "账号": "account number",
    "客户编号": "customer account number", "提前期": "lead time", "交货周期": "lead time", "生产周期": "days to manufacture",
    "最低采购量": "minimum purchase quantity", "最低订购量": "minimum order quantity", "最小订货量": "minimum order quantity",
    "不合格率": "reject rate rejected quantity", "不合格": "rejected", "拒收": "rejected quantity", "验收": "received accepted",
    "收货": "received quantity", "退货": "return", "报废": "scrap", "质量保证期": "warranty period", "保修": "warranty",
    "违约金": "penalty", "折扣": "discount", "标准价格": "standard price", "目录价": "list price", "成本": "cost",
    "库存": "inventory quantity", "工单": "work order", "加工": "manufacturing work order", "定作": "work order",
}
_GLOSS_KEYS = sorted(GLOSSARY, key=len, reverse=True)

# Traditional Chinese (1 December 2026): the Traditional form of exactly the Simplified characters in the keys above and
# below (周 as 週, the Taiwan form in 週期). It derives Traditional keys at import; it is never applied to input text.
# ponytail: 交期 also matches inside 提交期限; no cheap general word-boundary rule exists for Chinese.
TO_TRADITIONAL = dict(zip("买产价单卖发号员库应废录总户报数标准码称税签约编规计订证账货质购费运违销门颜额验采周",
                          "買產價單賣發號員庫應廢錄總戶報數標準碼稱稅簽約編規計訂證帳貨質購費運違銷門顏額驗採週"))


def traditional(word):
    return "".join(TO_TRADITIONAL.get(ch, ch) for ch in word)


# The Traditional twins, plus common Taiwan contract and order words that differ in words, not only in characters.
TRADITIONAL_GLOSSARY = {**{traditional(k): v for k, v in GLOSSARY.items()},
                        "採購單": "purchase order", "廠商": "vendor supplier", "品名": "product name",
                        "料號": "product number", "保固": "warranty", "交期": "due date", "出貨": "ship date",
                        "未稅": "excluding tax subtotal", "營業稅": "tax amount", "門市": "store", "價金": "price",
                        "品質保證期": "warranty period", "保固期": "warranty period", "保固期間": "warranty period"}
_ALL_GLOSS = {**GLOSSARY, **TRADITIONAL_GLOSSARY}
_ALL_KEYS = sorted(_ALL_GLOSS, key=len, reverse=True)


def _with_twins(alts):
    words = alts.split("|")
    return "|".join(dict.fromkeys(words + [traditional(w) for w in words]))


# Chinese words for an entity that an identifier may follow, by the English word of the model they translate.
ENTITY_WORDS = {"Order": "订单", "SalesOrder": "销售订单", "PurchaseOrder": "采购订单|採購單", "Customer": "客户",
                "Vendor": "供应商|供货商|廠商", "Product": "产品|物料", "Store": "门店|商店|門市", "Employee": "员工",
                "WorkOrder": "工单|生产工单", "Address": "地址"}
ENTITY_WORDS = {k: _with_twins(v) for k, v in ENTITY_WORDS.items()}
ID_TAIL = r"(?:\s?(?:ID|编号|号码|号|代码|編號|號碼|號|代碼))?\s*[:：#]?\s*(\d+)(?!\d)"


PARTS = ("text", "gloss", "rows", "labels", "held")   # normalisation, retrieval gloss, table rows, entity words, value held


def enabled(part=None):
    """V2_ZH_LINKING; `V2_ZH_PARTS` (comma list) keeps only the named parts, unset keeps all."""
    if os.environ.get("V2_ZH_LINKING", "").strip().lower() not in ("1", "on", "true", "yes"):
        return False
    chosen = [p.strip() for p in os.environ.get("V2_ZH_PARTS", "").lower().split(",") if p.strip()]
    return part is None or not chosen or part in chosen


def sources_enabled():
    return os.environ.get("V2_ZH_SOURCES", "").strip().lower() in ("1", "on", "true", "yes")


def has_cjk(text):
    return bool(CJK.search(text or ""))


def normalise(text):
    """Full-width digits and punctuation to ASCII, Chinese dates to ISO, thousands commas removed; nothing else."""
    text = "".join(_FULL.get(ch, ch) for ch in text or "")
    text = _DATE.sub(lambda m: f"{int(m[1]):04d}-{int(m[2]):02d}-{int(m[3]):02d}", text)
    text = re.sub(r"\s*:\s*", ":", text)
    return _THOUSANDS.sub("", text)


def gloss(text):
    """English senses of the glossary words in a Chinese text (longest first, each word once), or "".
    Traditional words count only with V2_ZH_LINKING on, so that callers outside the switch see what they saw."""
    if not has_cjk(text):
        return ""
    found, rest = [], text
    for word in _ALL_KEYS if enabled() else _GLOSS_KEYS:
        if word in rest:
            found.append(_ALL_GLOSS[word])
            rest = rest.replace(word, " ")
    return " ".join(dict.fromkeys(found))


def with_gloss(text):
    """The retrieval query of a passage: the text, plus its English gloss when the switch is on."""
    extra = gloss(text) if enabled("gloss") else ""
    return f"{text}\n{extra}" if extra else text
