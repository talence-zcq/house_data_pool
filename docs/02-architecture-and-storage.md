# 02. 数仓架构、存储与调度方案

## 1. 核心架构原则：为什么上游可溯源，依然不能省掉 ODS？

在企业内部数仓中，上游业务库由本公司掌控（有 binlog 和历史快照）；但在外部互联网/官方开放数据链路中，**“可溯源”并不等于“可重放”**：

1. **上游滚动窗口与历史丢失风险**：例如新加坡 URA API 的 `PMI_Resi_Transaction` 和 `PMI_Resi_Rental` **仅保留最近约 3~5 年的滚动窗口**，过期数据会被滚出接口；外部网站也可能随时改版、调整字段或下线历史端点。**持续归档的 ODS 历史快照本身就是对外售卖的时间护城河。**
2. **口径变更与无损回刷（Backfill）**：初期在 CDM 中可能只抽取了部分字段；未来若发现解析 Bug，或付费客户要求补充原始 JSON 中的其他嵌套字段，只要 ODS 原样保留了原始报文，随时可重跑 CDM 全量回刷。
3. **对外交付的血缘自证**：对外出售数据或发布公开洞察时，保留 `ods_raw_file`、`fetch_time` 和官方来源标识，便于自查与客户核验。

> **落地准则**：ODS 必须保留，但要做到**极致轻量**——只做不可变原始落盘（压缩 JSON / 原始 Parquet），不在 ODS 阶段写复杂业务逻辑，把嵌套 JSON 打平（unnest）、去重与建模全部交给 CDM 层的 DuckDB 处理。

---

## 2. 技术栈选型：低成本单机湖仓一体

个人起步阶段严禁过度工程化（不搭 Hadoop / Hive / Spark / ClickHouse 集群），采用现代单机湖仓架构，初期成本几乎为零：

| 层次 | 初期方案（本地起步） | 成熟期平滑演进（上云/商业化） | 选型理由 |
| :--- | :--- | :--- | :--- |
| **采集与抽取** | Python（`httpx` / `requests` + 重试限流） | 保持不变 | 生态成熟，代码极简 |
| **ODS 原始存储** | 本地硬盘 Hive 风格分区目录（`.json.gz` / `.parquet`） | 同步至对象存储（阿里云 OSS / 腾讯云 COS / Cloudflare R2） | 几十 GB 每月存储费仅几元；R2 免出站流量费，天然适合打包成数据商品通过预签名链接交付客户 |
| **CDM 计算与建模** | **DuckDB** + SQL（可选接入 dbt） | 保持不变（DuckDB 可直接读写 S3/OSS/R2 上的 Parquet） | 完美贴合数仓 SQL 思维，单机 2 核 4G 即可秒级处理千万级数据，零集群运维 |
| **在线查询/API（按需）** | 初期不引入 | 同步核心 CDM 宽表至单机 PostgreSQL 或 Supabase / Neon | 仅当需要对外提供低延迟 API 或 Web 看板时再引入 |
| **元数据与审计** | 本地 `data/_meta/ingest_log.jsonl` | 升级为 SQLite / PG 审计表 | 记录每次同步时间、状态码、记录数与文件 SHA256 |

---

## 3. 本地 ODS / CDM 目录规范（兼容无缝上云）

本地 `data/` 目录已被 `.gitignore` 严格排除，采用标准 **Hive 分区目录规范**。未来迁移上云时只需执行一次 `rclone sync` / `ossutil cp`，下游 DuckDB SQL 只需替换路径前缀（本地路径 → `s3://bucket/`），业务逻辑零改动：

```text
data/
├── ods/
│   ├── sg_hdb/
│   │   ├── historical_csv/                         # 1990~2016 一次性冷存档
│   │   └── resale_flat_prices/
│   │       └── dt=YYYY-MM-DD/raw.parquet           # 2017 至今全量/增量快照
│   ├── sg_ura/
│   │   ├── pmi_resi_transaction/
│   │   │   └── dt=YYYY-MM-DD/batch=1.json.gz       # batch=1..4 原始嵌套 JSON
│   │   ├── pmi_resi_rental/
│   │   │   └── ref_period=26q3/dt=YYYY-MM-DD/raw.json.gz
│   │   ├── pmi_resi_rental_median/
│   │   │   └── dt=YYYY-MM-DD/raw.json.gz
│   │   └── pmi_resi_pipeline/
│   │       └── dt=YYYY-MM-DD/raw.json.gz
│   └── jp_mlit/
│       ├── xit002_cities/
│       │   └── dt=YYYY-MM-DD/area=13.json          # 13=东京都, 27=大阪府
│       └── xit001_transactions/
│           └── year=2025/quarter=1/area=13/dt=YYYY-MM-DD.json.gz
├── cdm/
│   ├── property_dw.duckdb                          # 本地主数仓文件
│   └── exports/                                    # 导出的标准 Parquet/CSV 交付包
└── _meta/
    └── ingest_log.jsonl                            # 采集审计日志（幂等与告警依据）
```

---

## 4. 增量 ODS 策略与定时调度方案

由于外部官方 API 多为“滚动窗口”或“时间分片”形态（而非业务库 binlog），按接口特性将 7 张 ODS 表拆为 **2 种增量模式** 与 **3 条低频调度任务**：

### 4.1 两种核心增量模式
| 增量模式 | 适用表 | ODS 落盘与 CDM 合并边界 |
| :--- | :--- | :--- |
| **模式 A：全量/窗口快照 + 指纹去重** | `sg_hdb`、`sg_ura/pmi_resi_transaction`、`rental_median`、`pipeline`、`jp_mlit/xit002_cities` | 单次全量总计 < 3.5 MB；每次拉取按 `dt=YYYY-MM-DD` 落快照（后续加 SHA-256 无变更跳过写盘）；**CDM DWD 层跨所有历史快照通过 `record_hash` 去重合并**，把滚出 URA 5 年窗口的老记录永久沉淀下来 |
| **模式 B：时间分片 + 回看窗口 (Lookback=2)** | `sg_ura/pmi_resi_rental`、`jp_mlit/xit001_transactions` | 历史冷季度（2 个季度前）首次回刷后永久封存；增量任务每次只拉 **「当季 + 上一季」** 防止官方延迟报税/登记补录漏数 |

### 4.2 三条低频调度任务矩阵（北京时间）
| 任务名 | 同步的表 | 推荐调度时间 | 增量运行方式 | 预计月增体积 |
| :--- | :--- | :--- | :--- | :--- |
| **`sync_sg_weekly`** | `sg_hdb` + `sg_ura/pmi_resi_transaction` | **每周六 08:00**（接住 URA 周二/五晚更新） | 全量快照（后续启用 SHA-256 无变化跳过） | ~12 MB/月 |
| **`sync_sg_monthly`** | `sg_ura/pmi_resi_rental` + `rental_median` + `pipeline` | **每月 17 日 08:00**（接住每月 15 日更新并留公假缓冲） | `pmi_resi_rental` 仅跑 `--rental-quarters 2` | ~1 MB/月 |
| **`sync_jp_monthly`** | `jp_mlit/xit001_transactions` + `xit002_cities` | **每月 5 日 08:00**（探测新季度，未发布 404 记 `empty`） | `XIT001` 仅探测最近 2 个季度 | ~2 MB/月 |

> 按上述节奏全年 ODS 增量合计不到 **200 MB**，且所有历史快照可永久留存。

### 4.3 定时任务演进路线与无人值守增强项
1. **上线无人值守前待补 4 项小增强**：SHA-256 无变更跳过写盘、日本脚本 `--lookback-quarters 2` 模式、ODS 有新数据才联动触发 `build_cdm.py`、以及运行摘要/异常 Webhook 告警（飞书/企微/邮件）。
2. **调度器分阶段选型**：
   * **本地起步期**：**Windows 任务计划程序（Task Scheduler）**（勾选“错过计划后开机自动补跑”）；若需兼顾每周自动产出公众号草稿，可配合 Antigravity `/schedule`；
   * **云端成熟期**：ODS 迁至 OSS / R2 后，将 3 条任务直接迁到免费的 **GitHub Actions Cron** 实现 7×24 无人值守。
