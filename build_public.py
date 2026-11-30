"""
產生公開網頁 docs/index.html（給所有人看的補助資訊整理），資料來自 grants_crawled.json。
GitHub Pages 設定成發布 docs 資料夾，這個檔案就是網址打開看到的頁面。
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
        if text and not text.startswith("（這個網站"):
            return text[:limit] + ("…" if len(text) > limit else "")
    return ""


def main():
    d = json.loads((HERE / "grants_crawled.json").read_text(encoding="utf-8"))
    sources = json.loads((HERE / "sources.json").read_text(encoding="utf-8"))["sources"]
    cat = lambda g: "" if g.get("category") == "unclassified" else g.get("categoryLabel", "")
    data = {
        "updated": (d.get("generatedAt") or datetime.now().strftime("%Y-%m-%d"))[:10],
        "since30": (datetime.now() - timedelta(days=30)).strftime("%Y-%m-%d"),
        "sourceCount": len(sources),
        "notices": [{
            "title": n.get("title", ""), "url": n.get("officialUrl", ""), "authority": n.get("authority", ""),
            "status": n.get("statusHint", ""), "deadline": n.get("deadlineDate", ""),
            "publishDate": n.get("publishDate", ""), "category": cat(n),
            "files": [{"name": a.get("name", ""), "url": a.get("url", "")} for a in (n.get("attachments") or [])[:4]],
        } for n in d.get("notices", [])],
        "programs": dedupe([{
            "title": g.get("title", ""), "url": g.get("officialUrl", ""), "authority": g.get("authority", ""),
            "category": cat(g) or "其他", "desc": short_desc(g.get("sections")),
            "type": TYPE_LABEL.get(g.get("resourceType", ""), "其他"),
            "target": (g.get("sections") or {}).get("適用對象", ""),
            "facet": (g.get("sections") or {}).get("服務面向", ""),
            "files": [{"name": a.get("name", ""), "url": a.get("url", "")} for a in (g.get("attachments") or [])[:2]],
        } for g in d.get("grants", [])]),
    }
    js = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    html = (HERE / "public_template.html").read_text(encoding="utf-8").replace("/*DATA*/null", js)
    DOCS.mkdir(exist_ok=True)
    (DOCS / "index.html").write_text(html, encoding="utf-8")
    (DOCS / ".nojekyll").write_text("", encoding="utf-8")
    print(f"公開網頁已產生：docs/index.html（公告 {len(data['notices'])} 筆、計畫 {len(data['programs'])} 筆）")


if __name__ == "__main__":
    main()
