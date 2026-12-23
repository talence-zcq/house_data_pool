# Scripts 目录说明

本目录存放 ODS 采集脚本、质量巡检脚本以及后续 CDM DuckDB 建模脚本。

## 目录结构

```text
scripts/
├── ods/
│   ├── fetch_sg_hdb.py          # [已上线] 拉取新加坡 data.gov.sg HDB 二手组屋全量 → Parquet
│   ├── fetch_sg_ura.py          # [已上线] 换取 URA v1 每日 Token 并拉取私宅成交/租金/中位数/管线 → .json.gz
│   ├── sync_sg.py               # [已上线] 一键同步新加坡全部 ODS 数据源（支持按源筛选与幂等跳过）
│   ├── inspect_ods.py           # [已上线] 用 DuckDB 与 gzip 检查本地 ODS 行数、时间覆盖与字段样例
│   └── fetch_jp_mlit.py         # [待开发] 拉取日本国土交通省 XIT002 维表与 XIT001 交易数据（待 Key 审批）
├── cdm/
│   ├── build_cdm.py             # [待开发] 驱动 DuckDB 执行 DIM/DWD/DWS 建表与质检
│   └── sql/                     # [待开发] 分层 SQL 模型文件
└── utils/
    └── io_logger.py             # [已上线] 原子落盘、DuckDB CSV→Parquet、SHA256 与 ingest_log.jsonl 审计
```

## 快速运行（Windows PowerShell）

```powershell
# 1. 创建虚拟环境并安装依赖（国内推荐清华镜像加速）
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -i https://pypi.tuna.tsinghua.edu.cn/simple -r requirements.txt

# 2. 复制 .env.example 为 .env 并填入 URA_ACCESS_KEY

# 3. 一键同步新加坡 HDB + URA 全部 ODS 底表（同日已拉取的分区会自动跳过，加 --force 强制覆盖）
.\.venv\Scripts\python.exe -m scripts.ods.sync_sg

# 仅同步单个源或指定 URA 子表
.\.venv\Scripts\python.exe -m scripts.ods.sync_sg --sources hdb
.\.venv\Scripts\python.exe -m scripts.ods.fetch_sg_ura --datasets pmi_resi_transaction pmi_resi_pipeline

# 4. 校验落盘数据行数、时间范围、Schema 样例与审计日志
.\.venv\Scripts\python.exe -m scripts.ods.inspect_ods
```

