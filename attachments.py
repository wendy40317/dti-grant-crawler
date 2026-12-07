"""
讀公告附件（申請須知 PDF／Word／ODT）的文字，用來找截止日、補助金額和申請資格。

- 完全在本機執行，不使用 AI。
- PDF 需要 pypdf 套件（點「安裝PDF套件.bat」安裝一次）；沒裝的話會自動略過 PDF，其他功能照常。
- Word（.docx）和 ODT（.odt）用 Python 內建功能就能讀。
- 讀過的附件文字存在 attachment_text 資料夾，同一個檔案不會重複下載。
- 掃描成圖片的 PDF 讀不到文字（會記為空白，不影響其他資料）。
"""

import hashlib
import io
import re
import time
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
CACHE_DIR = HERE / "attachment_text"
MAX_BYTES = 20 * 1024 * 1024      # 超過 20MB 的附件不讀
MAX_CHARS = 30000                 # 每個附件最多保留的文字量
MAX_PER_ITEM = 2                  # 每筆公告最多讀幾個附件
PREFER = re.compile(r"申請須知|作業要點|徵件|須知|簡章|要點|辦法|說明|公告")
SKIP = re.compile(r"申請書|表單|切結|同意書|範本|格式|附表|簡報|提案書|計畫書|\.pptx?$|\.xlsx?$|\.ods$", re.I)

try:
    from pypdf import PdfReader          # noqa: F401
    HAS_PDF = True
except Exception:
    HAS_PDF = False


def _key(url):
    return hashlib.md5(url.encode("utf-8")).hexdigest()


def cached_text(url):
    p = CACHE_DIR / (_key(url) + ".txt")
    return p.read_text(encoding="utf-8") if p.exists() else None


def _kind(url, name, data=None):
    s = (url + " " + name).lower()
    if data is not None:
        if data[:4] == b"%PDF":
            return "pdf"
        if data[:2] == b"PK":
            try:
                names = zipfile.ZipFile(io.BytesIO(data)).namelist()
                if "word/document.xml" in names:
                    return "docx"
                if "content.xml" in names:
                    return "odt"
            except Exception:
                return ""
        return ""
    for ext in ("pdf", "docx", "odt"):
        if re.search(rf"\.{ext}\b|\({ext}\)|{ext}$", s):
            return ext
    return "unknown"


def _extract(data, kind):
    if kind == "pdf":
        if not HAS_PDF:
            return None
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(data))
        return "\n".join((page.extract_text() or "") for page in reader.pages[:40])
    if kind in ("docx", "odt"):
        z = zipfile.ZipFile(io.BytesIO(data))
        xml = z.read("word/document.xml" if kind == "docx" else "content.xml").decode("utf-8", "ignore")
        xml = re.sub(r"</w:p>|</text:p>|</text:h>", "\n", xml)
        return re.sub(r"<[^>]+>", "", xml)
    return ""


def _download(url, crawler):
    req = urllib.request.Request(url, headers=crawler.HEADERS)
    with urllib.request.urlopen(req, timeout=40, context=crawler.SSL_CONTEXT) as r:
        data = r.read(MAX_BYTES + 1)
    time.sleep(crawler.REQUEST_DELAY_SEC)
    return None if len(data) > MAX_BYTES else data


def pick(attachments):
    """挑最可能是申請須知的附件（PDF 優先）。"""
    cands = []
    for a in attachments or []:
        url, name = a.get("url", ""), a.get("name", "")
        if not url or SKIP.search(name):
            continue
        k = _kind(url, name)
        if k == "pdf" and not HAS_PDF:
            continue
        score = (2 if PREFER.search(name) else 0) + (1 if k == "pdf" else 0)
        cands.append((score, a))
    cands.sort(key=lambda x: -x[0])
    return [a for _, a in cands[:MAX_PER_ITEM]]


def fetch_texts(attachments, crawler, stats=None):
    """下載並讀取附件文字（讀過的直接用存檔），回傳合併後的文字。"""
    CACHE_DIR.mkdir(exist_ok=True)
    texts = []
    for a in pick(attachments):
        url = a["url"]
        t = cached_text(url)
        if t is None:
            try:
                data = _download(url, crawler)
                kind = _kind(url, a.get("name", ""), data) if data else ""
                t = _extract(data, kind) if kind else ""
                if t is None:            # PDF 但沒裝套件：不存檔，裝好後下次會讀
                    continue
                t = re.sub(r"[ \t　]+", " ", t)
                t = re.sub(r"\n\s*\n+", "\n", t).strip()[:MAX_CHARS]
                if stats is not None:
                    stats["read"] = stats.get("read", 0) + 1
            except Exception as e:
                t = ""
                if stats is not None:
                    stats.setdefault("failed", []).append(f"{a.get('name', '')}（{e}）")
            (CACHE_DIR / (_key(url) + ".txt")).write_text(t, encoding="utf-8")
        elif stats is not None:
            stats["cached"] = stats.get("cached", 0) + 1
        if t:
            texts.append(t)
    return "\n".join(texts)


def text_for(g):
    """給 rules.py／matcher_sync.py 用：只讀存檔，不上網。"""
    out = []
    for a in pick(g.get("attachments")):
        t = cached_text(a["url"])
        if t:
            out.append(t)
    return "\n".join(out)


AMOUNT = re.compile(r"(?:每案|每家|每一(?:企業|申請案?|案)|每件|單一(?:企業|案件|申請案))[^。\n]{0,25}?"
                    r"(?:最高|上限|至多|不超過|以不超過)[^。\n]{0,12}?(?:新臺幣|新台幣)?\s*(\d[\d,\.]*)\s*(億|萬)(?!元?以上)")
AMOUNT2 = re.compile(r"補助(?:金額|款|經費)?(?:上限|最高)[^。\n]{0,10}?(?:新臺幣|新台幣)?\s*(\d[\d,\.]*)\s*(億|萬)(?!元?以上)")
# 同一句要出現「補助/獎勵/補貼」才算，避免抓到「單價10萬元以上設備」之類
MONEY_WORD = re.compile(r"補助|獎勵|補貼|獎補助")
MIN_MAN = 20   # 低於 20 萬多半是門檻（例如設備單價），不是補助上限


def _sentence(text, m):
    a = max(text.rfind("。", 0, m.start()), text.rfind("\n", 0, m.start()), m.start() - 60)
    b = text.find("。", m.end())
    b = m.end() + 30 if b == -1 or b - m.end() > 30 else b
    return text[a + 1:b]


def max_subsidy_man(text, with_evidence=False):
    """從申請須知找「每案最高補助○○萬元」，回傳萬元（找不到回傳 None）。"""
    vals = []
    text = text or ""
    for pat in (AMOUNT2, AMOUNT):
        for m in pat.finditer(text):
            try:
                n = float(m.group(1).replace(",", ""))
            except ValueError:
                continue
            n = n * 10000 if m.group(2) == "億" else n
            sent = _sentence(text, m)
            if MIN_MAN <= n <= 10000 and MONEY_WORD.search(sent):
                vals.append((n, sent.strip()))
        if vals:
            break
    if not vals:
        return (None, None) if with_evidence else None
    n, ev = max(vals)
    return (int(n), ev[:80]) if with_evidence else int(n)
