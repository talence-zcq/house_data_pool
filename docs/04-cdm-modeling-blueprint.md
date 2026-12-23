# 04. CDM 建模蓝图与双语治理规范（定稿版）

本数仓遵循 **OneData 分层 + 星型反范式建模** 原则，核心设计思想为：
* **维表反范式收口**：每个国家只建 **1 张核心房屋大维表**（如 `dim_sg_property`、`dim_jp_property`），避免雪花模型多层 Join；
* **事实表“下分上合”**：底层分国保留精表（完整保留本国特色字段，供单国深度分析与单独售卖），上层通过 `UNION ALL` 构建跨国统一交易视图 **`dwd_global_resi_txn`**；
* **双语共存、码表驱动**：保留所有官方原始英文/日文列用于主键与血缘核验，同时通过 Git 托管的 `seeds/` 静态字典与 SQL 规则生成 `_zh` 中文列（零 LLM 成本、零幻觉、防楼盘名土味机翻）。

---

## 1. 四大主题域与星型架构图

```text
[seeds/ 中英双语静态字典] (28邮区 / 26市镇 / 跨国物业分类 / 枚举 / 热门盘译名 / 汇率)
            │
            ▼
┌────────────────────────────┐      ┌──────────────┐   ┌─────────────┐
│      dim_sg_property       │      │ dim_geo_area │   │ dim_fx_rate │
│ (新加坡唯一房屋大维表:       │      │ (跨国区域维表) │   │ (汇率基准表) │
│  私宅项目 + HDB楼栋反范式打宽)│      └──────┬───────┘   └──────┬──────┘
└─────────────┬──────────────┘             │                   │
              │ property_key               │ geo_key           │ currency_code
   ┌──────────┼──────────┬─────────┐       ▼                   │
   ▼          ▼          ▼         ▼  [dwd_sg_supply_pipeline] │
[dwd_sg_   [dwd_sg_   [dwd_sg_  [dwd_sg_rental_median_official]│
 private_   private_   hdb_                                    │
 txn]       rental]    resale]                                 │
   │          │          │                                     │
   ├──────────┴──────────┼─────────────────────────────────────┘
   │                     ▼
   │          [dwd_global_resi_txn]  ← 跨国统一交易视图（16公共列 + 人民币平米单价）
   │                                   (日本 dwd_jp_real_estate_txn 就绪后一行 UNION ALL 并入)
   ▼
[DWS 核心业务汇总层]
  ├─ dws_sg_property_yield_12m      (全岛公寓近12月真实毛租售比榜 + 官方租金中位数对账)
  ├─ dws_sg_district_supply_demand  (28邮区供销比与未来4.1万套供应冲击预警)
  └─ dws_sg_hdb_town_monthly        (26市镇组屋单价走势与百万组屋占比)
```

---

## 2. 分层表结构与实测规模（2026-12-23 新加坡首轮实测）

### 2.1 DIM 公共维度层 (`scripts/cdm/sql/10_dim.sql`)
| 表名 | 实测行数 | 粒度 / 主键 | 核心描述与治理要点 |
| :--- | ---: | :--- | :--- |
| `dim_sg_property` | **15,487** | `property_key`<br>(`SG_URA_xxx` / `SG_HDB_xxx`) | 统一收录 URA 私宅项目（`PROJECT` 粒度）与 HDB 组屋楼栋（`BLOCK` 粒度）；反范式冗余中英文邮区/市镇、`CCR/RCR/OCR`、物业大类/细类、地契类型与起始年、SVY21 坐标，并打标 `is_generic_placeholder` 隔离 `LANDED HOUSING DEVELOPMENT` 等通用占位名 |
| `dim_geo_area` | **54** | `geo_key` | 新加坡 28 邮区 + 26 HDB 市镇（未来并入日本市区町村），专门服务邮区级管线关联与跨国片区对比 |
| `dim_fx_rate` | **4** | `currency_code` | 新币 / 日元 / 美元 → 人民币参考汇率，支撑跨国统一人民币单价折算 |
| `dim_jp_property` | *待日本入库* | `property_key` | 规划与新加坡同构：每国 1 张反范式房屋/地段大维表，冗余都道府县、市区町村、最近车站与用途地域中文标签 |

### 2.2 DWD 明细事实层 (`scripts/cdm/sql/20_dwd_sg.sql`)
> 所有 DWD 表均按 `record_hash` 跨历史快照去重（保留最新 `ingest_dt`），并携带 `ods_source`、`ods_file_path`、`ingest_dt`、`record_hash` 审计列。

| 表名 | 实测行数 | 关键清洗与衍生字段 |
| :--- | ---: | :--- |
| `dwd_sg_private_txn` | **129,636** | 解析 `MMYY` 日期、拆 `floor_min/max`（清洗 9.4% `'-'`）、换算 `area_sqft` / `psf_sgd` / `psm_sgd` / `price_cny` / `unit_price_cny_sqm`、解析地契类型（永久/999年/99年/60年）与起始年 |
| `dwd_sg_private_rental` | **268,823** | 清洗 `noOfBedRoom` 中的 `'NA'/'None'/'00'` 为可空整数、解析面积区间串为 `area_sqft_min/max/mid`、推算 `est_rent_psf_sgd` |
| `dwd_sg_hdb_resale` | **247,486** | 解析剩余屋契为整数月/年及中文描述、打标 `is_million_dollar_hdb`（≥100 万新币）、换算人民币单价 |
| `dwd_sg_rental_median_official` | **7,182** | URA 官方季度租金中位数（`psf25/median/psf75`），专用于自算租售比交叉对账 |
| `dwd_sg_supply_pipeline` | **83** | 合计未来 41,259 套供应，按 `geo_key`（邮区）关联而非项目名 |
| **`dwd_global_resi_txn`** *(View)* | **377,122** | 跨国统一 16 列标准视图（含统一 `price_cny`、`unit_price_cny_sqm` 与 `ext_attrs_json`），日本线就绪后一行 `UNION ALL` 接入 |

### 2.3 DWS 业务汇总层 (`scripts/cdm/sql/30_dws_sg.sql`)
| 表名 | 实测行数 | 核心指标与业务价值 |
| :--- | ---: | :--- |
| **`dws_sg_property_yield_12m`** | **1,688** | 过滤通用占位名与有地住宅，用「近 12 月中位月租尺价 × 12 ÷ 近 12 月中位成交尺价」计算真实毛租售比 `gross_yield_pct`，并附 URA 官方对账租售比 `official_check_yield_pct`（857 个活跃公寓对账相关系数 **`r = 0.9832`**，中位误差仅 **`2.12%`**） |
| **`dws_sg_district_supply_demand`** | **28** | 28 邮区近 12 月成交/新盘/二手/租约/中位尺价/区域租售比 + 未来供应管线套数与**供销比（年）** |
| **`dws_sg_hdb_town_monthly`** | **3,117** | 26 市镇 × 月度成交量、百万组屋套数及占比、中位价与剩余屋契趋势 |

---

## 3. 中文化三层治理规则（已落地于 `seeds/`）

1. **有限枚举与固定地名 → `seeds/*.csv` 100% 静态精准映射**：
   * `seeds/dict_sg_district.csv`（28 邮区中英+地标）、`seeds/dict_sg_town.csv`（26 市镇）、`seeds/dict_property_type.csv`（跨国物业大类/细类）、`seeds/dict_sg_enum.csv`（片区/交易类型/房型）。
2. **结构化模式字段 → DuckDB SQL 正则解析**：
   * 地契（`Freehold` / `99 yrs` / `60 yrs`）、HDB 剩余屋契（`'61 years 04 months'` → `'61年4个月'`）、日期（`MMYY` → `YYYY-MM`）。
3. **专有名词与楼盘名 → 保留原名为主 + 头部热盘配译名**：
   * 绝不把 3,000 个新加坡楼盘硬机翻成中文；通过 `seeds/dict_sg_hot_projects.csv` 仅给华人圈头部热盘补充业内公认中文名（如 `MARINA ONE RESIDENCES（滨海盛景豪苑）`）。

---

## 4. 变现双出口（公众号引流 + 按需 ADS 交付）

* **公众号常驻数据栏目**：
  * 《新加坡高流动公寓真实租售比排行榜》（附 60 年短地契避坑标注 & 官方对账校验）；
  * 《新加坡百万组屋月报：女皇镇与大巴窑占比突破三成》；
  * 《新加坡 28 邮区未来供应压力预警：哪些片区供销比已超 6 年？》；
  * *（日本入库后）* 《同样花 300 万人民币，在新加坡 vs 东京 23 区能买到什么房？》。
* **未来 ADS 三档按需交付**：轻定制（月度中文 Parquet/Excel 清洗包）→ 中定制（特定邮区/楼盘异动 Webhook 推送）→ 重定制（Metabase / 飞书多维表格专属选筹看板）。
