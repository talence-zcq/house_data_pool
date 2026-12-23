# 03. 数据源接入与注册避坑手册

本文档记录 Phase 1（新加坡 + 日本）全部官方数据源的注册方法、真实踩坑避坑指南、接口调用规范与商用署名义务。

---

## 1. 新加坡 HDB 组屋二手成交（免 Key，零门槛）

* **官方平台**：https://data.gov.sg
* **核心数据集**：`Resale flat prices based on registration date from Jan-2017 onwards`
* **Resource ID**：`d_8b84c4ee58e3cfc0ece0d773c8ca6abc`
* **鉴权方式**：公开免费，免 API Key 直接请求
* **API 拉取示例**：
  ```text
  GET https://data.gov.sg/api/action/datastore_search?resource_id=d_8b84c4ee58e3cfc0ece0d773c8ca6abc&limit=10000&offset=0
  ```
* **历史补齐建议**：官网还提供 1990~2016 年按时间段切分的历史 CSV，可一次性手动下载放进 `data/ods/sg_hdb/historical_csv/` 做冷存档；2017 至今走 API 增量拉取。
* **主要字段**：`month`、`town`、`flat_type`、`block`、`street_name`、`storey_range`、`floor_area_sqm`、`flat_model`、`lease_commence_date`、`remaining_lease`、`resale_price`。
* **商用条款**：**Singapore Open Data Licence v1.0**（允许商用、修改与分发，需注明来源）。

---

## 2. 新加坡私宅公寓（URA Data Service API）

### 2.1 官方免费注册避坑指南（实战验证）
1. **正确入口**：不要在新加坡政府总门户（`developer.tech.gov.sg/products`）里翻找，直接访问 URA 专属页面：
   * 先打开主页：https://eservice.ura.gov.sg/maps/api/
   * 再从页面内点击 **Sign Up for an Access Key** 跳转至注册表（`reg.html`）。
2. **避免触发 `403 Forbidden`**：
   * 直接访问子路径 `reg.html` 或使用公共机房 VPN/代理 IP 时，极易被政府 WAF 拦截返回 `403 Forbidden`。
   * **解决方法**：关闭代理使用纯净本地网络（或切换手机 4G/5G 流量），先打开 `/maps/api/` 主页再点击进入注册表。
3. **注册表单精确校验规则**（个人开发者可直接申请，**无需 Singpass**）：

| 表单字段 | 推荐填法（个人开发者） | 校验踩坑注意 |
| :--- | :--- | :--- |
| `Company Name` | `Independent Developer` | 必填，不核验新加坡公司注册号 |
| `Name of Company Representative` | 个人英文名或拼音 | 必填 |
| `Purpose of Use` | 下拉选择 **`Real Estate Applications`** | 必选 |
| `Email Address` | 稳定的国际收件邮箱（如 Gmail/Outlook） | **AccessKey 与官方 PDF 手册将发至此邮箱** |
| `Contact No` | 纯数字，如 `86138xxxxxxxx` | **严禁带 `+` 号**（前端 `pattern="[0-9]+"` 会拦截 `+`） |
| `URL` | `https://localhost` 或个人 GitHub 仓库链接 | **必须带 `https://` 协议头** |
| `Enter Captcha` | 左侧 5 位图形验证码 | 如验证码一直转圈不加载，刷新页面或切换网络节点 |
| 协议勾选 | 勾选同意 `Open Data Licence` 与 `API` 条款 | 必选 |

### 2.2 双步鉴权与接口调用机制
URA 的核心调用流程分为两步（**不要把 `AccessKey` 直接当 `Token` 传，否则会报 403**）：

1. **换取当日 Token**（每日有效）：
   * 端点：`https://eservice.ura.gov.sg/uraDataService/insertNewToken/v1` 或官方邮件 PDF 手册指定的 `insertNewToken.action` 地址（实际以注册邮件附带的最新版 User Manual 为准）。
   * Request Header：`AccessKey: <URA_ACCESS_KEY>`
2. **调用业务数据服务**：
   * 端点：`invokeUraDS?service=<Service_Name>&...`
   * Request Header：同时携带 `AccessKey` 与当日获取的 `Token`。

### 2.3 Phase 1 重点拉取的 4 张底表

| `service` 参数 | 数据内容 | 关键请求参数 | 官方更新节奏 |
| :--- | :--- | :--- | :--- |
| `PMI_Resi_Transaction` | 私宅真实成交记录（滚动近 3~5 年） | 循环 `batch=1, 2, 3, 4` | 每周二、周五晚 |
| `PMI_Resi_Rental` | 私宅真实租赁合约（报税口径） | 按季度传 `refPeriod`（如 `26q3`） | 每月 15 日晚 |
| `PMI_Resi_Rental_Median` | 各私宅项目租金中位数 | 无分批 | 每季度 |
| `PMI_Resi_Pipeline` | 未来在建/待售新盘供应管线 | 无分批 | 每季度 |

### 2.4 商用署名义务（Singapore Open Data Licence v1.0）
对外发布文章或商业化交付数据时，必须在显眼位置附带来源声明：
> `Contains information from URA Data Service / Data.gov.sg accessed on [Date], made available under the terms of the Singapore Open Data Licence v1.0.`

---

## 3. 日本不动产数据（国土交通省・不動産情報ライブラリ API）

* **官方门户与申请入口**：https://www.reinfolib.mlit.go.jp/ （点击页面中的「**API利用申請**」在线填表申请免费 API Key，通常数个工作日内通过邮件审核下发）。
* **统一鉴权方式**：所有接口请求均在 HTTP Header 中传入：
  ```http
  Ocp-Apim-Subscription-Key: <MLIT_API_KEY>
  ```
* **统一 Base URL**：`https://www.reinfolib.mlit.go.jp/ex-api/external/`

### 3.1 Phase 1 核心接口（聚焦东京都 `area=13`、大阪府 `area=27`）

| 接口 ID | 名称 | 关键参数 | 更新频率 | 用途 |
| :--- | :--- | :--- | :--- | :--- |
| `XIT002` | 都道府县内市区町村码表 | `area=13`（2 位都道府县码） | 随行政区划变更 | 构建 `dim_jp_city` 行政区维表 |
| `XIT001` | 不动产价格（交易价・成约价） | `year`（必填）、`quarter`（`1~4`）、`area` / `city` / `station`（三选一）、`priceClassification`（`01`交易/`02`成约/空=全部） | **每季度（年更 4 次）** | 构建 `dwd_jp_real_estate_txn` 核心事实表（交易价自 2005 年、成约价自 2021 年起） |

### 3.2 Phase 2 进阶地理维表接口（瓦片 GeoJSON：`response_format=geojson&z=...&x=...&y=...`）
* `XPT002`：地价公示・地价调查点位（每年更新）
* `XKT015`：国土数值信息・车站日均乘降客数
* `XKT001`：都市计划区域 / 用途地域（判断是否可做民宿/重建的核心维度）

### 3.3 商用署名义务（日本公共数据利用条款 PDL 1.0）
* 原则上允许商用（使用个别叠加图层前需核对官网该图层说明）。
* 公开或商用时必须注明出典与免责声明：
  * 出典例：`出典：国土交通省 不動産情報ライブラリ`
  * 二次加工声明：明确说明由本团队基于上述原始数据加工整理，不得误导为日本政府官方发布；使用 API 时按規約附带非官方准确性担保声明。

---

## 4. 密钥与隐私安全规范

* 所有 API Key 统一存放在本地 `.env` 文件中，代码通过环境变量读取。
* `.env` 已配置在 `.gitignore` 中，**每次 `git commit` 前必须核对 `git status`，确保没有任何密钥文件或 `data/` 原始数据进入暂存区**。
* 文档、代码注释与 Issue 中一律不得出现个人真实 API Key、真实手机号或私密邮箱。
