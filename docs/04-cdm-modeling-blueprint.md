# 04. CDM 建模蓝图与变现出口

本数仓遵循标准 **OneData 分层思想（ODS → CDM[DIM/DWD/DWS] → ADS）**。平时只打磨高复用的 `CDM` 核心资产层，待有明确付费需求或固定公众号栏目时，再基于 `CDM` 快速衍生 `ADS`。

---

## 1. 公共维度层（DIM）— 核心护城河

| 表名 | 粒度 | 核心字段 | 治理价值 |
| :--- | :--- | :--- | :--- |
| `dim_date` | 自然日 | `date_key`, `year`, `quarter`, `month`, `is_quarter_end` | 跨国统一时间轴，方便做同比/环比与周期分析 |
| `dim_sg_project` | 新加坡私宅项目 | `project_key`, `project_name`, `street`, `district_code`, `market_segment` (CCR/RCR/OCR), `tenure_type` (Freehold/99yr/999yr), `completion_year`, `x_svy21`, `y_svy21` | 打通 URA 成交表、租金表与供应管线表的**统一项目主数据**，解决跨表名称不一致问题 |
| `dim_sg_hdb_block` | HDB 组屋楼栋 | `block_key`, `town`, `block`, `street_name`, `lease_commence_year` | 追踪同镇/同楼栋历史成交曲线与屋契衰减影响 |
| `dim_jp_city` | 日本市区町村 | `city_code` (5位), `prefecture_code`, `prefecture_name_ja/zh`, `city_name_ja/zh`, `metro_area` (东京23区/大阪市等) | 源自 `XIT002`，补充中文译名与华人常用片区标签（如“都心五区”） |
| `dim_jp_station` | 日本轨交车站 | `station_key`, `station_name_ja/zh`, `city_code`, `daily_passengers` (Phase 2) | 关联最近车站步行圈，支撑“车站抗跌评分” |

---

## 2. 明细事实层（DWD）— 对外售卖的标准数据集

> **血缘规范**：所有 DWD 表必须统一保留 `ods_source`、`ods_file_path`、`ingest_dt`、`record_hash` 四个审计字段，支持精准去重与溯源核验。

### 新加坡核心事实表
1. **`dwd_sg_private_txn`（私宅成交明细）**
   * 来源：`sg_ura/pmi_resi_transaction` 嵌套 JSON 打平 + 跨批次去重。
   * 核心字段：`project_key`, `contract_date`, `sale_type` (新盘/转售/二手), `property_type` (Condo/Apt/Landed), `area_sqm`, `area_sqft`, `price_sgd`, `psf_sgd`, `psm_sgd`, `floor_range`, `tenure`, `market_segment`。
2. **`dwd_sg_private_rental`（私宅真实租赁合约明细）**
   * 来源：`sg_ura/pmi_resi_rental` 打平。
   * 核心字段：`project_key`, `lease_commence_month`, `no_of_bedroom`, `area_sqft_range`, `monthly_rent_sgd`, `rent_psf_sgd`。
3. **`dwd_sg_hdb_resale`（HDB 组屋二手成交明细）**
   * 来源：`sg_hdb/resale_flat_prices` + 历史冷存档合并标准化。
   * 核心字段：`block_key`, `txn_month`, `flat_type`, `flat_model`, `storey_min`, `storey_max`, `floor_area_sqm`, `remaining_lease_months`, `resale_price_sgd`, `psm_sgd`。

### 日本核心事实表
4. **`dwd_jp_real_estate_txn`（日本不动产真实交易/成约明细）**
   * 来源：`jp_mlit/xit001_transactions`。
   * 核心字段：`price_classification` (交易/成约), `txn_year`, `txn_quarter`, `city_code`, `district_name`, `nearest_station`, `walk_minutes`, `property_type` (中古マンション/宅地与建物等), `trade_price_jpy`, `area_sqm`, `unit_price_jpy_sqm`, `building_year`, `building_age_at_txn`, `is_new_quake_std` (是否1981后新耐震), `structure`, `floor_plan`, `use_zone` (用途地域)。

---

## 3. 轻度汇总与信号层（DWS）— 支撑公众号与快速定制

| 表名 | 核心衍生指标 | 直接服务的场景 |
| :--- | :--- | :--- |
| `dws_sg_condo_yield_monthly` | 按项目/区域/地契类型聚合：近 6 月成交中位尺价 vs 近 6 月真实月租中位尺价 → **静态毛租售比（Gross Rental Yield %）** | 新加坡公寓真实租金回报排行榜（公众号爆款 + 高净值选筹） |
| `dws_sg_pipeline_supply_pressure` | 按行政区（District）汇总未来待完工单元数 vs 过去 12 个月消化量 → **未来供应冲击比** | 识别“未来 2 年新盘扎堆压制租金”的片区 |
| `dws_jp_station_price_quarter` | 按车站 × 步行圈（≤5分 / 6~10分 / >10分）× 房龄段汇总：成交量、平米单价、环比/同比增速 | 东京 23 区 / 大阪市轨交抗跌榜、戳穿中介“高回报老破小”话术 |
| `dws_jp_age_depreciation_curve` | 按区域 × 房龄每 5 年分桶计算真实成交单价衰减斜率 | 量化日本公寓“多少年房龄后跌不动”的性价比拐点 |
| `dws_weekly_anomaly_signals` | **异动信号池**：单笔超高/超低尺价成交、片区租金跳涨/骤降、热门公寓成交量异常放大 | 每周自动喂给可视化脚本与 LLM，半自动产出公众号初稿 |

---

## 4. 变现双出口设计

### 出口 A：公众号固定栏目（获客 + 需求验证）
* **新加坡栏目**：《新加坡真实租售比红黑榜：哪些热门公寓租金已经跑赢 4%？》《本月新加坡私宅成交异动复盘：核心区 CCR vs 郊区 OCR 谁更抗跌？》
* **日本栏目**：《东京 23 区地铁沿线真实成交单价拆解：步行 5 分钟与 15 分钟差价有多大？》《大阪中古公寓房龄折旧真相：买 15 年还是 30 年最划算？》
* **引流转化**：文末提供“完整中文清洗数据集样本 / 定制片区与项目监测”联系入口，用真实私信反馈指导后续字段扩充。

### 出口 B：未来按需开发的 ADS 定制交付（三档客单价）
1. **轻定制（标准化数据包）**：按月/按季度导出指定城市、片区或房型的中文标准 Parquet / Excel 清洗明细表。
2. **中定制（商机与异动订阅）**：为海外置业中介、托管团队或投资客配置微信/飞书推送，命中关注公寓的新成交或低价异常时自动提醒。
3. **重定制（专题选筹报告 / 轻量 BI 看板）**：基于 Metabase / 飞书多维表格搭建专属选筹看板，叠加片区租售比、供应管线与历史保值率，按项目或按年收费。
