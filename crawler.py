#!/usr/bin/env python3
"""
數位轉型學院｜政府補助資料爬蟲（手動版）

做的事：
  1. 依 sources.json 到政府網站的「列表頁」找出所有計畫
  2. 逐一打開計畫頁，抓下所有看得到的欄位
  3. 存進 SQLite（grants.sqlite），比對出「新增 / 有變動 / 消失」的計畫
  4. 輸出 grants_crawled.json（給網站用的資料）和 report_日期.md（給人檢查用）

使用方式（在這個資料夾裡執行）：
  python3 crawler.py              # 全部跑一次
  python3 crawler.py --limit 3    # 每個來源只抓前 3 筆（測試用）
  python3 crawler.py --only 數位轉型   # 只跑名稱含「數位轉型」的來源

只用 Python 內建模組，不需要另外安裝套件。
"""

import argparse
import hashlib
import html as htmllib
import json
import re
import sqlite3
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

import attachments
from classify import classify

HERE = Path(__file__).resolve().parent
DB_PATH = HERE / "grants.sqlite"
SOURCES_PATH = HERE / "sources.json"
OUTPUT_JSON = HERE / "grants_crawled.json"
RAW_DIR = HERE / "raw_html"

REQUEST_DELAY_SEC = 1.5   # 每次請求間隔，避免對政府網站造成負擔
TIMEOUT_SEC = 30
MAX_LIST_PAGES = 20       # 列表頁最多翻幾頁

HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"),
    "Accept": "text/html,application/xhtml+xml",
    "Accept-Language": "zh-TW,zh;q=0.9",
}

AUTHORITY_BY_TYPE = {
    "sme_list": "經濟部中小及新創企業署",
    "ida_list": "經濟部產業發展署",
}

FILE_LINK = re.compile(r"(?i)(\.(pdf|docx?|odt|ods|xlsx?|zip)($|[?#])|filepath\.DownloadFile|/files/\d+/|showPublicAttach/\d+|Download\.ashx\?|/File/Get/)")

# 計畫頁裡常見的段落標題；遇到這些字就當成新的欄位
SECTION_LABELS = [
    # 中企署
    "核心資源", "輔導內容", "申請條件", "聯絡窗口", "聯絡電話", "網站連結",
    "申請期間", "申請方式", "補助額度", "補助金額",
    # 產發署
    "計畫目的", "輔導對象", "輔導申請程序", "補助對象", "補助申請程序", "補助內容",
    "推廣對象", "推廣申請程序", "推廣內容", "計畫網站", "相關資源", "承辦單位", "委辦單位", "執行單位",
]

# 內容區的結束標記
END_MARKERS = ["點閱次數", "此訊息是否有幫助", "檔案下載"]

CLOSED_WORDS = ["已截止", "截止收件", "停止受理", "額滿", "經費用罄", "已結束"]

DEBUG_SAVE_HTML = True

# 憑證照常驗證，只關掉 Python 3.13 新增的「嚴格格式檢查」：
# 產發署等政府網站的憑證缺少 Subject Key Identifier 欄位，會被嚴格模式擋下。
SSL_CONTEXT = ssl.create_default_context()
if hasattr(ssl, "VERIFY_X509_STRICT"):
    SSL_CONTEXT.verify_flags &= ~ssl.VERIFY_X509_STRICT

FETCH_ERRORS = {}   # 網址 -> 抓不到的原因，寫進報告
ATT_STATS = {}      # 附件讀取統計（寫進報告）


# ---------------------------------------------------------------- 抓網頁

def log(msg):
    print(msg, flush=True)


def fetch(url):
    """抓一個網頁，回傳 (實際網址, html 文字)。失敗回傳 (url, None)。
    中企署 www 網址會擋程式，失敗時自動改用官方鏡像 wwwcdn。"""
    candidates = [url]
    if "://www.sme.gov.tw/" in url:
        candidates.append(url.replace("://www.sme.gov.tw/", "://wwwcdn.sme.gov.tw/"))

    last_err = None
    for cand in candidates:
        for attempt in range(2):
            try:
                req = urllib.request.Request(cand, headers=HEADERS)
                with urllib.request.urlopen(req, timeout=TIMEOUT_SEC, context=SSL_CONTEXT) as resp:
                    raw = resp.read()
                    charset = resp.headers.get_content_charset() or "utf-8"
                time.sleep(REQUEST_DELAY_SEC)
                try:
                    text = raw.decode(charset, errors="strict")
                except (UnicodeDecodeError, LookupError):
                    text = raw.decode("utf-8", errors="replace")
                save_raw(cand, text)
                return cand, text
            except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                last_err = e
                time.sleep(REQUEST_DELAY_SEC * (attempt + 1))
    log(f"    ✗ 抓不到：{url}（{last_err}）")
    FETCH_ERRORS[url] = str(last_err)
    return url, None


def save_raw(url, text):
    if not DEBUG_SAVE_HTML:
        return
    RAW_DIR.mkdir(exist_ok=True)
    name = re.sub(r"[^A-Za-z0-9]+", "_", url.split("://", 1)[-1])[:150] + ".html"
    (RAW_DIR / name).write_text(text, encoding="utf-8")


# ---------------------------------------------------------------- 解析工具

def html_to_lines(html):
    """把 HTML 轉成一行一行的純文字。"""
    h = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", html)
    h = re.sub(r"(?is)<!--.*?-->", " ", h)
    h = re.sub(r"(?i)<br\s*/?>", "\n", h)
    h = re.sub(r"(?i)</(p|div|li|h[1-6]|tr|dt|dd|section|article|ul|ol|table)>", "\n", h)
    h = re.sub(r"(?i)<(p|div|li|h[1-6]|tr|dt|dd)\b[^>]*>", "\n", h)
    h = re.sub(r"(?s)<[^>]+>", " ", h)
    h = htmllib.unescape(h)
    lines = []
    for line in h.split("\n"):
        line = re.sub(r"[ \t　\xa0]+", " ", line).strip()
        if line:
            lines.append(line)
    return lines


def extract_links(html, base_url):
    links = []
    for href in re.findall(r'(?i)href\s*=\s*["\']([^"\']+)["\']', html):
        href = htmllib.unescape(href.strip())
        if href.startswith(("javascript:", "mailto:", "#", "tel:")):
            continue
        links.append(urllib.parse.urljoin(base_url, href))
    return links


def page_title(html):
    m = re.search(r'(?is)<meta[^>]+property="og:title"[^>]+content="([^"]+)"', html) or \
        re.search(r"(?is)<title[^>]*>(.*?)</title>", html)
    if not m:
        return ""
    t = htmllib.unescape(re.sub(r"\s+", " ", m.group(1))).strip()
    return re.split(r"\s+[-|｜]\s+", t)[0].strip()


# 不是真正標題的通用字（網頁 <title> 只有欄目名稱時會出現）
GENERIC_TITLES = {"最新消息", "訊息公告", "公告", "新聞", "新聞稿", "活動訊息", "計畫介紹", "業務消息",
                  "本署新聞", "新聞與公告", "最新公告", "消息", "公告事項", "活動報報", "首頁", "內容", "公告訊息"}
SITE_NAME_RE = re.compile(r"(全球資訊網|網站|計畫網|資訊網|Administration|Ministry|^經濟部$|署$|局$|政府$)")
ANCHOR_TEXT = {}    # 網址 -> 列表頁上的連結文字（網頁本身標題不好用時拿來當標題）


def norm_text(t):
    return re.sub(r"[\s　\xa0]+", "", t or "")


def clean_title(raw):
    """把「標題｜欄目 - 網站名稱」整理成只剩標題；如果第一段就是欄目名稱，代表這個 <title> 沒有真正標題，回傳空字串。"""
    t = htmllib.unescape(re.sub(r"\s+", " ", raw or "")).strip()
    t = re.sub(r"^(.{2,30}?(?:網站|資訊網|計畫網|署|府))\s*-\s*", r"\1 | ", t)   # 「高雄市政府…網站-標題」
    segs = [x.strip() for x in re.split(r"\s*[|｜]\s*|\s+-\s+|\s*:::\s*", t) if x.strip()]
    segs = [x for x in segs if not (SITE_NAME_RE.search(x) and len(x) <= 40 and not re.search(r"[「【《]", x))]
    if not segs or segs[0] in GENERIC_TITLES:
        return ""
    return segs[0]


def best_title(html, list_title=""):
    """依序試：og:title／<title> 整理後的標題 → 頁面上的 h1~h3 → 列表頁的連結文字。"""
    for pat in (r'(?is)<meta[^>]+property="og:title"[^>]+content="([^"]+)"', r"(?is)<title[^>]*>(.*?)</title>"):
        m = re.search(pat, html)
        if m:
            t = clean_title(m.group(1))
            if t and len(t) >= 4:
                return t
    body = html[html.lower().find("<body"):] if "<body" in html.lower() else html
    for inner in re.findall(r"(?is)<h[1-3]\b[^>]*>(.*?)</h[1-3]>", body):
        t = " ".join(html_to_lines(inner)).strip()
        if len(t) >= 8 and t not in GENERIC_TITLES and not SITE_NAME_RE.search(t):
            return t
    return list_title or page_title(html)


def clean_anchor_text(t):
    t = re.sub(r"^\s*(\d{2,4}[-/.]\d{1,2}[-/.]\d{1,2})\s*", "", t or "").strip()
    t = re.sub(r"\s*(MORE|more|詳全文|閱讀更多|了解更多)\s*$", "", t).strip()
    if len(t) < 6 or len(t) > 120 or t.endswith(("...", "…")):
        return ""
    return t


# 公告內文的結束標記（要先抓到一段正文之後才算數，因為有些網站在正文上方就有「點閱次數」）
BODY_STOP = ["點閱次數", "此訊息是否有幫助", "回上一頁", "回列表", "回上頁", "相關圖片", "瀏覽人數", "瀏覽人次",
             "友善列印", "分享至", "上一則", "下一則", "上一筆", "下一筆", ":::", "回最上面", "回頁首"]
BODY_SKIP = re.compile(r"^(回上一頁|列印|share|分享|字級|發布日期|發佈日期|公告日期|上版日期|點閱次數|供稿單位|"
                       r"資料更新時間|更新日期|瀏覽次數|\d{2,4}[-/.]\d{1,2}[-/.]\d{1,2}$)")


def body_after_title(lines, title):
    """以標題那一行為起點往下抓正文。標題常出現好幾次（麵包屑、側欄、正文標題），
    取「最後一個後面接著真正正文」的位置。lines 請只放 <body> 的內容。回傳 (正文行, 標題所在行號)。"""
    nt = norm_text(title)
    if len(nt) < 4:
        return [], -1
    hits = [i for i, l in enumerate(lines)
            if norm_text(l) == nt or (nt in norm_text(l) and len(norm_text(l)) <= len(nt) + 20)]
    found = []
    for i in hits[-12:]:
        out, got_content = [], False
        for l in lines[i + 1:i + 400]:
            if got_content and any(m in l for m in BODY_STOP):
                break
            if norm_text(l) == nt or BODY_SKIP.search(l) or l == ":::":
                continue
            if not got_content and len(l) < 15 and not re.match(r"^[【〔(（一二三四五六七八九十\d]", l):
                continue          # 正文前面的選單、欄目名稱
            out.append(l)
            if len(l) >= 20:
                got_content = True
        out = cut_menu_run(out)
        if not looks_like_menu(out):
            found.append((out, i))
    if not found:
        return [], -1
    return found[-1]


def cut_menu_run(lines, run=8):
    """正文後面如果接著一長串短短的選單文字（頁尾網站地圖），從那裡切掉。"""
    n = 0
    for k, l in enumerate(lines):
        n = n + 1 if len(l) < 10 else 0
        if n >= run:
            return lines[:k - run + 1]
    return lines


def looks_like_menu(lines):
    """幾乎都是短短的選單文字、沒有任何一句完整句子 → 不是正文。"""
    if not lines:
        return True
    return not any(len(l) >= 30 for l in lines)


def match_label(line):
    """這一行如果是段落標題，回傳標題名稱（產發署會寫成「輔導對象 公司」，也算）。"""
    for lab in SECTION_LABELS:
        if line == lab or line.rstrip("：:") == lab:
            return lab
        if line.startswith((lab + "：", lab + ":")):
            return lab
        if line.startswith(lab) and len(line) <= len(lab) + 8:
            return lab
    return None


def clean_fragment(frag, base_url):
    """把一小段 HTML 轉成文字，保留裡面的連結網址。"""
    frag = decode_cf_emails(frag)
    links = []
    for href, text in re.findall(r'(?is)<a[^>]+href\s*=\s*["\']([^"\']+)["\'][^>]*>(.*?)</a>', frag):
        href = htmllib.unescape(href)
        if href.startswith(("javascript:", "#", "/cdn-cgi/")):
            continue
        links.append(urllib.parse.urljoin(base_url, href))
    text = "\n".join(html_to_lines(frag))
    for u in links:
        if u not in text:
            text += f"\n{u}"
    return text.strip()


def decode_cf_emails(frag):
    """政府網站用 Cloudflare 隱藏 email，這裡還原成真正的 email。"""
    def dec(m):
        hexs = m.group(2)
        key = int(hexs[:2], 16)
        return "".join(chr(int(hexs[i:i + 2], 16) ^ key) for i in range(2, len(hexs), 2))
    return re.sub(r'(?is)<(a|span)\b[^>]*data-cfemail="([0-9a-f]+)"[^>]*>.*?</\1>', dec, frag)


def parse_dl_page(html, url):
    """中企署格式：每個計畫是一個 <h3 class="subTitle"> 加上 <dt>欄位</dt><dd>內容</dd>。"""
    main = html
    m = re.search(r'(?is)class="mainContent"(.*?)(class="fatFooter"|</main>)', html)
    if m:
        main = m.group(1)
    parts = re.split(r'(?is)<h3[^>]*subTitle[^>]*>(.*?)</h3>', main)
    programs, attachments = [], []
    # parts = [前段, 名稱1, 內容1, 名稱2, 內容2, ...]
    for i in range(1, len(parts) - 1, 2):
        name = " ".join(html_to_lines(parts[i]))
        seg = parts[i + 1]
        if "檔案下載" in name:
            for href, title in re.findall(r'(?is)<a[^>]+href\s*=\s*["\']([^"\']+)["\'][^>]*title\s*=\s*["\']([^"\']*)["\']', seg):
                attachments.append({"name": title.replace("(另開新視窗)", ""),
                                    "url": urllib.parse.urljoin(url, htmllib.unescape(href))})
            continue
        fields = {}
        for dt, dd in re.findall(r'(?is)<dt[^>]*>(.*?)</dt>\s*<dd[^>]*>(.*?)</dd>', seg):
            key = " ".join(html_to_lines(dt))
            val = clean_fragment(dd, url)
            if key and val:
                fields[key] = val
        if fields:
            programs.append({"name": name, "fields": fields})
    tags = []
    m = re.search(r'(?is)class="tagBox2"(.*?)</ul>', html)
    if m:
        tags = [t for t in html_to_lines(m.group(1)) if t.strip("> ")]
    return programs, attachments, tags


def parse_detail(html, url):
    """解析單一計畫頁，盡量把能抓的都抓下來。"""
    html = decode_cf_emails(html)
    lines = html_to_lines(html)
    title = page_title(html)

    # 中企署這種「表格式」頁面，直接讀表格
    if re.search(r"(?i)<dt[\s>]", html):
        programs, attachments, tags = parse_dl_page(html, url)
        if programs:
            sections = {}
            for p in programs:
                for k, v in p["fields"].items():
                    sections[k if len(programs) == 1 else f"{p['name']}｜{k}"] = v
            main_text = "\n".join(f"{p['name']}\n" + "\n".join(f"{k}：{v}" for k, v in p["fields"].items())
                                  for p in programs)
            m = re.search(r"更新日期[：:\s]*(\d{4}[-/]\d{1,2}[-/]\d{1,2})", "\n".join(lines))
            update_date = m.group(1).replace("/", "-") if m else ""
            m = re.search(r"供稿單位[：:\s]*(\S+)", "\n".join(lines))
            website = ""
            mw = re.search(r"https?://\S+", sections.get("網站連結", "") or
                           next((v for k, v in sections.items() if k.endswith("網站連結")), ""))
            if mw:
                website = mw.group(0)
            return {
                "title": title, "url": url, "updateDate": update_date,
                "provider": m.group(1) if m else "", "website": website,
                "tags": tags, "programs": programs, "attachments": attachments,
                "sections": sections,
                "deadlineHint": find_deadline(main_text),
                "amountHint": find_amount(main_text),
                "statusHint": "可能已截止" if any(w in main_text for w in CLOSED_WORDS) else "需人工確認",
                "fullText": main_text[:6000],
            }

    # 主內容區：從「更新日期」或標題開始，到結束標記為止
    start = 0
    for i, l in enumerate(lines):
        if "更新日期" in l or (title and l == title):
            start = i
            break
    end = len(lines)
    first_label = next((i for i in range(start, len(lines)) if match_label(lines[i])), start)
    for i in range(first_label + 1, len(lines)):
        if any(m in lines[i] for m in END_MARKERS):
            end = i
            break
    body = lines[start:end]

    sections, current = {}, None
    # 第一個段落標題之前、沒有標題的說明文字（產發署很多計畫頁是這種寫法）
    intro = [l for l in lines[start + 1:first_label]
             if l != title and l not in ("⌕",) and "更新日期" not in l and len(l) > 1]
    if intro:
        sections["計畫說明"] = intro
    for l in body[first_label - start:]:
        lab = match_label(l)
        if lab:
            current = lab
            rest = l[len(lab):].strip(" ：:")
            sections.setdefault(current, [])
            if rest:
                sections[current].append(rest)
        elif current:
            sections[current].append(l)
    sections = {k: "\n".join(v).strip() for k, v in sections.items() if "\n".join(v).strip()}

    full_text = "\n".join(body)

    m = re.search(r"更新日期[：:\s]*(\d{4}[-/]\d{1,2}[-/]\d{1,2})", "\n".join(lines))
    update_date = m.group(1).replace("/", "-") if m else ""
    m = re.search(r"供稿單位[：:\s]*(\S+)", full_text)
    provider = m.group(1) if m else ""

    # 計畫官方網站：段落裡的網址，或「計畫網站」後面的第一個連結
    website = ""
    m = re.search(r"https?://[^\s，。）)]+", sections.get("網站連結", ""))
    if m:
        website = m.group(0)
    if not website:
        m = re.search(r'(?s)計畫網站.{0,400}?href\s*=\s*["\']([^"\']+)["\']', html)
        if m:
            website = urllib.parse.urljoin(url, htmllib.unescape(m.group(1)))

    return {
        "title": title or (body[0] if body else ""),
        "url": url,
        "updateDate": update_date,
        "provider": provider,
        "website": website,
        "sections": sections,
        "deadlineHint": find_deadline(full_text),
        "amountHint": find_amount(full_text),
        "statusHint": "可能已截止" if any(w in full_text for w in CLOSED_WORDS) else "需人工確認",
        "fullText": full_text[:6000],
    }


def find_deadline(text):
    """找文字裡跟截止、受理有關的日期，只是提示，需要人工確認。"""
    hits = []
    for m in re.finditer(r"(\d{2,3}|\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日", text):
        ctx = text[max(0, m.start() - 25): m.end() + 15]
        if re.search(r"截止|受理|止|期間|收件", ctx):
            hits.append(ctx.replace("\n", " ").strip())
    return hits[:3]


DATE_RE = r"(\d{2,4})\s*[年/.\-]\s*(\d{1,2})\s*[月/.\-]\s*(\d{1,2})\s*日?"


def to_iso(y, m, d):
    y, m, d = int(y), int(m), int(d)
    if y < 1911:
        y += 1911          # 民國年轉西元
    try:
        return datetime(y, m, d).strftime("%Y-%m-%d")
    except ValueError:
        return ""


def find_deadline_date(text):
    """找截止日（例如「受理至115年12月21日止」「115年10月30日截止」），回傳 YYYY-MM-DD。
    「執行期間至117年3月31日」這類計畫執行期程不算；有寫受理／申請／收件的日期優先，多個時取最晚的。"""
    found = []   # (日期, 前文)
    for m in re.finditer(r"(?:至|截止日?期?[：:]?\s*)" + DATE_RE, text):
        found.append((to_iso(*m.groups()), text[max(0, m.start() - 40):m.start()]))
    for m in re.finditer(DATE_RE + r"[^。\n，,]{0,8}?(?:止|截止)", text):
        found.append((to_iso(*m.groups()), text[max(0, m.start() - 40):m.start()]))
    for m in re.finditer(r"(\d{2,4})\s*年[^。\n年]{0,30}?至\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日", text):
        found.append((to_iso(*m.groups()), text[max(0, m.start() - 40):m.start()] + m.group(0)))
    skip = re.compile(r"執行期[間程]|計畫期[間程]|期程|開訓|結訓|履約|核銷|結案|完工")
    found = [(d, ctx) for d, ctx in found if d and not skip.search(ctx[-25:])]
    strong = [d for d, ctx in found if re.search(r"受理|申請|收件|徵件|截止|報名|提案", ctx)]
    dates = strong or [d for d, _ in found]
    return max(dates) if dates else ""


def status_from(deadline_date, text):
    if deadline_date:
        return "已截止" if deadline_date < datetime.now().strftime("%Y-%m-%d") else "受理中"
    if any(w in text for w in CLOSED_WORDS):
        return "可能已截止"
    return "需人工確認"


def parse_notice(html, url, list_title=""):
    """補助公告頁：在一般解析之外，再抓發布日期、附件、截止日。"""
    html = decode_cf_emails(html)
    d = parse_detail(html, url)
    lines = html_to_lines(html)
    all_text = "\n".join(lines)
    d["title"] = best_title(html, list_title) or d["title"]
    bpos = html.lower().find("<body")
    lines = html_to_lines(html[bpos:] if bpos >= 0 else html)     # 只看 <body>，避免抓到 <title>

    # 正文：從標題那一行往下抓到「回上一頁、點閱次數…」為止（各機關網站版面不同，這樣最通用）
    body, title_idx = body_after_title(lines, d["title"])
    if not body and list_title and list_title != d["title"]:
        body, title_idx = body_after_title(lines, list_title)
    if body:
        d["sections"] = {"公告內容": "\n".join(body)[:8000]}
        d["fullText"] = "\n".join(body)[:6000]
        d["deadlineHint"] = find_deadline(d["fullText"])
        d["amountHint"] = find_amount(d["fullText"])

    m = re.search(r"(?:發布|公告|發佈|上架|上版|刊登)(?:日期|時間)[：:\s]*" + DATE_RE, all_text)
    if m:
        d["publishDate"] = to_iso(*m.groups())
    else:
        if title_idx < 0:
            title_idx = next((i for i, l in enumerate(lines) if d["title"] and d["title"] in l), 0)
        date_pat = r"(\d{3,4})[/\-.](\d{1,2})[/\-.](\d{1,2})"
        m2 = next((re.search(date_pat, l) for l in lines[title_idx:title_idx + 6] if re.search(date_pat, l)), None)
        d["publishDate"] = (to_iso(*m2.groups()) if m2 else "") or d.get("updateDate", "")

    files, seen = [], set()
    for m in re.finditer(r'(?is)<a\b([^>]*?)href\s*=\s*["\']([^"\']+)["\']([^>]*)>(.*?)</a>', html):
        href, attrs, inner = m.group(2), m.group(1) + m.group(3), m.group(4)
        u = urllib.parse.urljoin(url, htmllib.unescape(href.strip()))
        t = " ".join(html_to_lines(inner))
        if not FILE_LINK.search(u) or u in seen or "績效評估" in t:
            continue
        seen.add(u)
        if len(t) <= 5 or re.match(r"(?i)^(pdf|odt|ods|docx?|xlsx?|zip)\b", t):
            mt = re.search(r'title\s*=\s*["\']([^"\']+)["\']', attrs)
            if mt:
                t = htmllib.unescape(mt.group(1))
                t = re.sub(r"^開啟|檔\(\w+\)$|[\[(（]另開新視窗[\])）]", "", t).strip()
        files.append({"name": t or u.rsplit("/", 1)[-1], "url": u})
    if files:
        d["attachments"] = files[:15]

    d["kind"] = "notice"
    dl = find_deadline_date(d["title"]) or find_deadline_date(d.get("fullText", ""))
    if not dl:
        # 「115年度…」標題＋內文只寫「徵件至 6/17」：用標題的年度補上年份
        my = re.search(r"(\d{3})\s*年度", d["title"])
        mm = re.search(r"(?:徵件|收件|申請|受理|報名)[^\n。]{0,6}?至\s*(\d{1,2})\s*/\s*(\d{1,2})", d.get("fullText", ""))
        if my and mm:
            dl = to_iso(my.group(1), mm.group(1), mm.group(2))
    d["deadlineDate"] = dl
    d["statusHint"] = status_from(dl, d["title"] + d.get("fullText", ""))
    return d


def find_amount(text):
    hits = []
    for m in re.finditer(r"(最高|上限|補助)[^\n。]{0,20}?(\d[\d,\.]*)\s*(萬|億)?元", text):
        hits.append(m.group(0).replace("\n", " "))
    return hits[:3]


# ---------------------------------------------------------------- 列表頁

DETAIL_PATTERNS = {
    "sme_list": re.compile(r"sme\.gov\.tw/article-tw-\d+-\d+$"),
    "ida_list": re.compile(r"PRO=project\.(?:rwd)?ProjectView&id=\d+"),
}


def normalize_detail_url(u, src_type):
    u = u.replace("://wwwcdn.sme.gov.tw/", "://www.sme.gov.tw/")
    if src_type == "ida_list":
        m = re.search(r"id=(\d+)", u)
        return f"https://www.ida.gov.tw/ctlr?PRO=project.ProjectView&id={m.group(1)}"
    return u


def extract_anchors(html, base_url):
    """回傳 [(網址, 連結文字)]。"""
    out = []
    for href, inner in re.findall(r'(?is)<a\b[^>]*href\s*=\s*["\']([^"\']+)["\'][^>]*>(.*?)</a>', html):
        href = htmllib.unescape(href.strip())
        if href.startswith(("javascript:", "mailto:", "#", "tel:")):
            continue
        out.append((urllib.parse.urljoin(base_url, href), " ".join(html_to_lines(inner))))
    return out


ASSIST_ROWS = {}    # 產業競爭力發展中心總表：計畫網址 -> 表格上的分類欄位
ASSIST_TYPE = {"補助": "補助", "輔導": "輔導諮詢", "人培": "培訓課程", "融資": "貸款融資", "獎項": "獎項選拔"}


def collect_assist_table(source):
    """產業競爭力發展中心「輔導資源查詢」：表格每列已經分好推動類型、適用對象、產業、服務面向。"""
    base = source["url"]
    found = []
    for page in range(1, source.get("max_pages", 20) + 1):
        url = f"{base}&nowPage={page}&pagesize=15"
        real_url, html = fetch(url)
        if html is None:
            if page == 1:
                FETCH_ERRORS[base] = FETCH_ERRORS.get(url, "")
            break
        rows = re.findall(r"(?is)<tr>\s*(<td[^>]*data-title=.*?)</tr>", html)
        new_rows = 0
        for row in rows:
            cells = {m.group(1): m.group(2) for m in
                     re.finditer(r'(?is)<td[^>]*data-title="([^"]+)"[^>]*>(.*?)</td>', row)}
            m = re.search(r'(?is)href="([^"]*xItem=\d+[^"]*)"', cells.get("計畫名稱", ""))
            if not m:
                continue
            u = urllib.parse.urljoin(real_url, htmllib.unescape(m.group(1)))
            if u in found:
                continue
            def cell(k):
                parts = re.split(r"(?i)<br\s*/?>|,|，", cells.get(k, ""))
                vals = [htmllib.unescape(re.sub(r"<[^>]+>", "", x)).strip() for x in parts]
                return "、".join(v for v in vals if v)
            att = []
            tag = re.search(r"(?is)<a\b[^>]*>", cells.get("計畫懶人包", ""))
            if tag:
                href = re.search(r'href="([^"]+)"', tag.group(0))
                name = re.search(r'title="([^"]*)"', tag.group(0))
                if href:
                    att = [{"name": htmllib.unescape(name.group(1)) if name else "計畫懶人包",
                            "url": urllib.parse.urljoin(real_url, htmllib.unescape(href.group(1)))}]
            ASSIST_ROWS[u] = {
                "title": " ".join(html_to_lines(cells.get("計畫名稱", ""))),
                "推動類型": cell("推動類型"), "適用對象": cell("適用對象"),
                "適用產業": cell("適用產業"), "服務面向": cell("服務面向"),
                "主辦單位": " ".join(html_to_lines(cells.get("主辦單位", ""))),
                "attachments": att,
            }
            found.append(u)
            new_rows += 1
        if not new_rows:
            break
    return found


ASSIST_LABELS = ["主辦單位", "推動類型", "適用對象", "適用產業", "服務面向", "服務內容", "聯絡窗口",
                 "承辦人", "聯絡電話", "E-mail", "計畫網址"]


def parse_assist(html, url, row):
    """總表的計畫頁：表格上的分類欄位 + 計畫頁的「主辦單位／說明／服務內容／聯絡窗口」。"""
    html = decode_cf_emails(html)
    bpos = html.lower().find("<body")
    lines = html_to_lines(html[bpos:] if bpos >= 0 else html)
    # 正文從「主辦單位 ○○」開始（後面幾行內會有「推動類型」），到「計畫網址」或頁尾為止
    start = next((i for i, l in enumerate(lines) if l.startswith("主辦單位")
                  and any(x.startswith("推動類型") for x in lines[i + 1:i + 8])), -1)
    parts = {}
    if start >= 0:
        cur = "主辦單位"
        for l in lines[start:start + 300]:
            if l.startswith(("服務地址", "回上一頁", "點閱次數")) or l in (":::", "/"):
                if l.startswith(("服務地址", "回上一頁", "點閱次數")):
                    break
                continue
            lab = next((x for x in ASSIST_LABELS if l.startswith(x)), None)
            if lab:
                cur = lab
                rest = l[len(lab):].strip(" ：:")
                parts.setdefault(cur, [])
                if rest:
                    parts[cur].append(rest)
            elif cur == "主辦單位" and parts.get("主辦單位"):
                parts.setdefault("計畫說明", []).append(l)
                cur = "計畫說明"
            else:
                parts.setdefault(cur, []).append(l)
    sections = {k: row[k] for k in ("推動類型", "適用對象", "適用產業", "服務面向") if row.get(k)}
    for k in ("計畫說明", "服務內容"):
        if parts.get(k):
            sections[k] = "\n".join(parts[k])[:6000]
    contact = [f"{k}：{' '.join(parts[k])}" for k in ("聯絡窗口", "承辦人", "聯絡電話", "E-mail") if parts.get(k)]
    if contact:
        sections["聯絡窗口"] = "\n".join(contact)
    website = ""
    m = re.search(r'(?s)計畫網址.{0,300}?href\s*=\s*["\']([^"\']+)["\']', html)
    if m:
        website = urllib.parse.urljoin(url, htmllib.unescape(m.group(1)))
    full = "\n".join(sections.get(k, "") for k in ("計畫說明", "服務內容"))
    return {
        "title": row["title"], "url": url, "updateDate": "", "provider": row.get("主辦單位", ""),
        "website": website, "sections": sections, "attachments": row.get("attachments", []),
        "tags": [t for k in ("推動類型", "適用對象", "服務面向") for t in row.get(k, "").split("、") if t],
        "assistType": ASSIST_TYPE.get(row.get("推動類型", "").split("、")[0], ""),
        "authority": row.get("主辦單位", ""),
        "deadlineHint": find_deadline(full), "amountHint": find_amount(full),
        "statusHint": "需人工確認", "fullText": full[:6000],
    }


def parse_single_page(html, url, source):
    """單一計畫介紹頁（type=page）：名稱用 sources.json 寫的，內容盡量抓正文。"""
    d = parse_detail(html, url)
    title = source.get("title") or d["title"]
    junk = not d["sections"] or looks_like_menu(list(d["sections"].values()))
    if junk:
        bpos = html.lower().find("<body")
        lines = html_to_lines(decode_cf_emails(html[bpos:] if bpos >= 0 else html))
        for t in (best_title(html), title):
            body, _ = body_after_title(lines, t)
            if body:
                d["sections"] = {"計畫說明": "\n".join(body)[:6000]}
                d["fullText"] = "\n".join(body)[:6000]
                break
    d["title"] = title
    if source.get("desc"):
        d["sections"] = {"簡介": source["desc"], **d["sections"]}
    return d


def s_name(source):
    return source.get("name", "").split("-", 1)[-1]


def collect_detail_urls(source):
    if source["type"] == "assist_table":
        return collect_assist_table(source)
    if source["type"] in ("page", "link"):
        return [source["url"]]
    """從列表頁（含分頁）找出所有計畫頁網址。
    公告類來源（type=notice_list）用 item_pattern 找連結，title_filter 過濾標題，max_pages 限制翻頁數。"""
    src_type = source["type"]
    pattern = re.compile(source["item_pattern"]) if source.get("item_pattern") else DETAIL_PATTERNS[src_type]
    title_ok = re.compile(source["title_filter"]) if source.get("title_filter") else None
    title_no = re.compile(source["title_exclude"]) if source.get("title_exclude") else None
    max_pages = source.get("max_pages", MAX_LIST_PAGES)
    start_url = source["url"]
    to_visit, visited, found = [start_url], set(), []

    while to_visit and len(visited) < max_pages:
        page = to_visit.pop(0)
        if page in visited:
            continue
        visited.add(page)
        real_url, html = fetch(page)
        if html is None:
            continue
        links = extract_links(html, real_url)
        for u, text in extract_anchors(html, real_url):
            if not pattern.search(u):
                continue
            if title_ok and not title_ok.search(text):
                continue
            if title_no and title_no.search(text):
                continue
            nu = normalize_detail_url(u, src_type)
            at = clean_anchor_text(text)
            if at and len(at) > len(ANCHOR_TEXT.get(nu, "")):
                ANCHOR_TEXT[nu] = at
            if nu not in found:
                found.append(nu)
        # 分頁：網址路徑相同、原本的參數都一樣，只多了 page 參數
        sp = urllib.parse.urlparse(start_url)
        start_q = dict(urllib.parse.parse_qsl(sp.query))
        for u in links:
            p = urllib.parse.urlparse(u)
            q = dict(urllib.parse.parse_qsl(p.query))
            page_keys = [k for k in q if k.lower() == "page"]
            if (p.netloc.replace("wwwcdn.", "www.") == sp.netloc.replace("wwwcdn.", "www.")
                    and p.path == sp.path and page_keys
                    and all(q.get(k) == v for k, v in start_q.items())):
                if u not in visited and u not in to_visit:
                    to_visit.append(u)
    return found


# ---------------------------------------------------------------- 資料庫

SCHEMA = """
CREATE TABLE IF NOT EXISTS grants (
    url            TEXT PRIMARY KEY,
    title          TEXT,
    authority      TEXT,
    sources        TEXT,      -- JSON: 從哪些來源頁找到
    categories     TEXT,      -- JSON
    data           TEXT,      -- JSON: parse_detail 的完整結果
    content_hash   TEXT,
    first_seen     TEXT,
    last_seen      TEXT,
    last_changed   TEXT,
    active         INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS runs (
    run_at     TEXT PRIMARY KEY,
    summary    TEXT
);
"""


def open_db():
    con = sqlite3.connect(DB_PATH)
    con.executescript(SCHEMA)
    return con


CONTACT_KEYS = ("聯絡", "單位", "窗口", "電話", "E-mail", "Email", "承辦")


def content_hash(d):
    """只看標題、內容段落、截止日、附件名稱；聯絡人、電話、頁面更新日期改了不算「變動」。"""
    secs = {k: v for k, v in (d.get("sections") or {}).items() if not any(c in k for c in CONTACT_KEYS)}
    key = json.dumps({"t": d.get("title"), "s": secs, "dl": d.get("deadlineDate", ""),
                      "a": sorted(a.get("name", "") for a in (d.get("attachments") or []))},
                     ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- 主流程

def run(args):
    global DEBUG_SAVE_HTML
    DEBUG_SAVE_HTML = not args.no_save_html

    sources = json.loads(SOURCES_PATH.read_text(encoding="utf-8"))["sources"]
    sources = [s for s in sources if not s.get("disabled")]      # 暫停的來源不抓
    if args.only:
        keys = [k.strip() for k in args.only.split(",") if k.strip()]
        sources = [s for s in sources if any(k in s["name"] for k in keys)]
    if not sources:
        log("找不到符合的來源。")
        return

    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    con = open_db()
    failures, ok_sources = [], []

    # 1. 收集所有計畫網址（同一計畫可能出現在多個列表頁）
    url_meta = {}
    for s in sources:
        log(f"▶ 列表頁：{s['name']}")
        urls = collect_detail_urls(s)
        if not urls and s["type"] == "notice_list" and not FETCH_ERRORS.get(s["url"]):
            log("    這次沒有符合條件的公告（正常）")
            ok_sources.append(s["name"])
            continue
        if not urls:
            reason = FETCH_ERRORS.get(s["url"])
            failures.append(f"{s['name']}：" + (f"連不上（{reason}）" if reason
                            else "列表頁有打開，但沒有找到任何計畫（可能版面改了）"))
            continue
        ok_sources.append(s["name"])
        if args.limit:
            urls = urls[: args.limit]
        log(f"    找到 {len(urls)} 筆")
        for u in urls:
            m = url_meta.setdefault(u, {"authority": s.get("authority") or AUTHORITY_BY_TYPE.get(s["type"], ""),
                                        "kind": "notice" if s["type"] == "notice_list" else "program",
                                        "generic": s["type"] == "program_list",
                                        "page_source": s if s["type"] in ("page", "link") else None,
                                        "sources": [], "categories": []})
            m["sources"].append(s["name"])
            if s.get("category") and s["category"] not in m["categories"]:
                m["categories"].append(s["category"])

    # 2. 逐一抓計畫頁、存資料庫
    new, changed, unchanged = [], [], 0
    total = len(url_meta)
    for i, (u, meta) in enumerate(url_meta.items(), 1):
        log(f"  [{i}/{total}] {u}")
        ps = meta.get("page_source") or {}
        if ps.get("type") == "link":
            # 網站擋程式或內容要開瀏覽器才看得到：不抓，用 sources.json 寫好的名稱和簡介
            html = ""
        else:
            real_url, html = fetch(u)
        if html is None:
            failures.append(f"計畫頁抓不到：{u}（{FETCH_ERRORS.get(u, '原因不明')}）")
            continue
        list_title = ANCHOR_TEXT.get(u, "")
        if meta["kind"] == "notice":
            d = parse_notice(html, u, list_title)
        elif u in ASSIST_ROWS:
            d = parse_assist(html, u, ASSIST_ROWS[u])
            meta["authority"] = d["authority"] or meta["authority"]
        elif ps.get("type") == "link":
            d = {"title": ps.get("title", s_name(ps)), "url": u, "updateDate": "", "provider": "", "website": "",
                 "sections": {"簡介": ps.get("desc", "")}, "deadlineHint": [], "amountHint": [],
                 "statusHint": "需人工確認", "fullText": ""}
        elif ps:
            d = parse_single_page(html, u, ps)
        else:
            d = parse_detail(html, u)
        if meta["kind"] == "program" and meta.get("generic"):
            # 其他機關的計畫列表（例如勞發署）：網頁標題常只有網站名稱，改用列表上的計畫名稱
            d["title"] = list_title or best_title(html) or d["title"]
            if re.search(r'(?is)id="(intro|content|main)"[^>]*>\s*</div>', html):
                d["sections"] = {"計畫說明": "（這個網站的計畫內容是網頁開啟後才用程式載入，爬蟲抓不到，請點官方連結查看）"}
                d["fullText"] = ""
        if meta["kind"] == "program":
            dl = find_deadline_date(d.get("fullText", ""))
            d["kind"], d["deadlineDate"] = "program", dl
            d["statusHint"] = status_from(dl, d.get("fullText", ""))
        # 讀附件（申請須知 PDF／Word）：補上網頁沒寫的截止日和補助金額
        if d.get("attachments"):
            att_text = attachments.fetch_texts(d["attachments"], sys.modules[__name__], ATT_STATS)
            if att_text:
                if not d.get("deadlineDate"):
                    adl = find_deadline_date(att_text)
                    if adl:
                        d["deadlineDate"], d["deadlineFrom"] = adl, "附件"
                        d["statusHint"] = status_from(adl, d["title"])
                amt, ev = attachments.max_subsidy_man(att_text, with_evidence=True)
                if amt:
                    d["maxSubsidyMan"] = amt
                    d["amountEvidence"] = ev
        label = ("[新補助公告] " if meta["kind"] == "notice" else "") + d["title"]
        if not d["sections"] and meta["kind"] == "program":
            failures.append(f"計畫頁沒解析出任何欄位（請看 raw_html）：{u}")
        h = content_hash(d)
        row = con.execute("SELECT content_hash, data FROM grants WHERE url=?", (u,)).fetchone()
        if row is not None:
            # 用同一套規則重算舊資料的指紋，判斷規則改了也不會誤報「變動」
            try:
                row = (content_hash(json.loads(row[1])), row[1])
            except Exception:
                pass
        payload = (d["title"], meta["authority"],
                   json.dumps(meta["sources"], ensure_ascii=False),
                   json.dumps(meta["categories"], ensure_ascii=False),
                   json.dumps(d, ensure_ascii=False))
        if row is None:
            con.execute("""INSERT INTO grants (title, authority, sources, categories, data, url,
                           content_hash, first_seen, last_seen, last_changed, active)
                           VALUES (?,?,?,?,?,?,?,?,?,?,1)""", payload + (u, h, now, now, now))
            new.append(label)
        else:
            if row[0] != h:
                changed.append(label)
                con.execute("UPDATE grants SET last_changed=? WHERE url=?", (now, u))
            else:
                unchanged += 1
            con.execute("""UPDATE grants SET title=?, authority=?, sources=?, categories=?, data=?,
                           content_hash=?, last_seen=?, active=1 WHERE url=?""",
                        payload + (h, now, u))
    con.commit()

    # 3. 這次沒出現的計畫標為消失（只限這次成功抓到的來源，限量測試時不做）
    removed = []
    if not args.limit and not args.only:
        for (u, title, srcs) in con.execute(
                "SELECT url, title, sources FROM grants WHERE active=1 AND last_seen<>?", (now,)).fetchall():
            if any(s in ok_sources for s in json.loads(srcs)):
                removed.append(title)
                con.execute("UPDATE grants SET active=0 WHERE url=?", (u,))
        con.commit()

    # 4. 輸出 JSON 與報告
    export_json(con, now)
    report = write_report(now, new, changed, removed, unchanged, failures)
    con.execute("INSERT OR REPLACE INTO runs VALUES (?,?)", (now, json.dumps(
        {"new": len(new), "changed": len(changed), "removed": len(removed),
         "unchanged": unchanged, "failures": len(failures)}, ensure_ascii=False)))
    con.commit()
    con.close()

    log("\n完成！")
    log(f"  新增 {len(new)}、變動 {len(changed)}、消失 {len(removed)}、無變化 {unchanged}、問題 {len(failures)}")
    log(f"  資料：{OUTPUT_JSON.name}")
    log(f"  報告：{report.name}（請先看這份再更新網站）")


def export_json(con, now):
    out = []
    for (url, title, authority, srcs, cats, data, first_seen, last_changed) in con.execute(
            """SELECT url, title, authority, sources, categories, data, first_seen, last_changed
               FROM grants WHERE active=1 ORDER BY authority, title"""):
        d = json.loads(data)
        cl = classify(title, d.get("sections", {}))
        out.append({
            "title": title,
            "authority": authority,
            "category": cl["category"],
            "categoryLabel": cl["categoryLabel"],
            "secondaryCategories": cl["secondaryCategories"],
            "resourceType": "補助公告" if d.get("kind") == "notice" else (d.get("assistType") or cl["resourceType"]),
            "kind": d.get("kind", "program"),
            "publishDate": d.get("publishDate", ""),
            "deadlineDate": d.get("deadlineDate", ""),
            "deadlineFrom": d.get("deadlineFrom", ""),
            "maxSubsidyMan": d.get("maxSubsidyMan"),
            "amountEvidence": d.get("amountEvidence"),
            "sourceCategories": json.loads(cats),
            "officialUrl": url,
            "programWebsite": d.get("website", ""),
            "pageUpdateDate": d.get("updateDate", ""),
            "provider": d.get("provider", ""),
            "statusHint": d.get("statusHint", ""),
            "deadlineHint": d.get("deadlineHint", []),
            "amountHint": d.get("amountHint", []),
            "tags": d.get("tags", []),
            "programs": d.get("programs", []),
            "sections": d.get("sections", {}),
            "attachments": d.get("attachments", []),
            "foundIn": json.loads(srcs),
            "firstSeen": first_seen,
            "lastChanged": last_changed,
            "lastVerifiedAt": now,
        })
    notices = sorted([g for g in out if g["kind"] == "notice"],
                     key=lambda g: g["publishDate"], reverse=True)
    programs = [g for g in out if g["kind"] != "notice"]
    OUTPUT_JSON.write_text(json.dumps({"generatedAt": now, "count": len(out),
                                       "noticeCount": len(notices), "programCount": len(programs),
                                       "notices": notices, "grants": programs},
                                      ensure_ascii=False, indent=2), encoding="utf-8")
    return out


def write_report(now, new, changed, removed, unchanged, failures):
    path = HERE / f"report_{now[:10]}.md"

    def block(title, items):
        if not items:
            return f"## {title}（0）\n\n無\n"
        return f"## {title}（{len(items)}）\n\n" + "\n".join(f"- {x}" for x in items) + "\n"

    att = (f"附件（申請須知）：這次新讀 {ATT_STATS.get('read', 0)} 個、沿用存檔 {ATT_STATS.get('cached', 0)} 個"
           + ("" if attachments.HAS_PDF else "；**尚未安裝 PDF 套件，PDF 附件沒有讀取（請點「安裝PDF套件.bat」）**")
           + "\n\n")
    text = (f"# 補助資料更新報告｜{now}\n\n"
            f"無變化：{unchanged} 筆\n\n" + att
            + block("新增的計畫（請確認是否要加進網站）", new) + "\n"
            + block("內容有變動的計畫（請確認金額、截止日）", changed) + "\n"
            + block("這次沒找到的計畫（可能已下架）", removed) + "\n"
            + block("抓取問題", failures + [f"附件讀不到：{x}" for x in ATT_STATS.get("failed", [])]) + "\n"
            + "> 截止日與金額是程式從文字中找出的提示，上網站前請以官方頁面為準。\n")
    path.write_text(text, encoding="utf-8")
    return path


def main():
    p = argparse.ArgumentParser(description="政府補助資料爬蟲")
    p.add_argument("--limit", type=int, default=0, help="每個來源只抓前 N 筆（測試用）")
    p.add_argument("--only", default="", help="只跑名稱包含這個字的來源")
    p.add_argument("--no-save-html", action="store_true", help="不要存原始網頁")
    p.add_argument("--export-only", action="store_true",
                   help="不上網抓，只用資料庫重新分類、重新輸出 JSON")
    args = p.parse_args()
    if args.export_only:
        import collections
        con = open_db()
        out = export_json(con, datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        con.close()
        log(f"已重新輸出 {len(out)} 筆到 {OUTPUT_JSON.name}")
        for k, v in collections.Counter(g["categoryLabel"] for g in out).most_common():
            log(f"  {k}：{v}")
        log("資源類型：")
        for k, v in collections.Counter(g["resourceType"] for g in out).most_common():
            log(f"  {k}：{v}")
        return
    try:
        run(args)
    except KeyboardInterrupt:
        log("\n已中斷。")
        sys.exit(1)


if __name__ == "__main__":
    main()
