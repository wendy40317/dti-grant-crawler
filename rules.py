"""
從補助的文字判斷申請條件，給官網的「補助媒合」使用。

每一筆補助會得到：
  sme      "sme"（限中小企業）／"large"（限大型企業）／"any"（不限）／None（判斷不出來）
  sectors  ["mfg"] 限製造業／["svc"] 限服務業／["mfg","svc"] 都可／None（判斷不出來）
  factory  True（需要工廠登記）／None（沒寫或判斷不出來）
  maxEmp   員工人數上限（例如 30）／None
  maxCap   實收資本額上限（萬元）／None
  county   限定縣市（地方政府的補助）／""（全國）

判斷不出來的條件，在官網上會顯示「可能符合，請看申請須知」。
人工確認過的條件放在 rules_confirmed.json（以網址為 key），會蓋過程式的判斷。
"""

import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
CONFIRMED_PATH = HERE / "rules_confirmed.json"

SME_DEF = re.compile(r"中小企業認定標準|實收資本額[^。\n]{0,15}1\s*億元以下[^。\n]{0,10}或[^。\n]{0,10}未滿\s*200\s*人"
                     r"|實收資本額[^。\n]{0,15}一億元以下[^。\n]{0,10}或[^。\n]{0,10}未滿\s*(200|二百)\s*人")
EMP_MAX = re.compile(r"(?:員工|僱用|投保)[^。\n]{0,20}?(\d{1,3})\s*人(?:以下|以內)")
CAP_MAX = re.compile(r"實收資本額[^。\n]{0,12}?(\d[\d,\.]*)\s*(億|萬)元?(?:以下|以內)")
FACTORY = re.compile(r"(?:須|需|應|具|取得|依法辦理|具有|領有)[^。\n，,]{0,6}工廠登記")
MFG_ONLY = re.compile(r"以製造業為限|限製造業|之製造業者?(?:[，。、]|$)|製造業者|製造業且")
MFG_WORDS = re.compile(r"金屬機電|電子資訊|民生化工|能源產業|製造")
SVC_WORDS = re.compile(r"商業服務|服務業|生活服務|休憩|運動產業|教育業")
SVC_TITLE = re.compile(r"商業服務業|商圈|市集|餐飲|零售|服務業")


def _text(g):
    import attachments
    return (g.get("title", "") + "\n" +
            "\n".join(str(v) for k, v in (g.get("sections") or {}).items()
                      if not any(c in k for c in ("聯絡", "窗口", "電話", "E-mail")))
            + "\n" + attachments.text_for(g))          # 申請須知 PDF／Word 的文字（有讀到的話）


def infer(g, county=""):
    secs = g.get("sections") or {}
    text = _text(g)
    title = g.get("title", "")
    r = {"sme": None, "sectors": None, "factory": None, "maxEmp": None, "maxCap": None, "county": county}

    # 規模
    target = secs.get("適用對象", "")
    if target:
        has_sme, has_large = "中小企業" in target, "大型企業" in target
        r["sme"] = "any" if has_sme and has_large else "sme" if has_sme else "large" if has_large else None
    elif "中小" in title or "微型" in title or SME_DEF.search(text):
        r["sme"] = "sme"

    # 員工人數、資本額上限（排除「1億元以下或未滿200人」這種中小企業定義本身）
    emps = [int(m.group(1)) for m in EMP_MAX.finditer(text) if int(m.group(1)) < 200]
    if emps:
        r["maxEmp"] = min(emps)
        r["sme"] = r["sme"] or "sme"
    caps = []
    for m in CAP_MAX.finditer(text):
        n = float(m.group(1).replace(",", "")) * (10000 if m.group(2) == "億" else 1)
        if n != 10000:          # 1 億是中小企業定義，不是額外的上限
            caps.append(n)
    if caps:
        r["maxCap"] = min(caps)

    # 產業
    ind = secs.get("適用產業", "")
    if ind and not re.search(r"中小企業|不限|不分", ind):
        m, s = bool(MFG_WORDS.search(ind)), bool(SVC_WORDS.search(ind))
        r["sectors"] = ["mfg", "svc"] if m and s else ["mfg"] if m else ["svc"] if s else None
    elif ind:
        r["sectors"] = ["mfg", "svc"]
    elif MFG_ONLY.search(text):
        r["sectors"] = ["mfg"]
    elif SVC_TITLE.search(title) and not re.search(r"製造|工業", title):
        r["sectors"] = ["svc"]

    # 工廠登記
    if FACTORY.search(text):
        r["factory"] = True
        r["sectors"] = ["mfg"]
    return r


def load_confirmed():
    if CONFIRMED_PATH.exists():
        try:
            return json.loads(CONFIRMED_PATH.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}
