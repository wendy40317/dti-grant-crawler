"""
依計畫名稱與內容的關鍵字，對應到補助媒合網站的 6 個分類，並判斷資源類型。

網站分類（與 dti-grant-matcher 的 grants_rules.json 相同）：
  cloud_ai   01 AI 與雲端工具
  rd_innov   02 企業研發創新
  training   03 員工數位培訓
  smart_mfg  04 智慧製造升級
  carbon     05 淨零與智慧節能
  export_mkt 06 數位行銷拓展

要調整判斷，修改下面的關鍵字清單即可。
"""

import json

CATEGORIES = {
    "cloud_ai": ("01 AI 與雲端工具",
                 ["AI", "人工智慧", "數位轉型", "數位化", "數位能力", "數位工具", "雲端", "數據",
                  "大數據", "智慧化", "生成式", "資訊系統", "資安", "軟體", "數位"]),
    "rd_innov": ("02 企業研發創新",
                 ["研發", "創新", "技術開發", "專利", "SBIR", "新產品", "產學", "研究", "新創",
                  "技術升級", "驗證"]),
    "training": ("03 員工數位培訓",
                 ["人才", "培訓", "培育", "課程", "訓練", "研習", "職能", "接班", "大學校", "學院"]),
    "smart_mfg": ("04 智慧製造升級",
                  ["智慧製造", "製造業", "機械", "設備", "產線", "自動化", "工廠", "製程", "半導體",
                   "材料", "生產", "金屬", "零組件", "化工", "紡織"]),
    "carbon": ("05 淨零與智慧節能",
               ["淨零", "減碳", "碳", "節能", "能源", "綠色", "永續", "循環", "ESG", "低碳", "環保"]),
    "export_mkt": ("06 數位行銷拓展",
                   ["行銷", "海外", "國際", "出口", "通路", "品牌", "市場", "外銷", "拓銷", "電商",
                    "新南向", "上架"]),
}

# 資源類型：依序比對，先符合的優先
RESOURCE_TYPES = [
    ("貸款融資", ["貸款", "融資", "信用保證", "信保", "利息"]),
    ("獎項選拔", ["獎", "選拔", "表揚", "競賽"]),
    ("投資", ["投資中小企業", "國發基金", "創投", "天使"]),
    ("補助", ["補助", "補貼", "獎勵金", "點數"]),
    ("培訓課程", ["課程", "培訓", "訓練", "研習", "網路大學校", "學院"]),
    ("輔導諮詢", ["輔導", "診斷", "諮詢", "顧問", "陪跑", "服務中心"]),
]

TITLE_WEIGHT = 3      # 計畫名稱裡出現的關鍵字，分數乘 3
MIN_SCORE = 2         # 分數低於這個就標「待人工分類」


def _score(text, keywords):
    return sum(text.count(k) for k in keywords)


def classify(title, sections):
    body = title + "\n" + "\n".join(f"{k} {v}" for k, v in (sections or {}).items())
    # 聯絡資訊不列入判斷，避免被單位名稱干擾
    body_for_cat = "\n".join(v for k, v in (sections or {}).items()
                             if not any(x in k for x in ("聯絡", "單位", "電話", "E-mail", "網站", "窗口")))

    scores = {}
    for code, (_, kws) in CATEGORIES.items():
        scores[code] = _score(title, kws) * TITLE_WEIGHT + _score(body_for_cat, kws)
    ranked = sorted(scores.items(), key=lambda x: -x[1])
    best_code, best = ranked[0]

    if best < MIN_SCORE:
        category, label, secondary = "unclassified", "待人工分類", []
    else:
        category, label = best_code, CATEGORIES[best_code][0]
        secondary = [c for c, s in ranked[1:] if s >= max(MIN_SCORE, best * 0.5)]

    rtype = "其他（多為政府推動計畫或資訊平台）"
    for name, kws in RESOURCE_TYPES:
        if _score(title, kws) or (name != "獎項選拔" and _score(body, kws) >= 2):
            rtype = name
            break

    return {
        "category": category,
        "categoryLabel": label,
        "secondaryCategories": [{"category": c, "categoryLabel": CATEGORIES[c][0]} for c in secondary],
        "resourceType": rtype,
        "categoryScores": scores,
    }


if __name__ == "__main__":
    # 測試：python classify.py grants_crawled.json
    import collections
    import sys
    d = json.load(open(sys.argv[1], encoding="utf-8"))
    cats, types = collections.Counter(), collections.Counter()
    for g in d["grants"]:
        r = classify(g["title"], g["sections"])
        cats[r["categoryLabel"]] += 1
        types[r["resourceType"]] += 1
    print(cats)
    print(types)
