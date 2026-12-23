# Scripts 目录说明

本目录用于存放后续的 ODS 采集脚本、CDM DuckDB 建模 SQL 与公众号内容辅助脚本，规划结构如下：

```text
scripts/
├── ods/
│   ├── fetch_sg_hdb.py          # [待开发] 拉取新加坡 data.gov.sg HDB 二手组屋全量/增量
│   ├── fetch_sg_ura.py          # [待开发] 换取 URA 每日 Token 并拉取私宅成交/租金/管线
│   └── fetch_jp_mlit.py         # [待开发] 拉取日本国土交通省 XIT002 维表与 XIT001 交易数据
├── cdm/
│   ├── build_cdm.py             # [待开发] 驱动 DuckDB 执行 DIM/DWD/DWS 建表与质检
│   └── sql/                     # [待开发] 分层 SQL 模型文件
└── utils/
    └── io_logger.py             # [待开发] 分区落盘、gzip/parquet 写入与 _meta/ingest_log.jsonl 审计
```

> 运行所有脚本前，请确保仓库根目录已存在本地 `.env` 文件并配置好对应 API Key。
