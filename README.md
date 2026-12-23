# House Data Pool — 海外官方公开房产数仓与经验库

> 一个由数仓工程师从零搭建的**海外官方公开房产数据资产池**与**工程经验知识库**。
>
> 核心目标：**低成本沉淀合法合规的 `ODS -> CDM` 数据资产**，一鱼两吃——日常作为**公众号数据洞察**的稳定信息源（内容获客），未来直接对外售卖标准化数据集并承接定制化 `ADS` 分析服务。

---

## 1. 整体架构一览

```text
[官方开放数据源]               [ODS 极简存档层]             [CDM 核心资产层]             [双轮消费层]
├─ 新加坡 URA API (私宅)  ──▶  本地 Hive 分区目录     ──▶   DuckDB + SQL/dbt      ──▶  1) 公众号日/周更洞察
├─ 新加坡 Data.gov.sg(HDB)     (原始 .json.gz /             ├─ DIM 公共维度表              (免费展示数据价值)
└─ 日本 MLIT API (交易/GIS)     .parquet 不可变归档)         ├─ DWD 标准明细事实表     ──▶  2) 对外数据售卖 & 定制 ADS
                               ▲ 未来零改动同步至            └─ DWS 轻度汇总与异动表         (数据包 / 推送 / BI看板)
                                 OSS / COS / R2
```

---

## 2. 知识库文档导航

本项目不仅存放后续采集与建模代码，也将整个从 0 到 1 的选型思考、合规边界、接口接入与避坑复盘沉淀为结构化经验库：

| 文档 | 核心内容 |
| :--- | :--- |
| [01. 商业策略与领域选品决策](docs/01-strategy-and-domain-selection.md) | 个人数仓变现闭环、为何避开国内二手房中介爬数、海外 4 国官方源横向对比与 2 大商用版权雷区 |
| [02. 数仓架构、存储与调度方案](docs/02-architecture-and-storage.md) | 为何外部可溯源仍必须留 ODS、本地湖仓一体（Parquet + DuckDB）及无缝上云规范、低频调度策略 |
| [03. 数据源接入与注册避坑手册](docs/03-data-sources-and-onboarding.md) | 新加坡 URA / HDB 与日本 MLIT 接口规格、免费 Key 注册实操避坑（403/验证码/校验规则）与商用署名条款 |
| [04. CDM 建模蓝图与变现出口](docs/04-cdm-modeling-blueprint.md) | 跨国统一 DIM/DWD/DWS 设计、日本“轨交+防坑”与新加坡“真实租售比”核心指标、公众号选题与 ADS 交付 |
| [05. 搭建日志与避坑经验库](docs/05-operations-and-lessons-learned.md) | 里程碑推进记录、真实踩坑复盘清单与持续维护规范 |
| [06. 新加坡地理分布与房价划分指南](docs/06-singapore-geography-and-pricing-guide.md) | 国内一线城市类比视角的新加坡方位地图、CCR/RCR/OCR 三环、5 大板块、28 邮区与 4 大定价维度 |

---

## 3. 项目路线图（Roadmap）

- [x] **Phase 0：战略与架构定型** — 确定「海外官方公开房产库」切口，锁定第一阶段「新加坡 + 日本」，明确商用合规红线与本地湖仓目录规范
- [x] **Phase 1.1：新加坡 URA AccessKey 注册完成** — 完成官方表单注册并本地安全归档至 `.env`
- [x] **Phase 1.2：建立工程知识经验库** — 沉淀全套设计文档、避坑记录与项目脚手架至本仓库
- [x] **Phase 1.3：新加坡 ODS 采集跑通（HDB + URA）** — 上线 `scripts/ods/` 采集与巡检工具，首次实测落盘 65.3 万+ 条官方记录（HDB 24.7 万 + URA 成交 12.9 万 + URA 租约 26.8 万 + 租金中位数与供应管线）
- [x] **Phase 1.4a：日本 MLIT ODS 采集脚本与单测就绪** — 完成 `fetch_jp_mlit.py`、`sync_all.py`、巡检扩展、个人申 Key 提交与单元测试
- [x] **Phase 2.1：新加坡 CDM 层 DuckDB 建模跑通** — 上线 `seeds/` 双语字典与 `scripts/cdm/`（`dim_sg_property` 1.54 万标的、`dwd_global_resi_txn` 37.7 万笔交易、`dws_sg_property_yield_12m` 真实租售比榜，官方对账 `r=0.9832`，14 秒完成全库构建与 Parquet 导出）
- [ ] **Phase 2.2：日本 MLIT 实测落盘与 CDM 并入** — 待 `MLIT_API_KEY` 审批邮件到达后拉取东京/大阪近 5 年数据，构建 `dim_jp_property` / `dwd_jp_real_estate_txn` 并一键并入 `dwd_global_resi_txn`
- [ ] **Phase 3：增量无人值守调度与公众号自动化素材流** — 补齐 SHA-256 无变更跳过、Webhook 告警与 3 条定时任务，基于 `DWS` 半自动产出公众号图表与选题初稿
- [ ] **Phase 4：横扩新国家与 ADS 商业化** — 扩展英国（HM Land Registry PPD × EPC）与美国纽约（NYC Open Data），按需承接定制 ADS

---

## 4. 目录结构说明

```text
house_data_pool/
├── README.md                    # 项目总览与导航
├── .gitignore                   # 严格忽略 .env 密钥与 data/ 本地原始数据
├── .env.example                 # 环境变量模板
├── docs/                        # 核心知识库与 SOP 文档
├── scripts/                     # ODS 采集脚本与 CDM 加工脚本（持续补充）
└── data/                        # [本地私有，不入库] 本地 ODS/CDM 数据目录
    ├── ods/                     # 原始不可变分区归档（按源/日期分区）
    ├── cdm/                     # 本地 DuckDB 数仓文件与导出表
    └── _meta/                   # 采集运行日志与文件校验清单
```

---

## 5. 本地快速准备与安全声明

1. 复制 `.env.example` 为本地 `.env`，填入个人申请的 API Key（`.env` 已在 `.gitignore` 中严格忽略，**严禁将真实密钥、个人手机号或隐私信息提交到 Git 历史**）。
2. 所有对外发布的数据洞察与数据产品，均需遵守对应官方数据的开源/商用协议并清晰标注来源：
   * 新加坡数据：遵循 **Singapore Open Data Licence v1.0**（注明数据来源自 URA / HDB / Data.gov.sg）；
   * 日本数据：遵循 **日本政府公共数据利用条款（PDL 1.0）**（注明出典「国土交通省 不動産情報ライブラリ」及二次加工声明）。
