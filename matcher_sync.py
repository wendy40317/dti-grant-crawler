"""
把爬蟲資料併進補助媒合網站（docs/index.html）讀的 docs/grants_rules.json。

- matcher/grants_rules_base.json：人工寫好條件的補助（原本的 48 筆，每月審核後更新），原封不動保留（視為「已確認」）。
- 爬蟲抓到、網站還沒有的補助：用 rules.py 判斷條件，加上 "rulesConfidence": "auto"，
  id 以 AUTO- 開頭；每次執行都會重新產生（上次加的 AUTO- 會先移除）。
- 人工確認過的條件寫在 rules_confirmed.json（以網址為 key），會蓋過程式判斷。

執行：python matcher_sync.py
輸出：docs/grants_rules.json（monthly_update.bat 會自動上傳到 GitHub）
"""

import hashlib
import json
import re
import sys
from datetime import date, datetime
from pathlib import Path

import build_public
import rules
import site_sync

HERE = Path(__file__).resolve().parent
BASE_PATH = HERE / "matcher" / "grants_rules_base.json"
OUT_PATH = HERE / "docs" / "grants_rules.json"
CAT_CODES = {"cloud_ai", "rd_innov", "training", "smart_mfg", "carbon", "export_mkt"}
SECTOR_NAME = {"mfg": "manufacturing", "svc": "service"}
TYPE_TAG = {"補助": "🆕 補助", "輔導": "🧭 輔導資源", "人才培訓": "🎓 人才培訓", "融資": "💰 融資", "投資": "💰 投資",
            "獎項": "🏆 獎項"}


# 申請對象不是一般企業的資源（給創育機構、公協會、商圈組織、市集自治會、學校、研究法人等），不放進企業媒合
NOT_FOR_COMPANY = re.compile(r"創育機構|公協會|活絡商圈|商圈環境|(?<!雲)市集|社區|學界科技專案|學界科專|法人科技專案|法人科專|產學合作研究")


def roc_text(iso):
    y, m, d = iso.split("-")
    return f"{int(y) - 1911}年{int(m)}月{int(d)}日"


def auto_entry(g, is_notice):
    rtype = "補助" if is_notice else build_public.TYPE_LABEL.get(g.get("resourceType", ""), "")
    if not rtype:
        return None
    url = g.get("officialUrl", "")
    county = build_public.county_of(g)
    r = rules.infer(g, county)
    r.update(rules.load_confirmed().get(url, {}))
    confirmed = url in rules.load_confirmed()

    unknown = []
    if r["sme"] is None:
        unknown.append("企業規模")
    if r["sectors"] is None:
        unknown.append("產業別")
    dl = g.get("deadlineDate", "")
    amount = g.get("maxSubsidyMan") or site_sync.amount_man(g)     # 優先用申請須知裡的「每案最高補助」
    cat = g.get("category") if g.get("category") in CAT_CODES else "other"
    gid = "AUTO-" + hashlib.md5(url.encode("utf-8")).hexdigest()[:10].upper()
    return {
        "id": gid,
        "title": g.get("title", ""),
        "authority": g.get("authority", ""),
        "level": "local" if county else "central",
        "levelLabel": f"地方政府（{county}）" if county else "中央部會",
        "category": cat,
        "categoryLabel": g.get("categoryLabel", "") if cat != "other" else "其他資源",
        "shortHighlight": build_public.short_desc(g.get("sections"), 120) or g.get("title", ""),
        "easyTag": TYPE_TAG.get(rtype, rtype),
        "resourceType": rtype,
        "isNotice": is_notice,
        "maxSubsidyMan": int(amount) if amount else None,
        "amountEvidence": g.get("amountEvidence") or "",
        "perEmployeeCapMan": None,
        "subsidyRatio": "依申請須知",
        "difficulty": "請參閱申請須知",
        "easeWeight": 0.5,
        "deadline": f"{roc_text(dl)}截止" if dl else ("請見公告" if is_notice else "請見官方網頁"),
        "deadlineDate": dl,
        "urgencyWeight": site_sync.urgency_for(dl) if dl else 5,
        "isExpired": bool(dl and dl < date.today().isoformat()),
        "officialUrl": url,
        "secondaryUrl": (g.get("attachments") or [{}])[0].get("url", ""),
        "attachments": [{"name": a.get("name", ""), "url": a.get("url", "")} for a in (g.get("attachments") or [])[:3]],
        "rules": {
            "smeOnly": r["sme"] == "sme",
            "largeOnly": r["sme"] == "large",
            "maxEmployees": r["maxEmp"],
            "maxCapitalMan": r["maxCap"],
            "allowedOrgTypes": None,
            "allowedSectors": [SECTOR_NAME[s] for s in r["sectors"]] if r["sectors"] else None,
            "requireFactoryReg": bool(r["factory"]),
            "allowedCounties": [county] if county else ["ALL"],
            "mutexGroup": None,
            "unknown": [] if confirmed else unknown,
        },
        "rulesConfidence": "confirmed" if confirmed else "auto",
        # 系統判讀：補助類、金額與企業規模／產業都判斷得出來、而且還沒截止 → 放進網站主要清單（標示系統判讀、不計入金額）
        "autoPromote": bool(rtype == "補助" and amount and not unknown
                            and (bool(dl) or not is_notice) and not (dl and dl < date.today().isoformat())),
        "mutualExclusionNote": "本筆由程式自動整理，申請資格與互斥規定請以官方申請須知為準。",
        "checklist": [f"詳閱「{a['name']}」" for a in (g.get("attachments") or [])[:3]] or ["詳閱官方公告與申請須知"],
        "lastVerifiedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }


def main():
    site = json.loads(BASE_PATH.read_text(encoding="utf-8"))
    base = [s for s in site if not str(s.get("id", "")).startswith("AUTO-")]
    d = json.loads((HERE / "grants_crawled.json").read_text(encoding="utf-8"))
    candidates = [(n, True) for n in d.get("notices", []) if n.get("statusHint") != "已截止"] + \
                 [(g, False) for g in d.get("grants", [])]

    added, matched, skipped, seen = [], 0, [], set()
    for g, is_notice in candidates:
        if NOT_FOR_COMPANY.search(g.get("title", "")):
            skipped.append(g.get("title", ""))
            continue
        if site_sync.match_site_entry(g, base)[0]:
            matched += 1          # 網站已經有（人工寫好的），不重複加入
            continue
        e = auto_entry(g, is_notice)
        if not e:
            continue
        key = build_public.norm_title(e["title"])
        if key in seen:
            continue
        seen.add(key)
        added.append(e)

    merged = base + added
    OUT_PATH.parent.mkdir(exist_ok=True)
    OUT_PATH.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"完成！人工確認的 {len(base)} 筆（保留），爬蟲新增 {len(added)} 筆（程式初判），"
          f"另有 {matched} 筆爬蟲資料對應到人工確認的補助。")
    print(f"輸出：{OUT_PATH.relative_to(HERE)}，共 {len(merged)} 筆"
          f"（其中 {sum(1 for e in added if e.get('autoPromote'))} 筆系統判讀放進主要清單）")
    if skipped:
        print(f"另有 {len(skipped)} 筆申請對象不是一般企業，沒有加入：")
        for t in skipped:
            print("  - " + t)


if __name__ == "__main__":
    sys.exit(main())
