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

## 4. 定时调度策略：先跑通，再按上游频率低频调度

由于官方房产数据天然属于**低频权威源**，切忌在脚本尚未验证前就盲目开启高频轮询：

### 推荐同步频率矩阵
| 数据源 | 上游官方更新频率 | 建议本地调度频率 |
| :--- | :--- | :--- |
| 新加坡 URA 私宅成交 (`PMI_Resi_Transaction`) | 每周二、周五晚 | **每周六跑 1 次** |
| 新加坡 HDB 组屋成交 (`data.gov.sg`) | 每日（增量温和） | **每周六与 URA 同步跑** |
| 新加坡 URA 私宅租金 (`PMI_Resi_Rental`) | 每月 15 日晚 | **每月 16 日跑 1 次** |
| 新加坡 URA 租金中位数 / 供应管线 | 每季度 | **每季度首月中旬跑 1 次** |
| 日本 MLIT 交易与成约价 (`XIT001`) | 每季度（年更 4 次） | **每月 1 日探测 1 次新季度** |

### 定时任务的 3 阶段演进
1. **MVP 验证期（当前）**：手动运行脚本完成历史全量回刷与字段验收，不挂定时任务。
2. **本地稳定期**：使用 **Windows 任务计划程序（Task Scheduler）** 按周执行 `sync_ods.py`，或使用 Agent 定时巡检完成“拉数 + 质检 + 起草本周公众号选题初稿”。
3. **云端无人值守期**：当 `data/ods` 迁移至对象存储（OSS/R2）后，把拉数任务迁到免费的 **GitHub Actions Cron**，彻底脱离本地电脑开机限制。
