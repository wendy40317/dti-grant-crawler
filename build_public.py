"""
產生「補助公告總覽」頁 docs/list.html，資料來自 grants_crawled.json。
（網站首頁 docs/index.html 是補助媒合網站，資料由 matcher_sync.py 產生的 docs/grants_rules.json。）
執行：python build_public.py
"""

import json
import re
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
DOCS = HERE / "docs"


TYPE_LABEL = {"補助": "補助", "輔導諮詢": "輔導", "培訓課程": "人才培訓", "貸款融資": "融資",
              "獎項選拔": "獎項", "投資": "投資"}
SKIP_DESC_KEYS = ("聯絡", "電話", "網站", "窗口", "單位", "推動類型", "適用對象", "適用產業", "服務面向")


COUNTIES = ["臺北市", "新北市", "基隆市", "桃園市", "新竹市", "新竹縣", "苗栗縣", "臺中市", "彰化縣", "南投縣",
            "雲林縣", "嘉義市", "嘉義縣", "臺南市", "高雄市", "屏東縣", "宜蘭縣", "花蓮縣", "臺東縣", "澎湖縣",
            "金門縣", "連江縣"]


CENTRAL = re.compile(r"國家發展委員會|國發會|經濟部|勞動部|數位發展部|文化部|農業部|環境部|國科會|國家科學及技術委員會|"
                     r"衛生福利部|交通部|教育部|內政部|財政部|金融監督管理委員會|原住民族委員會|客家委員會")


def county_of(g):
    """地方政府的資源回傳縣市名稱；中央部會的回傳空字串（代表全國都適用）。
    地方政府網站轉載的中央計畫（例如臺北市網站上的國發會地方創生補助）不算地方限定。"""
    title = (g.get("title", "") or "").replace("台", "臺")
    c = next((c for c in COUNTIES if c in title), "")
    if c:
        return c
    body = " ".join(str(v) for v in (g.get("sections") or {}).values())[:300]
    if CENTRAL.search(title + " " + body) or re.search(r"轉知|轉發|轉貼", title):
        return ""
    for text in [g.get("authority", "")] + list(g.get("foundIn") or []):
        t = (text or "").replace("台", "臺")
        if "部" in t:          # 中央部會（經濟部、勞動部…）
            continue
        c = next((c for c in COUNTIES if c in t), "")
        if c:
            return c
    return ""


def norm_title(t):
    return re.sub(r"\(\d+/\d+\)|（\d+/\d+）|\s|「|」", "", t or "")


def dedupe(programs):
    """同一個計畫可能同時出現在機關網站和產業競爭力發展中心總表，只留一筆（優先留有分類標籤的）。"""
    out, seen = [], {}
    for p in sorted(programs, key=lambda x: 0 if x["target"] else 1):
        k = norm_title(p["title"])
        if k in seen:
            keep = seen[k]
            if not keep["desc"] and p["desc"]:
                keep["desc"] = p["desc"]
            continue
        seen[k] = p
        out.append(p)
    return out


def short_desc(sections, limit=110):
    for k, v in (sections or {}).items():
        if any(x in k for x in SKIP_DESC_KEYS):
            continue
        text = " ".join(str(v).split())
        text = re.split(r"\s推動類型\s", text)[0]          # 舊格式的總表說明，後面接的是欄位
        if re.search(r"下載次數|服務時間|服務專線|聯絡電話|電話[：:]", text[:80]):
            continue                                            # 聯絡資訊、附件清單，不是說明
        if text and not text.startswith(("（這個網站", "服務地址", "跳到主要內容", "主辦單位")):
            return text[:limit] + ("…" if len(text) > limit else "")
    return ""


def main():
    d = json.loads((HERE / "grants_crawled.json").read_text(encoding="utf-8"))
    sources = json.loads((HERE / "sources.json").read_text(encoding="utf-8"))["sources"]
    cat = lambda g: "" if g.get("category") == "unclassified" else g.get("categoryLabel", "")
    data = {
        "updated": (d.get("generatedAt") or datetime.now().strftime("%Y-%m-%d"))[:10],
        "since30": (datetime.now() - timedelta(days=30)).strftime("%Y-%m-%d"),
        "sourceCount": len([x for x in sources if not x.get("disabled")]),
        "notices": [{
            "title": n.get("title", ""), "url": n.get("officialUrl", ""), "authority": n.get("authority", ""),
            "status": n.get("statusHint", ""), "deadline": n.get("deadlineDate", ""),
            "publishDate": n.get("publishDate", ""), "category": cat(n), "county": county_of(n),
            "files": [{"name": a.get("name", ""), "url": a.get("url", "")} for a in (n.get("attachments") or [])[:4]],
        } for n in d.get("notices", [])],
        "programs": dedupe([{
            "title": g.get("title", ""), "url": g.get("officialUrl", ""), "authority": g.get("authority", ""),
            "category": cat(g) or "其他", "desc": short_desc(g.get("sections")),
            "type": TYPE_LABEL.get(g.get("resourceType", ""), "其他"),
            "target": (g.get("sections") or {}).get("適用對象", ""),
            "facet": (g.get("sections") or {}).get("服務面向", ""),
            "industry": (g.get("sections") or {}).get("適用產業", ""), "county": county_of(g),
            "files": [{"name": a.get("name", ""), "url": a.get("url", "")} for a in (g.get("attachments") or [])[:2]],
        } for g in d.get("grants", [])]),
    }
    js = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    html = (HERE / "public_template.html").read_text(encoding="utf-8").replace("/*DATA*/null", js)
    DOCS.mkdir(exist_ok=True)
    (DOCS / "list.html").write_text(html, encoding="utf-8")      # 首頁 index.html 是補助媒合網站
    (DOCS / ".nojekyll").write_text("", encoding="utf-8")
    print(f"補助公告總覽已產生：docs/list.html（公告 {len(data['notices'])} 筆、計畫 {len(data['programs'])} 筆）")


if __name__ == "__main__":
    main()
