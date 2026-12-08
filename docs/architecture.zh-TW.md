# 架構

系統分為兩個階段。
建置時，它把來源轉成證據連結、附帶本體新增內容（新的實體與連結）的概念目錄，以及已發布的發布版本。
提問時，一個小型執行框架把每個請求轉送到一個工具。回答工具先走單一計畫路徑，必要時改用代理迴圈。
兩個階段都在同一個 Python 伺服器處理程序中執行，使用私有的 PostgreSQL 與本機向量索引。

![概覽：建置時、提問時與一個問題](assets/overview.zh-TW.png)

*論文的圖 1。右側面板顯示一個示範問題，由一封信函及其修訂函回答。
當沒有任何回答有根據時，拒答會取代三個結果部分。*

架構的互動式導覽可在線上檢視：[English](https://ai-data-architecture.pages.dev/semantic-workspace/)、[簡體中文](https://ai-data-architecture.pages.dev/semantic-workspace/index.zh-hans.html)與[繁體中文](https://ai-data-architecture.pages.dev/semantic-workspace/index.zh-hant.html)。

## 建置時

```mermaid
flowchart LR
  S[來源<br/>文件、表單、通話] --> P[段落<br/>切分，以雜湊固定]
  G[給定<br/>資料表與語意模型] --> A
  P --> A[管線 A<br/>評分、候選清單、決策、防護、解析]
  A --> OA[(輸出 A<br/>證據連結)]
  OA --> B[管線 B<br/>錨定、歸納、合併、投票]
  G --> B
  B --> OB[(輸出 B<br/>概念目錄與<br/>新的實體與連結)]
  OB --> H{{人員<br/>核准、更正、拒絕}}
  H --> R[(發布版本<br/>Ossie 匯出)]
  P --> T[範本連結<br/>表單欄位]
  T --> OC[(資料表列<br/>確認之後)]
```

1. 擷取把每個來源轉成段落。請參閱[擷取](ingestion.md)。
2. 管線 A 為每個段落寫出證據連結。請參閱[管線 A](pipeline-a.md)。
3. 管線 B 讀取所有連結，並寫出概念目錄。請參閱[管線 B](pipeline-b.md)。
4. 由人員審核連結與概念，並發布一個發布版本。請參閱[審核與發布](review-and-release.md)。
5. 對已宣告的表單範本，由程式碼填入資料表列。請參閱[資料表列](output-c.md)。

需要閱讀判斷的選擇，由語言模型負責。程式碼檢查每個答案，並完成其餘工作。

## 提問時

```mermaid
flowchart LR
  Q[提問文字] --> RT{路由器<br/>程式碼規則}
  RT -->|寫入用語| W[寫入資料表<br/>先預覽，再確認]
  RT -->|X 是什麼意思| E[解釋術語<br/>概念、定義、段落]
  RT -->|連線、目標| C[連線<br/>寫入目標]
  RT -->|其他| AN[回答路徑]
  AN --> G1[把關] --> O[提供] --> PL[計畫<br/>模型呼叫 1] --> BI[綁定] --> F[事實<br/>受防護的 SQL]
  F --> RD[讀取<br/>模型呼叫 2] --> D[判定<br/>程式碼]
  D --> REP[回覆：狀態、事實、<br/>引用、結論]
  AN -.->|沒有最終答案| LP[代理迴圈<br/>最多 30 步]
  LP -.-> REP
```

路由器以程式碼為主；只有當規則無法補全一項操作請求時，才由模型協助，並由程式碼檢查模型的回覆。
它指定一個工具。它從不寫入。
單一計畫路徑會呼叫模型一到兩次。若它沒有給出最終答案，就在同一個時間限制內，執行最多 30 個唯讀工具步驟的代理迴圈。
每個數字都由程式碼計算，引用也由程式碼選出。
請參閱[提問](ask.md)。

## 元件

| 元件 | 模組 | 角色 |
| --- | --- | --- |
| 工作區伺服器 | `semantic_pipeline_v2/workspace_server.py` | HTTP 路由、工作階段、回應邊界上的遮罩、靜態 UI |
| 存取 | `access.py` | 示範帳號、授權、不可見的來源、工作階段 |
| 擷取 | `ocr.py`, `xfa.py`, `transcribe.py`, `chunk_index.py` | OCR、表單欄位、轉錄、段落與嵌入 |
| 管線 A | `evidence_links.py`, `interpreter.py`, `semantic_retrieval.py` | 候選檢索、模型決策、防護規則、實體鍵 |
| 管線 B | `concept_catalog.py`, `concept_induction.py` | 錨定、剩餘集歸納、合併、投票 |
| 更正 | `catalog_api.py`, `mapping_corrections.py` | 以附加資料表列記錄的人工更正 |
| 發布版本 | `publish.py` | 有版本的 Ossie 匯出 |
| 表單資料列 | `physical_mapping.py`, `xfa.py` | 來自表單範本與列印標籤的資料表列 |
| 回答路徑 | `answer_path.py`, `metric_sql.py`, `periods.py` | 計畫、綁定、受防護的 SQL、讀取、判定 |
| 提問執行框架 | `ask_router.py`, `ask_actions.py`, `answer_detail.py`, `ask_trace.py` | 路由器、寫入、事實控制代碼、進度追蹤 |
| 寫入目標 | `trino_target.py`, `iceberg_target.py`, `connections.py` | Trino 寫入、產生的 Spark 作業、連線設定 |
| 實體 360 | `entity_report.py` | 針對單一實體的一份報告，唯讀 |
| 遮罩 | `identifier_mask.py` | 在每個 JSON 回覆中遮罩受限識別碼 |
| UI | `docs/design/v2-workspace/` | 工作區外殼、頁面與字典 |

伺服器使用 Python 標準函式庫的 HTTP 伺服器。
它只接受同源請求。
在應用程式代理伺服器後方時，由部署設定指定公開主機。請參閱[部署](deployment.md)。

## 資料儲存

所有狀態都放在存放庫之外的一個狀態目錄下。

```mermaid
flowchart TB
  subgraph state["狀態目錄"]
    PG[(pgdata/<br/>私有 PostgreSQL)]
    subgraph ev["mapped-evidence/"]
      LC[(chunk-index/<br/>LanceDB)]
      EC[(embedding-cache/)]
    end
    CJ[connections.json<br/>僅擁有者可讀]
  end
  PG --- T1[每個資料集的事實資料表]
  PG --- T2[證據連結、目錄、發布版本]
  PG --- T3[帳號、工作階段、更正、表單資料列]
```

| 儲存 | 內容 |
| --- | --- |
| 私有 PostgreSQL（`pgdata/`） | 結構描述 `v2_facts_<dataset>` 中的結構化事實；`v2_evidence_links`；`v2_catalog_concept`；`v2_release`；`v2_physical_rows`；帳號與工作階段；更正 |
| LanceDB 區塊索引 | 每個區塊一列：文字、位置、標籤、範圍、向量 |
| 嵌入快取 | 以嵌入空間與文字雜湊為鍵的向量 |
| `connections.json` | 寫入目標設定，檔案權限 0600；機密資訊從不回傳 |

伺服器使用 `--pg-bin` 或 `V2_PG_BIN` 指定的二進位檔，啟動自己的 PostgreSQL。
鎖定檔可防止兩個處理程序使用同一個狀態目錄。
伺服器會拒絕使用不是由它建立的非空狀態目錄。

一個索引從不混用向量空間。
嵌入模型是 `mistral-embed`，維度為 1024。

## 外部服務

| 服務 | 用途 | 是否必要 |
| --- | --- | --- |
| Mistral | OCR、轉錄、嵌入、模型決策、歸納、回答計畫 | 擷取、建置與回答時需要 |
| Cloudera Lakehouse Engine (Trino) | 把資料表列直接寫入 Iceberg | 否 |
| Cloudera Data Engineering | 為 Iceberg 產生的 Spark 作業 | 否 |
| Semantic Hub | 發布版本匯出的目標格式 | 執行時不呼叫 |

Mistral 會收到每個已處理檔案的內容。
只使用你可以傳送給該模型提供者的資料。

## 模型

| 步驟 | 模型 |
| --- | --- |
| 嵌入 | `mistral-embed` |
| OCR | `mistral-ocr-latest`（預設） |
| 轉錄 | `voxtral-mini-latest`（預設） |
| 候選清單與決策（管線 A） | `mistral-small-latest`，提示詞 `shortlist-v2` 與 `interp-v3` |
| 歸納（管線 B） | `mistral-small-latest` |
| 合併確認（管線 B） | `mistral-medium-latest` |
| 回答計畫與讀取 | `mistral-small-latest`，可由 `V2_ANSWER_MODEL` 選擇 |

## 寫入規則

- 沒有預覽與人工確認，任何寫入都不會到達共用資料表。
- 確認需要預覽的指紋，以及一次性的核准。
- 來自提問的寫入僅限管理員。
- 回答結果寫入僅可插入的資料表，因此重新執行不會增加任何內容。
