"""
把爬蟲資料（grants_crawled.json）對到補助媒合網站的 grants_rules.json。

兩個步驟（執行.bat 選 5、6）：
  python site_sync.py review   產生「審核清單_日期.csv」，用 Excel 打開，要採用的在第一欄填 Y
  python site_sync.py apply    讀審核清單，產生新的 網站資料/grants_rules.json（上傳到 GitHub 就會更新網站）

網站目前的資料會先從 GitHub 下載到 網站資料/grants_rules_目前.json；下載失敗就用上次下載的那份。
只用 Python 內建模組。
"""

import csv
import difflib
import json
import re
import shutil
import sys
import urllib.request
import webbrowser
from datetime import datetime, date
from pathlib import Path

import crawler

HERE = Path(__file__).resolve().parent
SITE_DIR = HERE / "網站資料"
CURRENT_PATH = SITE_DIR / "grants_rules_目前.json"
DRAFTS_PATH = SITE_DIR / "新增草稿.json"
OUTPUT_PATH = SITE_DIR / "grants_rules.json"
CRAWLED_PATH = HERE / "grants_crawled.json"
SITE_RAW_URL = "https://raw.githubusercontent.com/kerokerolab/dti-grant-matcher/main/grants_rules.json"

CATEGORY_LABELS = {
    "cloud_ai": "01 AI 與雲端工具", "rd_innov": "02 企業研發創新", "training": "03 員工數位培訓",
    "smart_mfg": "04 智慧製造升級", "carbon": "05 淨零與智慧節能", "export_mkt": "06 數位行銷拓展",
}
COUNTIES = ["臺北市", "新北市", "基隆市", "桃園市", "新竹市", "新竹縣", "苗栗縣", "臺中市", "彰化縣", "南投縣",
            "雲林縣", "嘉義市", "嘉義縣", "臺南市", "高雄市", "屏東縣", "宜蘭縣", "花蓮縣", "臺東縣", "澎湖縣",
            "金門縣", "連江縣"]
# 網站檢查程式（crawl_gov_grants.py 的 audit_grants_schema）不接受的空泛首頁
BARE_HOMEPAGES = {"https://www.wda.gov.tw", "https://www.trade.gov.tw", "https://www.moeaea.gov.tw",
                  "https://www.moenv.gov.tw", "https://www.moea.gov.tw"}
REQUIRED_FIELDS = ["id", "title", "authority", "level", "category", "shortHighlight", "easyTag", "maxSubsidyMan",
                   "subsidyRatio", "difficulty", "easeWeight", "deadline", "urgencyWeight", "isExpired",
                   "officialUrl", "rules", "mutualExclusionNote", "checklist"]

CSV_COLUMNS = ["採用(填Y)", "動作", "網站ID", "補助名稱", "目前網站寫的", "建議改成", "依據（爬到的公告）",
               "公告連結", "最高補助(萬元)", "限中小企業(Y/N)", "員工上限(空白=不限)", "產業(製造/服務/都可)",
               "需工廠登記(Y/N)", "縣市(空白=全國)", "一句話重點", "說明"]

TODAY = date.today().isoformat()


def log(msg):
    print(msg, flush=True)


# ---------------------------------------------------------------- 讀資料

def load_site_rules():
    SITE_DIR.mkdir(exist_ok=True)
    try:
        log("下載網站目前的 grants_rules.json ...")
        req = urllib.request.Request(SITE_RAW_URL, headers={"User-Agent": crawler.HEADERS["User-Agent"]})
        with urllib.request.urlopen(req, timeout=30, context=crawler.SSL_CONTEXT) as r:
            data = json.loads(r.read().decode("utf-8"))
        if isinstance(data, list) and data:
            CURRENT_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            log(f"    下載成功，共 {len(data)} 筆")
            return data
    except Exception as e:
        log(f"    下載失敗（{e}），改用上次下載的檔案")
    if CURRENT_PATH.exists():
        return json.loads(CURRENT_PATH.read_text(encoding="utf-8"))
    sys.exit("找不到網站資料，請確認網路，或把網站的 grants_rules.json 放到「網站資料/grants_rules_目前.json」")


def load_crawled():
    if not CRAWLED_PATH.exists():
        sys.exit("找不到 grants_crawled.json，請先執行爬蟲（執行.bat 選 1）")
    d = json.loads(CRAWLED_PATH.read_text(encoding="utf-8"))
    return d.get("notices", []), d.get("grants", [])


# ---------------------------------------------------------------- 比對

def core_name(title):
    """取出計畫名稱的核心字串，用來比對：「」裡的文字優先，去掉年度、梯次、空白與標點。"""
    t = title or ""
    m = re.findall(r"[「『]([^」』]{4,})[」』]", t)
    if m:
        t = max(m, key=len)
    t = re.sub(r"\(.*?\)|（.*?）", "", t)
    t = re.sub(r"\d{2,4}\s*年度?|第\s*\S\s*梯次|上半年|下半年|申請須知|公告|受理|補\(捐\)助", "", t)
    t = re.sub(r"[\s　「」『』【】〔〕\[\]，,。、：:－\-—_~～!！?？]", "", t)
    return t


def norm_url(u):
    u = (u or "").strip().lower().rstrip("/")
    u = re.sub(r"^https?://(www\.|wwwcdn\.)?", "", u)
    return u.replace("rwdprojectview", "projectview")


def county_of(text):
    t = (text or "").replace("台", "臺")
    return next((c for c in COUNTIES if c in t), "")


def similarity(a, b):
    if not a or not b:
        return 0.0
    if len(a) >= 6 and len(b) >= 6 and (a in b or b in a):
        return 1.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def match_site_entry(item, site):
    """回傳 (網站那一筆, 分數)；沒有對到回傳 (None, 0)。"""
    urls = {norm_url(item.get("officialUrl")), norm_url(item.get("programWebsite"))} - {""}
    for s in site:
        if norm_url(s.get("officialUrl")) in urls or norm_url(s.get("secondaryUrl")) in urls:
            return s, 1.0
    it_title = item.get("title", "")
    it_core = core_name(it_title)
    # 地方型 SBIR：同縣市 + SBIR
    if "SBIR" in it_title.upper() or "地方產業創新研發" in it_title:
        c = county_of(it_title) or county_of(" ".join(item.get("foundIn", [])))
        for s in site:
            if s.get("level") == "local" and "SBIR" in s.get("title", "") and c and c in s.get("title", ""):
                return s, 0.95
    best, score = None, 0.0
    for s in site:
        sc = similarity(core_name(s.get("title", "")), it_core)
        if sc > score:
            best, score = s, sc
    return (best, score) if score >= 0.72 else (None, 0.0)


# ---------------------------------------------------------------- 建議內容

def roc(iso):
    y, m, d = iso.split("-")
    return f"{int(y) - 1911}年{int(m)}月{int(d)}日"


BATCH_TAG = re.compile(r"（目前梯次受理至([^）]*)）")


def base_deadline_text(t):
    """去掉程式加上的「（目前梯次受理至…）」，剩下網站原本的文字。"""
    return BATCH_TAG.sub("", t or "").strip()


def deadline_of_site(s):
    """網站上的截止文字如果寫了明確日期，回傳 YYYY-MM-DD；寫「常態受理」「每年4～6月」就回傳空字串。"""
    t = base_deadline_text(s.get("deadline", ""))
    d = crawler.find_deadline_date(t)
    if not d:
        m = re.search(r"(\d{4})/(\d{1,2})/(\d{1,2})", t)
        d = crawler.to_iso(*m.groups()) if m else ""
    return d


def is_recurring(s):
    return bool(re.search(r"每年|常態|隨到隨審|全年|年度預算|額滿|用罄", base_deadline_text(s.get("deadline", "")))) \
        and not deadline_of_site(s)


def urgency_for(deadline_iso):
    days = (date.fromisoformat(deadline_iso) - date.today()).days
    if days < 0:
        return 1
    return 10 if days <= 14 else 9 if days <= 30 else 8 if days <= 60 else 7


def amount_man(item):
    """從「最高補助 200 萬」「上限為新臺幣100萬元」找金額（萬元）；找不到回傳空字串。"""
    text = item.get("title", "") + "\n" + "\n".join(str(v) for v in (item.get("sections") or {}).values())
    vals = []
    for m in re.finditer(r"(?:最高|上限|至多|補助)[^\n。，]{0,15}?(\d[\d,]*(?:\.\d+)?)\s*(億|萬)", text):
        n = float(m.group(1).replace(",", ""))
        vals.append(n * 10000 if m.group(2) == "億" else n)
    vals = [v for v in vals if 0 < v <= 10000]
    return str(int(max(vals))) if vals else ""


def guess_sector(text):
    m, s = "製造" in text, any(k in text for k in ("服務業", "商業", "商圈", "零售", "餐飲"))
    return "製造" if m and not s else "服務" if s and not m else "都可"


def make_new_row(item):
    text = item.get("title", "") + "\n" + "\n".join(str(v) for v in (item.get("sections") or {}).values())
    county = county_of(item.get("title", "")) or (county_of(item.get("provider", "")) if "政府" in item.get(
        "provider", "") else "")
    if not county:
        county = county_of(" ".join(item.get("foundIn", []))) if any(
            k in " ".join(item.get("foundIn", [])) for k in ("地方SBIR", "臺北市")) else ""
    dl = item.get("deadlineDate", "")
    return {
        "動作": "新增",
        "網站ID": "",
        "補助名稱": item.get("title", ""),
        "目前網站寫的": "（網站沒有這筆）",
        "建議改成": f"{roc(dl)}截止" if dl else "依公告受理期間",
        "依據（爬到的公告）": f"{item.get('provider') or ''} 發布 {item.get('publishDate') or ''}".strip(),
        "公告連結": item.get("officialUrl", ""),
        "最高補助(萬元)": amount_man(item),
        "限中小企業(Y/N)": "Y" if "中小" in text else "N",
        "員工上限(空白=不限)": "",
        "產業(製造/服務/都可)": guess_sector(text),
        "需工廠登記(Y/N)": "Y" if "工廠登記" in text else "N",
        "縣市(空白=全國)": county,
        "一句話重點": "",
        "說明": "新增前請確認：最高補助、申請資格、一句話重點（網站卡片會顯示）",
    }


# ---------------------------------------------------------------- review

def review():
    site = load_site_rules()
    notices, programs = load_crawled()
    log(f"爬蟲資料：公告 {len(notices)} 筆、計畫 {len(programs)} 筆；網站 {len(site)} 筆")

    rows, drafts = [], {}
    matched_by_site = {}   # 網站ID -> [(公告, 分數)]
    unmatched_open = []
    for n in notices:
        s, sc = match_site_entry(n, site)
        if s:
            matched_by_site.setdefault(s["id"], []).append(n)
        elif n.get("statusHint") == "受理中" and n.get("resourceType") != "培訓課程":
            unmatched_open.append(n)

    # 1. 網站已有：截止日要更新、或已經過期
    for s in site:
        found = sorted(matched_by_site.get(s["id"], []), key=lambda x: x.get("publishDate") or "", reverse=True)
        site_dl = deadline_of_site(s)
        open_ones = [n for n in found if n.get("deadlineDate") and n["deadlineDate"] >= TODAY]
        if open_ones:
            n = min(open_ones, key=lambda x: x["deadlineDate"])      # 最近要截止的那一梯
            if is_recurring(s):
                # 網站寫的是「常態受理／每年固定時程」，通常不用改；想讓網站顯示目前梯次就填 Y
                rows.append({
                    "動作": "參考（目前有梯次受理中）", "網站ID": s["id"], "補助名稱": s["title"],
                    "目前網站寫的": s.get("deadline", ""),
                    "建議改成": f"{base_deadline_text(s.get('deadline', ''))}（目前梯次受理至{roc(n['deadlineDate'])}）",
                    "依據（爬到的公告）": n["title"], "公告連結": n.get("officialUrl", ""),
                    "說明": "填 Y 會把網站的截止文字改成「建議改成」的內容；不填就維持原樣",
                })
            elif n["deadlineDate"] != site_dl or s.get("isExpired"):
                rows.append({
                    "動作": "更新截止日", "網站ID": s["id"], "補助名稱": s["title"],
                    "目前網站寫的": s.get("deadline", "") + ("（已標過期）" if s.get("isExpired") else ""),
                    "建議改成": f"{roc(n['deadlineDate'])}截止",
                    "依據（爬到的公告）": n["title"], "公告連結": n.get("officialUrl", ""),
                    "說明": "官方公告有新的受理期限" + ("，並取消過期標記" if s.get("isExpired") else ""),
                })
            continue
        if s.get("isExpired"):
            continue
        tag = BATCH_TAG.search(s.get("deadline", ""))
        if tag and crawler.find_deadline_date("至" + tag.group(1)) < TODAY:
            rows.append({
                "動作": "更新截止日", "網站ID": s["id"], "補助名稱": s["title"],
                "目前網站寫的": s.get("deadline", ""), "建議改成": base_deadline_text(s.get("deadline", "")),
                "依據（爬到的公告）": "上次加上的「目前梯次」已經截止，這次沒有找到新梯次",
                "公告連結": s.get("officialUrl", ""), "說明": "改回網站原本的文字",
            })
            continue
        if site_dl and site_dl < TODAY:
            rows.append({
                "動作": "標為已截止", "網站ID": s["id"], "補助名稱": s["title"],
                "目前網站寫的": s.get("deadline", ""), "建議改成": "已截止",
                "依據（爬到的公告）": "網站寫的截止日已經過了", "公告連結": s.get("officialUrl", ""),
                "說明": "若官方已公告下一梯次，請改填「建議改成」為新的截止日，例如：115年12月31日截止",
            })
        elif found and is_recurring(s):
            n = found[0]
            if n.get("statusHint") == "已截止":
                rows.append({
                    "動作": "參考", "網站ID": s["id"], "補助名稱": s["title"],
                    "目前網站寫的": s.get("deadline", ""), "建議改成": "",
                    "依據（爬到的公告）": f"{n['title']}（{roc(n['deadlineDate'])}截止）",
                    "公告連結": n.get("officialUrl", ""),
                    "說明": "今年這一梯已截止；網站寫的是每年固定時程，不用改",
                })

    # 2. 網站沒有、目前受理中的新公告
    for n in sorted(unmatched_open, key=lambda x: x.get("deadlineDate") or ""):
        row = make_new_row(n)
        draft_id = "NEW-" + re.sub(r"\W", "", n.get("officialUrl", ""))[-24:].upper()
        row["網站ID"] = draft_id
        drafts[draft_id] = n
        rows.append(row)

    # 3. 參考：資源類型是「補助」、但網站沒有的計畫介紹頁
    for p in programs:
        if (p.get("resourceType") != "補助" or match_site_entry(p, site)[0]
                or p.get("title", "") in crawler.GENERIC_TITLES or p.get("title", "").endswith("網站")):
            continue
        rows.append({
            "動作": "參考（網站沒有的補助計畫）", "網站ID": "", "補助名稱": p.get("title", ""),
            "目前網站寫的": "（網站沒有這筆）", "建議改成": "",
            "依據（爬到的公告）": " / ".join(p.get("foundIn", [])), "公告連結": p.get("officialUrl", ""),
            "說明": "計畫介紹頁，沒有明確受理期間；要新增請等官方公告受理",
        })

    path = HERE / f"審核清單_{TODAY}.csv"
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=CSV_COLUMNS)
        w.writeheader()
        for r in rows:
            w.writerow({c: r.get(c, "") for c in CSV_COLUMNS})
    DRAFTS_PATH.write_text(json.dumps(drafts, ensure_ascii=False, indent=2), encoding="utf-8")

    page = write_review_page(rows, site, drafts, notices, programs)

    cnt = {}
    for r in rows:
        cnt[r["動作"]] = cnt.get(r["動作"], 0) + 1
    log("\n完成！")
    for k, v in cnt.items():
        log(f"  {k}：{v} 筆")
    log(f"\n審核頁面：{page.name}（已用瀏覽器打開）")
    log("  在頁面上勾選要採用的項目，按最下面「產生網站檔案」，就會下載新的 grants_rules.json。")
    log(f"  （也可以用 Excel 打開 {path.name}，第一欄填 Y，再選 6）")
    if "--no-open" not in sys.argv:
        try:
            webbrowser.open(page.resolve().as_uri())
        except Exception:
            pass


def write_review_page(rows, site, drafts, notices, programs):
    """產生可以在瀏覽器勾選的審核頁面（審核清單_日期.html），資料直接寫在頁面裡，不用連網。"""
    templates = {}
    for gid, item in drafts.items():
        row = next(r for r in rows if r.get("網站ID") == gid)
        templates[gid] = new_entry({**row, "最高補助(萬元)": "", "一句話重點": ""}, item)
    data = {
        "generatedAt": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "today": TODAY,
        "rows": [{c: r.get(c, "") for c in CSV_COLUMNS} for r in rows],
        "site": site,
        "drafts": templates,
        "programCount": len(programs),
        "notices": [{
            "title": n.get("title", ""), "url": n.get("officialUrl", ""), "status": n.get("statusHint", ""),
            "deadline": n.get("deadlineDate", ""), "publishDate": n.get("publishDate", ""),
            "source": (n.get("foundIn") or [""])[0], "categoryLabel": n.get("categoryLabel", ""),
        } for n in notices],
    }
    js = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    html = (HERE / "review_template.html").read_text(encoding="utf-8").replace("/*DATA*/null", js)
    page = HERE / f"審核清單_{TODAY}.html"
    page.write_text(html, encoding="utf-8")
    return page


# ---------------------------------------------------------------- apply

def read_review_csv():
    files = sorted(list(HERE.glob("審核清單_*.csv")) + list((HERE / "報告").glob("審核清單_*.csv")),
                   key=lambda p: p.name)
    if not files:
        sys.exit("找不到審核清單，請先執行.bat 選 5")
    path = files[-1]
    for enc in ("utf-8-sig", "cp950"):      # Excel 存檔有時會變成 Big5
        try:
            with open(path, encoding=enc, newline="") as f:
                return path, list(csv.DictReader(f))
        except UnicodeDecodeError:
            continue
    sys.exit(f"{path.name} 讀不出來，請用 Excel 另存為「CSV UTF-8」")


def yes(v):
    return str(v).strip().upper() in ("Y", "YES", "V", "O", "是", "1")


def new_entry(row, item):
    county = row.get("縣市(空白=全國)", "").strip().replace("台", "臺")
    sector = row.get("產業(製造/服務/都可)", "").strip()
    sectors = ["manufacturing"] if sector.startswith("製造") else ["service"] if sector.startswith("服務") \
        else ["service", "manufacturing"]
    cap = row.get("最高補助(萬元)", "").replace(",", "").strip()
    emp = row.get("員工上限(空白=不限)", "").strip()
    dl = item.get("deadlineDate", "")
    deadline_text = row.get("建議改成", "").strip() or (f"{roc(dl)}截止" if dl else "依公告受理期間")
    highlight = row.get("一句話重點", "").strip() or item.get("title", "")
    cat = item.get("category") if item.get("category") in CATEGORY_LABELS else "rd_innov"
    return {
        "id": row["網站ID"],
        "title": item.get("title", ""),
        "authority": item.get("authority") or item.get("provider") or "",
        "level": "local" if county else "central",
        "levelLabel": f"地方政府（{county}）" if county else "中央部會",
        "category": cat,
        "categoryLabel": CATEGORY_LABELS[cat],
        "shortHighlight": highlight,
        "easyTag": "🆕 新公告 · 受理中",
        "maxSubsidyMan": float(cap) if "." in cap else int(cap) if cap.isdigit() else 0,
        "perEmployeeCapMan": None,
        "subsidyRatio": "依申請須知規定",
        "difficulty": "中等（請參閱申請須知）",
        "easeWeight": 0.6,
        "deadline": deadline_text,
        "urgencyWeight": urgency_for(dl) if dl else 7,
        "isExpired": False,
        "officialUrl": item.get("officialUrl", ""),
        "secondaryUrl": (item.get("attachments") or [{}])[0].get("url", "") or item.get("officialUrl", ""),
        "rules": {
            "smeOnly": yes(row.get("限中小企業(Y/N)", "")),
            "maxEmployees": int(emp) if emp.isdigit() else None,
            "allowedOrgTypes": ["company", "business"],
            "allowedSectors": sectors,
            "requireFactoryReg": yes(row.get("需工廠登記(Y/N)", "")),
            "allowedCounties": [county] if county else ["ALL"],
            "mutexGroup": None,
        },
        "mutualExclusionNote": "詳細申請資格與互斥規定請以官方申請須知為準。",
        "checklist": [f"下載並詳閱「{a['name']}」" for a in (item.get("attachments") or [])[:3]]
                     or ["詳閱官方公告與申請須知"],
        "lastVerifiedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "sourceNotice": item.get("officialUrl", ""),
    }


def audit(grants):
    """和網站專案的 audit_grants_schema 相同的檢查，避免上傳後網站的檢查程式退件。"""
    errors, seen = [], set()
    if len(grants) < 40:
        errors.append(f"筆數只有 {len(grants)} 筆（網站要求 40 筆以上）")
    for g in grants:
        gid = g.get("id", "UNKNOWN")
        if gid in seen:
            errors.append(f"重複的 ID：{gid}")
        seen.add(gid)
        errors += [f"[{gid}] 缺少欄位 {f}" for f in REQUIRED_FIELDS if f not in g]
        if str(g.get("officialUrl", "")).strip().rstrip("/") in BARE_HOMEPAGES:
            errors.append(f"[{gid}] 官方連結不能只放機關首頁：{g['officialUrl']}")
        cap = g.get("maxSubsidyMan")
        if not isinstance(cap, (int, float)) or cap <= 0 or cap > 10000:
            errors.append(f"[{gid}] 最高補助(萬元) 要填 1～10000 的數字，目前是：{cap}")
    return errors


def apply():
    if not CURRENT_PATH.exists():
        sys.exit("找不到 網站資料/grants_rules_目前.json，請先執行.bat 選 5")
    site = json.loads(CURRENT_PATH.read_text(encoding="utf-8"))
    by_id = {s["id"]: s for s in site}
    drafts = json.loads(DRAFTS_PATH.read_text(encoding="utf-8")) if DRAFTS_PATH.exists() else {}
    path, rows = read_review_csv()
    log(f"讀取 {path.name}")
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    done, skipped = [], []

    for r in rows:
        if not yes(r.get("採用(填Y)", "")):
            continue
        act, gid, new_text = r.get("動作", ""), r.get("網站ID", "").strip(), r.get("建議改成", "").strip()
        if act == "新增":
            item = drafts.get(gid)
            if not item:
                skipped.append(f"{r.get('補助名稱')}：找不到草稿資料（請重新執行選 5）")
                continue
            if gid in by_id:
                skipped.append(f"{r.get('補助名稱')}：網站已經有這筆了")
                continue
            e = new_entry(r, item)
            site.append(e)
            by_id[gid] = e
            done.append(f"新增：{e['title']}")
            continue
        s = by_id.get(gid)
        if not s:
            skipped.append(f"{r.get('補助名稱')}：網站沒有 ID {gid}（「參考」類的不能直接套用）")
            continue
        if act == "標為已截止" and (not new_text or new_text.startswith("已截止")):
            s["isExpired"] = True
            s["urgencyWeight"] = 1
            done.append(f"標為已截止：{s['title']}")
        elif new_text:
            s["deadline"] = new_text
            dl = crawler.find_deadline_date(base_deadline_text(new_text))
            if BATCH_TAG.search(new_text):
                s["isExpired"] = False       # 常態受理的計畫，只是加註目前梯次
            elif dl:
                s["isExpired"] = dl < TODAY
                s["urgencyWeight"] = urgency_for(dl)
            done.append(f"更新截止日：{s['title']} → {new_text}")
        else:
            skipped.append(f"{r.get('補助名稱')}：「建議改成」是空的，沒有可套用的內容")
            continue
        s["lastVerifiedAt"] = now

    errors = audit(site)
    if errors:
        log("\n✗ 有問題，沒有產生檔案。請修正審核清單後再執行一次：")
        for e in errors:
            log("   - " + e)
        sys.exit(1)

    if OUTPUT_PATH.exists():
        shutil.copyfile(OUTPUT_PATH, SITE_DIR / f"grants_rules_備份_{datetime.now():%Y%m%d_%H%M%S}.json")
    OUTPUT_PATH.write_text(json.dumps(site, ensure_ascii=False, indent=2), encoding="utf-8")
    log(f"\n完成！套用 {len(done)} 筆，共 {len(site)} 筆，檢查通過。")
    for d in done:
        log("  ✓ " + d)
    for s in skipped:
        log("  ✗ 略過 " + s)
    log(f"\n新檔案：網站資料\\{OUTPUT_PATH.name}")
    log("把它上傳到 GitHub 專案 kerokerolab/dti-grant-matcher，取代原本的 grants_rules.json，網站就會更新。")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "review"
    {"review": review, "apply": apply}.get(cmd, review)()
