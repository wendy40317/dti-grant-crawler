# 數位轉型學院｜政府補助爬蟲 — 交接說明

## 專案目的
每月（目前手動執行）到政府網站抓補助／輔導計畫資料，存進 SQLite，輸出 JSON，
未來用來更新數位轉型學院的補助媒合網站：https://kerokerolab.github.io/dti-grant-matcher/
（GitHub 專案 kerokerolab/dti-grant-matcher，網站讀的是 grants_rules.json，共 48 筆，
目前那個專案裡的 crawl_gov_grants.py 其實是把資料寫死在程式裡，沒有真的去抓網站。）


## 檔案
- `crawler.py`：爬蟲主程式，只用 Python 內建模組
- `classify.py`：依關鍵字對應到網站的 6 個分類（cloud_ai/rd_innov/training/smart_mfg/carbon/export_mkt），並判斷資源類型（補助/輔導/貸款/課程/獎項/投資/其他）；分數不足標 unclassified「待人工分類」
- `sources.json`：來源清單（中企署 9 個列表頁 type=sme_list、產發署 6 個類別頁 type=ida_list）
- `grants.sqlite`：資料庫，用來比對新增／變動／消失，不要隨便刪
- `grants_crawled.json`：輸出資料
- `report_日期.md`：每次執行的報告（新增、變動、消失、抓取問題）
- `raw_html/`：抓到的原始網頁，除錯用

## 執行
```
python crawler.py --limit 3        # 測試：每個來源只抓 3 筆
python crawler.py                  # 完整執行
python crawler.py --only 產發署     # 只跑特定來源
```

## 目前進度（2026-11-15）
- 中企署：改用 `<h3 class="subTitle">` + `<dt>/<dd>` 表格解析，24 筆測試全部有完整欄位。
- 產發署：原本 Windows 上 Python 3.13 報 SSL「Missing Subject Key Identifier」→ 已關閉 VERIFY_X509_STRICT（仍驗證憑證）。
  翻頁判斷曾誤跟「熱門點閱」連結 → 已改為路徑與參數必須相同。
  很多計畫頁沒有段落標題、只有一段說明文字 → 已新增「計畫說明」欄位。18 筆測試全部成功。
- 分類（2026-11-15）：完整執行 140 筆（產發署 95、中企署 45），已改為網站 6 分類。結果：研發 29、智慧製造 26、淨零 25、行銷 22、AI 19、待人工 12、培訓 7；資源類型「補助」只有 5 筆，65 筆是政府推動計畫/資訊平台。
  改關鍵字後執行 `python crawler.py --export-only`（或點 run_reclassify.bat）即可重新分類，不用重抓。
- 補助公告（2026-11-15）：新增 type=notice_list 來源：產發署補助資訊公告（cate=3868 最新、cate=3871 115年度）、中企署業務消息（list-tw-2275，標題過濾）、商發署訊息公告（publicList/2；publicList/1 是新聞，不要用）。
  每筆公告有 publishDate、deadlineDate（從「受理至115年12月21日止」等文字推算，民國轉西元）、statusHint（受理中/已截止/需人工確認）、attachments（申請須知 PDF）。
  第一次測試抓到 47 筆公告；產發署公告頁本身沒寫截止日（在 PDF 裡），所以多數是「需人工確認」。
  JSON 結構：notices（公告，依發布日期新到舊）＋ grants（計畫介紹）。
- 執行方式：使用者在 Windows 點兩下 `執行.bat`，選 1 完整更新／2 只抓公告／3 只重新分類。

- 新來源（2026-11-15）：勞發署（訓練補助計畫網、全球資訊網公告）、數產署、能源署、國貿署、臺北市產業發展獎勵、地方SBIR（新竹市、高雄市、澎湖縣）。執行.bat 選 4 只跑這些。
  公告頁改用「從標題那一行往下抓到回上一頁／點閱次數為止」取正文，存在 sections["公告內容"]；標題若是「最新消息」等欄目名稱，改用 h1~h3 或列表頁連結文字。
  截止日排除「執行期間／期程／開訓結訓」的日期，優先「受理／申請／收件」。
  勞發署 onjobtraining 的 7 個計畫頁內容是 JavaScript 載入，爬蟲抓不到，只留計畫名稱＋連結。
  JS 網站抓不到：國貿署展覽補助系統、DIGI+、臺南／臺東／金門 SBIR；環境部 SSL 錯誤、新竹縣 SBIR 403；屏東 SBIR 網址編碼問題先跳過。

- 網站同步（2026-11-15）：`site_sync.py`。執行.bat 選 5 = review：從 GitHub raw 下載網站目前的 grants_rules.json（存 網站資料/grants_rules_目前.json），
  和 grants_crawled.json 比對（網址相同、「」內名稱相似度、地方SBIR用縣市），產生 審核清單_日期.csv（Excel 開，第一欄填 Y）。
  動作：更新截止日、標為已截止、新增（網站沒有且受理中的公告，草稿存 網站資料/新增草稿.json）、參考（常態受理的計畫有新梯次，填 Y 會在截止文字後加「（目前梯次受理至…）」）。
  選 6 = apply：套用填 Y 的列，跑和網站 audit_grants_schema 相同的檢查（40 筆以上、必要欄位、maxSubsidyMan 1~10000、不能只放機關首頁），輸出 網站資料/grants_rules.json。
  網站（taiwan_grant_matcher.html）開啟時會 fetch ./grants_rules.json，所以只要把這個檔案上傳到 repo 就會更新。
  注意：網站 repo 的 update_portal_data.py 會用 crawl_gov_grants.py 裡寫死的 48 筆重建 grants_rules.json，跑它會蓋掉更新。

- GitHub（2026-11-30）：專案 wendy40317/dti-grant-crawler，公開網頁 https://wendy40317.github.io/dti-grant-crawler/（Pages 發布 main 的 /docs）。
  GitHub Actions 主機在國外，29 個來源有 24 個被政府網站擋（403／連不上），所以 workflow 已停用。
  改成在使用者 Windows 筆電執行：monthly_update.bat（git pull → crawler --no-save-html → site_sync review --no-open → build_public → 報告移到 報告/ → git push），
  Windows 工作排程 DTI-grant-monthly 每月 1 日 10:00，錯過會在開機後補跑。紀錄在 update_log.txt。
  build_public.py + public_template.html 產生公開網頁（補助公告／計畫總覽，計畫依標題去重，優先留產業競爭力發展中心總表那筆）。
- 新來源（2026-11-30）：type=assist_table 產業競爭力發展中心輔導資源總表（約 160 筆，表格有推動類型、適用對象、產業、服務面向、懶人包）；
  type=page 單一介紹頁（國科會、國發會地方創生、產業技術司科專、文策院、商發署 SIIR 等、數產署四個輔導頁、勞發署產投、產業競爭力輔導團），title 寫在 sources.json。
  content_hash 不含聯絡人／電話／頁面更新日期，Email 會還原 Cloudflare 加密。

- 補助媒合網站（2026-12-07）：Frank 要「企業填資本額／人數／產業／有無工廠，篩出適合的補助」，放在數位轉型學院官網。
  介面用使用者自己做的範例（原本放在別人的 kerokerolab/dti-grant-matcher，已搬進本專案，不再使用 kerokerolab）：
  docs/index.html = 媒合網站首頁（統編查詢、三問快篩、預估入袋、自動防雷攔截），開啟時讀 docs/grants_rules.json；docs/companies_db.json 是統編快取。
  docs/list.html = 補助公告總覽（build_public.py + public_template.html）。
  matcher/grants_rules_base.json = 人工寫好條件的補助（原本 48 筆），每月用審核頁（site_sync.py review/apply）更新截止日等。
  matcher_sync.py：base 原封不動 + 爬蟲資料（rules.py 判斷條件，rulesConfidence=auto，id 以 AUTO- 開頭，rules.unknown 列出判斷不出來的條件）→ docs/grants_rules.json。
  名稱含創育機構、公協會、活絡商圈、市集、社區、學界／法人科專、產學合作研究的不加入（不是給一般企業）。
  docs/index.html 有改：evaluateGrant 多了 largeOnly、maxCapitalMan；auto 的資源顯示在「更多可能符合的資源」區（預設只顯示補助，可切換類型），不進主要結果與預估入袋金額。
  rules_confirmed.json（網址為 key）可人工覆寫程式判斷的條件。

- 附件（2026-12-07）：attachments.py 讀公告附件（申請須知 PDF／docx／odt）找截止日與「每案最高補助」，不用 AI。
  PDF 需要 pypdf（安裝PDF套件.bat）；讀過的文字存在 attachment_text/（gitignore，同一網址不重讀）。
  crawler 在網頁沒寫截止日時用附件的截止日（deadlineFrom=附件），附件找到的金額存在 maxSubsidyMan；rules.py 判斷條件時也會看附件文字。
  縣市判斷：標題有縣市名→地方；標題或內文開頭提到中央部會、或標題有「轉知」→全國。
  sources.json 的 "disabled": true 可暫停來源（目前澎湖 SBIR 網站掛了）。

## 待辦
- 驗證商發署 publicList/2 公告抓取（剛修正網址）
- 截止日多在申請須知 PDF 裡，之後可考慮讀 PDF 文字（需安裝 pypdf）
- 每年 1 月把 sources.json 產發署年度公告 cate 換成新年度
- 決定如何轉成網站 grants_rules.json 的格式（網站需要產業、縣市、員工數等判斷條件，
  政府網頁多為文字描述，建議程式先抓、人工確認後再更新網站）
- 之後可再加來源：地方型 SBIR 總覽 sbir.sme.gov.tw/localcity、產業競爭力發展中心 assist.nat.gov.tw

## 注意
- 對政府網站請求間隔 1.5 秒，不要加快
- 中企署 www.sme.gov.tw 有時擋程式，程式會自動改用官方鏡像 wwwcdn.sme.gov.tw
- 截止日、金額只是文字中找到的提示，不能直接當正確資料發布
