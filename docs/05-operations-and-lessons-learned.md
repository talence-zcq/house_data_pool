# 05. 搭建日志与避坑经验库

本文档作为持续更新的工程复盘日志，记录项目搭建过程中的关键里程碑、踩过的真实坑以及对应的可复用解法。

---

## 1. 搭建里程碑日志

| 日期 | 阶段 | 进展与决策 |
| :--- | :--- | :--- |
| **2026-12-21** | 战略与架构设计 | 明确“个人数仓对外售卖 + 公众号内容引流”双轮模型；确认外部数据链路必须保留极简 `ODS`（对象存储/本地 Parquet+JSONL + DuckDB 湖仓一体）；排除国内二手房中介爬数，切入海外官方公开房产库；完成日/新/英/美 4 国评估并规避澳洲 NSW 与美国 Redfin/Zillow 的非商用版权坑；确定 Phase 1 聚焦「日本 + 新加坡」。 |
| **2026-12-23** | 凭证申请、建仓、ODS 跑通与新加坡 CDM 首次落库 | 解决 URA 注册页 `403 Forbidden` 并拿到 `URA_ACCESS_KEY`；完成日本 MLIT Key 表单提交；搭建 `house_data_pool` 经验库、新加坡 ODS 采集（65.3 万+ 条）与日本 ODS 采集器+单测；定稿星型双语 CDM（每国 1 张房屋大维表 + 下分上合交易视图），跑通 DuckDB `build_cdm.py`（全量建库+导 Parquet 仅耗时 **14.13 秒**），通过 PK/FK 校验并与 URA 官方租金中位数对账达 **`r = 0.9832`**。 |

---

## 2. 实战踩坑与避坑清单（Lessons Learned）

### 坑 1：在新加坡政府总开发者门户找 URA 注册入口容易迷路
* **现象**：访问 `developer.tech.gov.sg/products` 只能看到海量政府产品目录，找不到直接申请 `AccessKey` 的表单。
* **解法**：URA 有独立的数据服务注册通道，直接先打开 `https://eservice.ura.gov.sg/maps/api/`，再点击页面内的 **Sign Up for an Access Key** 跳转表单即可，无需 Singpass。

### 坑 2：直接打开 URA `reg.html` 触发 `403 Forbidden` 或验证码一直转圈
* **现象**：直接贴子路径 `https://eservice.ura.gov.sg/maps/api/reg.html` 访问，或在特定机房代理/VPN 节点下打开时，被新加坡政府防火墙返回 `403 Forbidden`，或 5 位图形验证码长时间转圈不出图。
* **解法**：
  1. 不要直接跳子页面，先正常打开上级页 `/maps/api/` 再点击链接进入；
  2. 切换纯净本地网络（关掉易被 WAF 拦截的公共机房代理，或使用手机 4G/5G 流量）即可顺畅打开并加载验证码。

### 坑 3：URA 注册表单隐藏的前端校验规则
* **现象**：填写中国手机号 `+86...` 或普通文本网址时提交失败。
* **解法**：
  * `Contact No` 字段校验为纯数字（`pattern="[0-9]+"`），**不能填 `+` 号**，应直接填 `86138xxxxxxxx`；
  * `URL` 字段采用 HTML5 URL 校验，**必须包含 `https://` 协议头**（个人测试可填 `https://localhost` 或 GitHub 主页）。

### 坑 4：“免费公开下载” ≠ “允许商业化售卖”
* **现象**：澳洲悉尼（NSW Valuer General Bulk PSI）、美国 Redfin Data Center、Zillow Research 都提供非常友好的免费批量下载，容易在未核对条款时直接接入。
* **解法**：商业数据产品选源的第一步必须是**核查 Licence 条款**——上述来源明确标明 `CC BY-NC-ND 4.0` 或 `non-commercial only`。凡计划对外售卖的底表，必须 100% 建立在允许商用的官方协议（如 Singapore ODL v1.0、日本 PDL 1.0、英国 OGL v3.0、NYC Open Data）之上。

### 坑 5：URA 接口只给近 3~5 年滚动窗口
* **现象**：很多开发者以为有官方 API 就可以随时拉历史全量，因此不做 ODS 历史归档。
* **解法**：尽早跑通 URA 的 ODS 定时落盘并保留原样压缩 JSON（2026-12-23 实测 `PMI_Resi_Transaction` 恰好覆盖 `2021-12 ~ 2026-12` 滚动 5 年）。随着时间推移，早于滚动窗口的历史交易和租金合约会自动成为独家历史资产。

### 坑 6：URA 历史教程中的 `.action` 旧接口地址已失效（404）
* **现象**：网上大量教程和旧封装库仍使用 `https://www.ura.gov.sg/uraDataService/insertNewToken.action`，实测直接返回 `404`。
* **解法**：改用现行 `v1` 端点：`https://eservice.ura.gov.sg/uraDataService/insertNewToken/v1` 和 `https://eservice.ura.gov.sg/uraDataService/invokeUraDS/v1`，并在请求头附带常规浏览器 `User-Agent`。

### 坑 7：`data.gov.sg` 拉 HDB 全量不要用 `datastore_search` 慢慢翻页
* **现象**：HDB 2017 至今已有 24.7 万行，用 `datastore_search` 分页拉取既慢又容易触发公开限流。
* **解法**：改用 `api-open.data.gov.sg/v1/public/api/datasets/{id}/initiate-download` + `poll-download` 获取完整 CSV 下载链接，再由 DuckDB 以 `all_varchar=true` 无损转为 ZSTD Parquet（实测 7.5 秒完成，24.7 万行仅占 1.79 MB）。

### 坑 8：URA 嵌套 JSON 里的几个易踩字段坑（留给 CDM 解析注意）
* **现象**：实测查验发现多个字段格式与直觉不同。
* **解法**：
  * `contractDate` 与 `leaseDate` 均为 4 位 **`MMYY`** 字符串（如 `'0522'` 表示 `2022-05`，`'1126'` 表示 `2026-11`），CDM 解析切勿误当 `YYMM`；
  * 成交表 `area` 单位为 **平方米（sqm）**，而租金表同时给区间字符串 `areaSqm` / `areaSqft`；
  * 租金表卧室数字段精确键名为 `noOfBedRoom`（注意大写 `R`），且有地住宅等记录值为 `'NA'`；
  * ODS 坚持保留原样 `.json.gz` 与全 `VARCHAR` Parquet，彻底杜绝采集阶段因上游脏值引发的 Schema 崩溃。

### 坑 9：国内网络环境下 `pip` 与 GitHub HTTPS 443 偶发超时
* **现象**：默认 PyPI 下载 `duckdb` 等大包较慢；`git push` 走 HTTPS 443 偶发 21 秒连接超时。
* **解法**：本地安装依赖时使用清华镜像源（`-i https://pypi.tuna.tsinghua.edu.cn/simple`）；本机已配置 SSH 公钥时，将仓库 `origin` 设为 `git@github.com:talence-zcq/house_data_pool.git` 推送稳定秒通。

### 坑 10：日本 MLIT `XIT001` 无数据季度返回 HTTP `404` 且需提前 5 个工作日申 Key
* **现象**：查询尚未发布的最新季度或无成交记录的过滤条件时，`XIT001` 直接返回 `404` 而非空数组 `200`；此外日本官方 Key 需人工审核约 5 个工作日（不像新加坡 URA 当场下发）。
* **解法**：
  1. 在 `fetch_jp_mlit.py` 中将 `404` 明确映射为 `status="empty"` 审计记录而不中断回刷循环，并兼容原始 gzip 字节解码与 `429` 退避重试（已通过 `tests/test_ods_jp_mlit.py` 单元测试验证）；
  2. 先提交 `https://www.reinfolib.mlit.go.jp/api/request/` 申请，拿到 Key 填入 `.env` 的 `MLIT_API_KEY` 即可零改动一键拉齐东京/大阪近 5 年全量数据。

### 坑 11：DuckDB Python 对十万级数据用 `executemany` 逐行写入极慢（60 秒+）
* **现象**：最初在 `build_cdm.py` 中用 `con.executemany("INSERT INTO ...", 268k_rows)` 导入 URA 扁平化记录，耗时超过 60 秒卡住。
* **解法**：改为用 Python `csv.writer` 流式写入临时 CSV 后，调用 DuckDB 向量化引擎 `read_csv(..., all_varchar=true)` 批量加载，全库 65.3 万行（含 DIM + DWD + DWS + 8 张 Parquet 导出）总耗时直接压到 **14.13 秒**，提速 30~50 倍。

### 坑 12：DuckDB SQL 语法细节（整数除法 `/` 与 `QUALIFY` 顺序）
* **现象**：DuckDB 中两个整数相除 `1 / 3` 默认返回浮点 `0.3333`（导致季度字符串拼成 `2026Q1.333`）；且 `QUALIFY` 必须放在 `GROUP BY` 之后。
* **解法**：整数整除显式使用 `//`（如 `((txn_month_num - 1) // 3) + 1`），并严格遵循 `GROUP BY ... QUALIFY ...` 子句顺序。

### 坑 13：新加坡高租售比榜首的“短地契”与“通用占位名”业务陷阱
* **现象**：实测发现 URA 成交最多的是通用占位名 `LANDED HOUSING DEVELOPMENT`（5,041 笔）；且真实毛租售比第一名 `THE HILLFORD`（6.38%）是罕见的 **60 年退休公寓短地契**，若不标明地契年限极易误导读者。
* **解法**：在 `dim_sg_property` 中打标 `is_generic_placeholder` 过滤通用占位名，并用正则精准解析出 `60年地契 / 99年地契 / 999年地契 / 永久地契`，在榜单中与官方租金中位数对账列一同透出，提升专业度与可信度。

---

## 3. 持续维护约定（后续更新模板）

每当完成新数据源接入、上线采集/建模脚本、或踩到新坑时，按以下格式追加记录到本文件：

```markdown
### 坑 N：<简明标题>
* **现象**：<具体报错、HTTP 状态码或数据异常表现>
* **根因**：<定位到的原因>
* **解法**：<最终验证有效的处理步骤>
```
