# Scripts 目录说明

本目录存放 ODS 采集脚本、质量巡检脚本以及后续 CDM DuckDB 建模脚本。

## 目录结构

```text
scripts/
├── ods/
│   ├── fetch_sg_hdb.py          # [已上线] 拉取新加坡 data.gov.sg HDB 二手组屋全量 → Parquet
│   ├── fetch_sg_ura.py          # [已上线] 换取 URA v1 每日 Token 并拉取私宅成交/租金/中位数/管线 → .json.gz
│   ├── fetch_jp_mlit.py         # [已上线] 拉取日本国土交通省 XIT002 维表与 XIT001 交易数据 → .json.gz（填入 MLIT_API_KEY 即跑）
│   ├── sync_sg.py               # [已上线] 一键同步新加坡全部 ODS 数据源
│   ├── sync_all.py              # [已上线] 跨国统一 ODS 同步入口（新加坡 + 日本）
│   └── inspect_ods.py           # [已上线] 用 DuckDB 与 gzip 检查本地 ODS（SG + JP）行数、时间覆盖与字段样例
├── cdm/
│   ├── build_cdm.py             # [已上线] 驱动 DuckDB 构建 DIM/DWD/DWS、执行 PK/FK/官方对账质检并导出 Parquet
│   └── sql/
│       ├── 10_dim.sql           # [已上线] dim_fx_rate / dim_geo_area / dim_sg_property (新加坡统一房屋大维表)
│       ├── 20_dwd_sg.sql        # [已上线] 新加坡 5 张精表 + dwd_global_resi_txn 跨国统一交易视图
│       └── 30_dws_sg.sql        # [已上线] 公寓真实租售比榜 / 28邮区供需压力 / 26市镇组屋月度趋势
├── pipeline/
│   └── run_sg_weekly.py         # [已上线] 周更增量流水线：SHA-256去重ODS → 有更新重算CDM → 导出周报JSON指标
├── viz/
│   └── generate_sg_video_report.py # [已上线] 基于 DuckDB CDM 一键渲染 1080p 新加坡房价与性价比动态视频报告 (MP4 + 中文旁白)
├── utils/
│   └── io_logger.py             # [已上线] 原子落盘、DuckDB CSV→Parquet、SHA256 与 ingest_log.jsonl 审计
seeds/
├── dict_sg_district.csv         # 新加坡 28 邮区中英对照与地标标签
├── dict_sg_town.csv             # 新加坡 26 HDB 市镇中英对照
├── dict_property_type.csv       # 跨国物业大类/细类统一映射（含 SG + JP）
├── dict_sg_enum.csv             # 片区/交易类型/面积/组屋房型枚举翻译
├── dict_sg_hot_projects.csv     # 头部热门新加坡公寓公认中文名
└── dim_fx_rate.csv              # 跨国汇率基准表
tests/
└── test_ods_jp_mlit.py          # [已上线] 日本 MLIT 采集器单元测试（含 raw gzip / 404 空分区 / 幂等跳过校验）
```

## 快速运行（Windows PowerShell）

```powershell
# 1. 创建虚拟环境并安装依赖（国内推荐清华镜像加速）
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -i https://pypi.tuna.tsinghua.edu.cn/simple -r requirements.txt

# 2. 复制 .env.example 为 .env 并填入 URA_ACCESS_KEY / MLIT_API_KEY

# 3. 同步新加坡 HDB + URA 全部 ODS 底表（同日已拉取的分区会自动跳过，加 --force 强制覆盖）
.\.venv\Scripts\python.exe -m scripts.ods.sync_sg

# 4. 预览或同步日本 MLIT（默认东京 13 + 大阪 27 近 5 年，拿到 MLIT_API_KEY 后去掉 --dry-run）
.\.venv\Scripts\python.exe -m scripts.ods.fetch_jp_mlit --dry-run
.\.venv\Scripts\python.exe -m scripts.ods.fetch_jp_mlit --areas 13 27 26 40 --start-year 2021 --end-year 2026

# 5. 一键同步新加坡 + 日本
.\.venv\Scripts\python.exe -m scripts.ods.sync_all --countries sg jp

# 6. 校验 ODS 落盘数据行数、时间范围、Schema 样例与审计日志
.\.venv\Scripts\python.exe -m scripts.ods.inspect_ods

# 7. 构建 DuckDB CDM 数仓（DIM + DWD + DWS + 质检对账 + 导出标准 Parquet）
.\.venv\Scripts\python.exe -m scripts.cdm.build_cdm --export-parquet

# 8. 运行本地单元测试
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

