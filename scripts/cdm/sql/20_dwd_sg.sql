-- =============================================================================
-- Layer: DWD (Singapore Cleaned Fact Tables + Unified Cross-Country Global View)
-- =============================================================================

-- 1. Singapore URA Private Residential Transactions (Deduplicated across all batches & snapshots)
CREATE OR REPLACE TABLE dwd_sg_private_txn AS
WITH parsed AS (
    SELECT
        'SG_URA_' || SUBSTR(MD5(UPPER(TRIM(t.project)) || '|' || UPPER(TRIM(t.street))), 1, 16) AS property_key,
        UPPER(TRIM(t.project)) AS project_name_std,
        TRIM(t.project)        AS project_name,
        TRIM(t.street)         AS street_name,
        LPAD(TRIM(t.district), 2, '0') AS district_code,
        NULLIF(TRIM(t.market_segment), '') AS market_segment,
        TRIM(t.contract_date)  AS contract_date_raw,
        CASE
            WHEN regexp_matches(TRIM(t.contract_date), '^(0[1-9]|1[0-2])\d{2}$')
            THEN '20' || SUBSTR(TRIM(t.contract_date), 3, 2) || '-' || SUBSTR(TRIM(t.contract_date), 1, 2)
            ELSE NULL
        END                    AS txn_ym,
        TRY_CAST(
            CASE
                WHEN regexp_matches(TRIM(t.contract_date), '^(0[1-9]|1[0-2])\d{2}$')
                THEN '20' || SUBSTR(TRIM(t.contract_date), 3, 2)
                ELSE NULL
            END AS INTEGER
        )                      AS txn_year,
        TRY_CAST(
            CASE
                WHEN regexp_matches(TRIM(t.contract_date), '^(0[1-9]|1[0-2])\d{2}$')
                THEN SUBSTR(TRIM(t.contract_date), 1, 2)
                ELSE NULL
            END AS INTEGER
        )                      AS txn_month_num,
        TRIM(t.type_of_sale)   AS sale_type_code,
        TRIM(t.property_type)  AS property_type_raw,
        TRIM(t.type_of_area)   AS area_type_raw,
        NULLIF(NULLIF(TRIM(t.floor_range), '-'), '') AS floor_range,
        TRY_CAST(regexp_extract(NULLIF(TRIM(t.floor_range), '-'), '^(\d+)', 1) AS INTEGER) AS floor_min,
        TRY_CAST(regexp_extract(NULLIF(TRIM(t.floor_range), '-'), '-(\d+)$', 1) AS INTEGER) AS floor_max,
        TRY_CAST(NULLIF(TRIM(t.no_of_units), '') AS INTEGER) AS no_of_units,
        TRY_CAST(NULLIF(TRIM(t.area), '') AS DOUBLE) AS area_sqm,
        TRY_CAST(NULLIF(TRIM(t.price), '') AS DOUBLE) AS price_sgd,
        TRIM(t.tenure)         AS tenure_raw,
        t.ods_file_path,
        t.ingest_dt,
        MD5(
            UPPER(TRIM(t.project)) || '|' || UPPER(TRIM(t.street)) || '|' ||
            COALESCE(TRIM(t.contract_date), '') || '|' ||
            COALESCE(TRIM(t.price), '') || '|' ||
            COALESCE(TRIM(t.area), '') || '|' ||
            COALESCE(TRIM(t.floor_range), '') || '|' ||
            COALESCE(TRIM(t.type_of_sale), '') || '|' ||
            COALESCE(TRIM(t.property_type), '') || '|' ||
            COALESCE(TRIM(t.no_of_units), '') || '|' ||
            CAST(t.row_seq_in_project AS VARCHAR)
        ) AS record_hash
    FROM stg_sg_ura_txn t
),
dedup AS (
    SELECT *
    FROM parsed
    WHERE txn_ym IS NOT NULL
      AND price_sgd > 0
      AND area_sqm > 0
    QUALIFY ROW_NUMBER() OVER (PARTITION BY record_hash ORDER BY ingest_dt DESC) = 1
)
SELECT
    'SG_URA_TXN_' || SUBSTR(d.record_hash, 1, 20) AS txn_id,
    d.property_key,
    d.project_name_std,
    d.project_name,
    d.street_name,
    d.district_code,
    dist.district_zh,
    COALESCE(d.market_segment, dist.default_segment) AS market_segment,
    ms.label_zh            AS market_segment_zh,
    d.txn_ym,
    d.txn_year,
    d.txn_year || 'Q' || CAST(((d.txn_month_num - 1) // 3) + 1 AS VARCHAR) AS txn_quarter,
    d.txn_month_num,
    d.sale_type_code,
    COALESCE(st.label_zh, d.sale_type_code) AS sale_type_zh,
    d.property_type_raw,
    COALESCE(pt.asset_category_zh, '公寓') AS asset_category_zh,
    COALESCE(pt.asset_subtype_zh, d.property_type_raw) AS asset_subtype_zh,
    d.area_type_raw,
    COALESCE(atp.label_zh, d.area_type_raw) AS area_type_zh,
    d.floor_range,
    d.floor_min,
    d.floor_max,
    COALESCE(d.no_of_units, 1) AS no_of_units,
    ROUND(d.area_sqm, 2) AS area_sqm,
    ROUND(d.area_sqm * 10.7639104, 2) AS area_sqft,
    d.price_sgd,
    ROUND(d.price_sgd / d.area_sqm, 2) AS psm_sgd,
    ROUND(d.price_sgd / (d.area_sqm * 10.7639104), 2) AS psf_sgd,
    ROUND(d.price_sgd * fx.rate_to_cny, 2) AS price_cny,
    ROUND((d.price_sgd / d.area_sqm) * fx.rate_to_cny, 2) AS unit_price_cny_sqm,
    d.tenure_raw,
    CASE
        WHEN d.tenure_raw IS NULL OR UPPER(d.tenure_raw) = 'NA' THEN NULL
        WHEN LOWER(d.tenure_raw) LIKE '%freehold%' THEN '永久地契'
        WHEN regexp_matches(LOWER(d.tenure_raw), '999\s*yr') THEN '999年地契(类永久)'
        WHEN regexp_matches(LOWER(d.tenure_raw), '99\s*yr') THEN '99年地契'
        WHEN regexp_matches(LOWER(d.tenure_raw), '\d+\s*yr') THEN regexp_extract(d.tenure_raw, '(\d+)', 1) || '年地契'
        ELSE d.tenure_raw
    END AS tenure_type_zh,
    TRY_CAST(regexp_extract(d.tenure_raw, 'from\s*(\d{4})', 1) AS INTEGER) AS lease_start_year,
    'sg_ura' AS ods_source,
    d.ods_file_path,
    d.ingest_dt,
    d.record_hash
FROM dedup d
LEFT JOIN seed_sg_district dist
    ON d.district_code = LPAD(TRIM(dist.district_code), 2, '0')
LEFT JOIN seed_sg_enum ms
    ON ms.enum_group = 'market_segment' AND ms.raw_code = COALESCE(d.market_segment, dist.default_segment)
LEFT JOIN seed_sg_enum st
    ON st.enum_group = 'sale_type' AND st.raw_code = d.sale_type_code
LEFT JOIN seed_sg_enum atp
    ON atp.enum_group = 'area_type' AND atp.raw_code = d.area_type_raw
LEFT JOIN seed_property_type pt
    ON pt.source_group = 'sg_ura_txn' AND pt.raw_type = d.property_type_raw
LEFT JOIN dim_fx_rate fx
    ON fx.currency_code = 'SGD';


-- 2. Singapore URA Private Residential Rental Contracts (IRAS Stamp Duty Contracts)
CREATE OR REPLACE TABLE dwd_sg_private_rental AS
WITH parsed AS (
    SELECT
        'SG_URA_' || SUBSTR(MD5(UPPER(TRIM(r.project)) || '|' || UPPER(TRIM(r.street))), 1, 16) AS property_key,
        UPPER(TRIM(r.project)) AS project_name_std,
        TRIM(r.project)        AS project_name,
        TRIM(r.street)         AS street_name,
        LPAD(TRIM(r.district), 2, '0') AS district_code,
        TRIM(r.ref_period)     AS ref_period,
        TRIM(r.lease_date)     AS lease_date_raw,
        CASE
            WHEN regexp_matches(TRIM(r.lease_date), '^(0[1-9]|1[0-2])\d{2}$')
            THEN '20' || SUBSTR(TRIM(r.lease_date), 3, 2) || '-' || SUBSTR(TRIM(r.lease_date), 1, 2)
            ELSE NULL
        END                    AS lease_ym,
        TRY_CAST(
            CASE
                WHEN regexp_matches(TRIM(r.lease_date), '^(0[1-9]|1[0-2])\d{2}$')
                THEN '20' || SUBSTR(TRIM(r.lease_date), 3, 2)
                ELSE NULL
            END AS INTEGER
        )                      AS lease_year,
        TRY_CAST(
            CASE
                WHEN regexp_matches(TRIM(r.lease_date), '^(0[1-9]|1[0-2])\d{2}$')
                THEN SUBSTR(TRIM(r.lease_date), 1, 2)
                ELSE NULL
            END AS INTEGER
        )                      AS lease_month_num,
        TRIM(r.property_type)  AS property_type_raw,
        TRIM(r.no_of_bedroom)  AS bedroom_raw,
        CASE
            WHEN regexp_matches(TRIM(COALESCE(r.no_of_bedroom, '')), '^[1-9][0-9]*$')
            THEN TRY_CAST(TRIM(r.no_of_bedroom) AS INTEGER)
            ELSE NULL
        END                    AS bedrooms_int,
        TRIM(r.area_sqft)      AS area_sqft_range,
        TRIM(r.area_sqm)       AS area_sqm_range,
        -- Parse areaSqft range (e.g. '1700-1800', '<=1000', '>3000')
        CASE
            WHEN regexp_matches(TRIM(COALESCE(r.area_sqft, '')), '^\d+\s*-\s*\d+$')
            THEN TRY_CAST(regexp_extract(TRIM(r.area_sqft), '^(\d+)', 1) AS DOUBLE)
            WHEN regexp_matches(TRIM(COALESCE(r.area_sqft, '')), '^>(\d+)')
            THEN TRY_CAST(regexp_extract(TRIM(r.area_sqft), '^>(\d+)', 1) AS DOUBLE)
            ELSE NULL
        END                    AS area_sqft_min,
        CASE
            WHEN regexp_matches(TRIM(COALESCE(r.area_sqft, '')), '^\d+\s*-\s*\d+$')
            THEN TRY_CAST(regexp_extract(TRIM(r.area_sqft), '-\s*(\d+)$', 1) AS DOUBLE)
            WHEN regexp_matches(TRIM(COALESCE(r.area_sqft, '')), '^<=?(\d+)')
            THEN TRY_CAST(regexp_extract(TRIM(r.area_sqft), '^<=?(\d+)', 1) AS DOUBLE)
            ELSE NULL
        END                    AS area_sqft_max,
        CASE
            WHEN regexp_matches(TRIM(COALESCE(r.area_sqft, '')), '^\d+\s*-\s*\d+$')
            THEN (
                TRY_CAST(regexp_extract(TRIM(r.area_sqft), '^(\d+)', 1) AS DOUBLE) +
                TRY_CAST(regexp_extract(TRIM(r.area_sqft), '-\s*(\d+)$', 1) AS DOUBLE)
            ) / 2.0
            WHEN regexp_matches(TRIM(COALESCE(r.area_sqft, '')), '^<=?(\d+)')
            THEN TRY_CAST(regexp_extract(TRIM(r.area_sqft), '^<=?(\d+)', 1) AS DOUBLE) * 0.90
            WHEN regexp_matches(TRIM(COALESCE(r.area_sqft, '')), '^>(\d+)')
            THEN TRY_CAST(regexp_extract(TRIM(r.area_sqft), '^>(\d+)', 1) AS DOUBLE) * 1.10
            ELSE NULL
        END                    AS area_sqft_mid,
        TRY_CAST(NULLIF(TRIM(r.rent), '') AS DOUBLE) AS rent_sgd,
        r.ods_file_path,
        r.ingest_dt,
        MD5(
            UPPER(TRIM(r.project)) || '|' || UPPER(TRIM(r.street)) || '|' ||
            COALESCE(TRIM(r.ref_period), '') || '|' ||
            COALESCE(TRIM(r.lease_date), '') || '|' ||
            COALESCE(TRIM(r.rent), '') || '|' ||
            COALESCE(TRIM(r.area_sqft), '') || '|' ||
            COALESCE(TRIM(r.no_of_bedroom), '') || '|' ||
            CAST(r.row_seq_in_project AS VARCHAR)
        ) AS record_hash
    FROM stg_sg_ura_rental r
),
dedup AS (
    SELECT *
    FROM parsed
    WHERE lease_ym IS NOT NULL
      AND rent_sgd > 0
    QUALIFY ROW_NUMBER() OVER (PARTITION BY record_hash ORDER BY ingest_dt DESC) = 1
)
SELECT
    'SG_URA_RNT_' || SUBSTR(d.record_hash, 1, 20) AS rental_id,
    d.property_key,
    d.project_name_std,
    d.project_name,
    d.street_name,
    d.district_code,
    dist.district_zh,
    d.ref_period,
    d.lease_ym,
    d.lease_year,
    d.lease_year || 'Q' || CAST(((d.lease_month_num - 1) // 3) + 1 AS VARCHAR) AS lease_quarter,
    d.lease_month_num,
    d.property_type_raw,
    COALESCE(pt.asset_category_zh, '公寓') AS asset_category_zh,
    COALESCE(pt.asset_subtype_zh, d.property_type_raw) AS asset_subtype_zh,
    d.bedrooms_int,
    CASE
        WHEN d.bedrooms_int IS NOT NULL THEN CAST(d.bedrooms_int AS VARCHAR) || '卧'
        ELSE '未标明'
    END AS bedrooms_zh,
    d.area_sqft_range,
    d.area_sqm_range,
    d.area_sqft_min,
    d.area_sqft_max,
    ROUND(d.area_sqft_mid, 1) AS area_sqft_mid,
    ROUND(d.area_sqft_mid / 10.7639104, 1) AS area_sqm_mid,
    d.rent_sgd,
    CASE
        WHEN d.area_sqft_mid > 0 THEN ROUND(d.rent_sgd / d.area_sqft_mid, 2)
        ELSE NULL
    END AS est_rent_psf_sgd,
    ROUND(d.rent_sgd * fx.rate_to_cny, 2) AS rent_cny,
    'sg_ura' AS ods_source,
    d.ods_file_path,
    d.ingest_dt,
    d.record_hash
FROM dedup d
LEFT JOIN seed_sg_district dist
    ON d.district_code = LPAD(TRIM(dist.district_code), 2, '0')
LEFT JOIN seed_property_type pt
    ON pt.source_group = 'sg_ura_rental' AND pt.raw_type = d.property_type_raw
LEFT JOIN dim_fx_rate fx
    ON fx.currency_code = 'SGD';


-- 3. Singapore HDB Resale Transactions (Jan-2017 onwards)
CREATE OR REPLACE TABLE dwd_sg_hdb_resale AS
WITH parsed AS (
    SELECT
        'SG_HDB_' || SUBSTR(MD5(UPPER(TRIM(town)) || '|' || UPPER(TRIM(block)) || '|' || UPPER(TRIM(street_name))), 1, 16) AS property_key,
        TRIM(month) AS txn_ym,
        TRY_CAST(SUBSTR(TRIM(month), 1, 4) AS INTEGER) AS txn_year,
        TRY_CAST(SUBSTR(TRIM(month), 6, 2) AS INTEGER) AS txn_month_num,
        UPPER(TRIM(town)) AS town_en,
        TRIM(flat_type) AS flat_type_raw,
        TRIM(block) AS block_no,
        TRIM(street_name) AS street_name,
        TRIM(storey_range) AS storey_range,
        TRY_CAST(regexp_extract(TRIM(storey_range), '^(\d+)', 1) AS INTEGER) AS storey_min,
        TRY_CAST(regexp_extract(TRIM(storey_range), '(\d+)$', 1) AS INTEGER) AS storey_max,
        TRY_CAST(floor_area_sqm AS DOUBLE) AS area_sqm,
        TRIM(flat_model) AS flat_model,
        TRY_CAST(lease_commence_date AS INTEGER) AS lease_commence_year,
        TRIM(remaining_lease) AS remaining_lease_raw,
        COALESCE(TRY_CAST(regexp_extract(remaining_lease, '(\d+)\s*year', 1) AS INTEGER), 0) AS rem_years,
        COALESCE(TRY_CAST(regexp_extract(remaining_lease, '(\d+)\s*month', 1) AS INTEGER), 0) AS rem_months,
        TRY_CAST(resale_price AS DOUBLE) AS resale_price_sgd,
        CAST(dt AS VARCHAR) AS ingest_dt,
        filename AS ods_file_path,
        MD5(
            TRIM(month) || '|' || UPPER(TRIM(town)) || '|' || TRIM(block) || '|' ||
            UPPER(TRIM(street_name)) || '|' || TRIM(storey_range) || '|' ||
            TRIM(floor_area_sqm) || '|' || TRIM(resale_price) || '|' ||
            TRIM(flat_type) || '|' || TRIM(flat_model) || '|' ||
            CAST(ROW_NUMBER() OVER (
                PARTITION BY TRIM(month), UPPER(TRIM(town)), TRIM(block), UPPER(TRIM(street_name)),
                             TRIM(storey_range), TRIM(floor_area_sqm), TRIM(resale_price), dt
                ORDER BY remaining_lease
            ) AS VARCHAR)
        ) AS record_hash
    FROM stg_sg_hdb_resale
),
dedup AS (
    SELECT *
    FROM parsed
    WHERE resale_price_sgd > 0 AND area_sqm > 0
    QUALIFY ROW_NUMBER() OVER (PARTITION BY record_hash ORDER BY ingest_dt DESC) = 1
)
SELECT
    'SG_HDB_TXN_' || SUBSTR(d.record_hash, 1, 20) AS txn_id,
    d.property_key,
    d.txn_ym,
    d.txn_year,
    d.txn_year || 'Q' || CAST(((d.txn_month_num - 1) // 3) + 1 AS VARCHAR) AS txn_quarter,
    d.txn_month_num,
    d.town_en,
    COALESCE(t.town_zh, d.town_en) AS town_zh,
    t.region_zh,
    t.area_tier_zh,
    d.flat_type_raw,
    COALESCE(ft.label_zh, d.flat_type_raw) AS flat_type_zh,
    d.block_no,
    d.street_name,
    d.storey_range,
    d.storey_min,
    d.storey_max,
    ROUND(d.area_sqm, 2) AS area_sqm,
    ROUND(d.area_sqm * 10.7639104, 2) AS area_sqft,
    d.flat_model,
    d.lease_commence_year,
    d.remaining_lease_raw,
    (d.rem_years * 12 + d.rem_months) AS remaining_lease_months,
    ROUND((d.rem_years * 12 + d.rem_months) / 12.0, 1) AS remaining_lease_years,
    CASE
        WHEN d.rem_years > 0 AND d.rem_months > 0 THEN d.rem_years || '年' || d.rem_months || '个月'
        WHEN d.rem_years > 0 THEN d.rem_years || '年'
        ELSE d.remaining_lease_raw
    END AS remaining_lease_zh,
    d.resale_price_sgd,
    (d.resale_price_sgd >= 1000000) AS is_million_dollar_hdb,
    ROUND(d.resale_price_sgd / d.area_sqm, 2) AS psm_sgd,
    ROUND(d.resale_price_sgd / (d.area_sqm * 10.7639104), 2) AS psf_sgd,
    ROUND(d.resale_price_sgd * fx.rate_to_cny, 2) AS price_cny,
    ROUND((d.resale_price_sgd / d.area_sqm) * fx.rate_to_cny, 2) AS unit_price_cny_sqm,
    'sg_hdb' AS ods_source,
    d.ods_file_path,
    d.ingest_dt,
    d.record_hash
FROM dedup d
LEFT JOIN seed_sg_town t
    ON UPPER(TRIM(t.town_en)) = d.town_en
LEFT JOIN seed_sg_enum ft
    ON ft.enum_group = 'hdb_flat_type' AND ft.raw_code = d.flat_type_raw
LEFT JOIN dim_fx_rate fx
    ON fx.currency_code = 'SGD';


-- 4. Singapore URA Official Quarterly Rental Median Reference Table (for reconciliation)
CREATE OR REPLACE TABLE dwd_sg_rental_median_official AS
SELECT
    'SG_URA_' || SUBSTR(MD5(UPPER(TRIM(m.project)) || '|' || UPPER(TRIM(m.street))), 1, 16) AS property_key,
    UPPER(TRIM(m.project)) AS project_name_std,
    TRIM(m.project)        AS project_name,
    TRIM(m.street)         AS street_name,
    LPAD(TRIM(m.district), 2, '0') AS district_code,
    TRIM(m.ref_period)     AS ref_period,
    TRY_CAST(m.psf25 AS DOUBLE)  AS official_rent_psf25,
    TRY_CAST(m.median AS DOUBLE) AS official_rent_psf_median,
    TRY_CAST(m.psf75 AS DOUBLE)  AS official_rent_psf75,
    m.ods_file_path,
    m.ingest_dt
FROM stg_sg_ura_rental_median m
QUALIFY ROW_NUMBER() OVER (
    PARTITION BY UPPER(TRIM(m.project)), UPPER(TRIM(m.street)), TRIM(m.ref_period)
    ORDER BY m.ingest_dt DESC
) = 1;


-- 5. Singapore URA Future Supply Pipeline (District-level Fact)
CREATE OR REPLACE TABLE dwd_sg_supply_pipeline AS
SELECT
    'SG_D' || LPAD(TRIM(p.district), 2, '0') AS geo_key,
    LPAD(TRIM(p.district), 2, '0') AS district_code,
    d.district_zh,
    d.default_segment      AS market_segment,
    TRIM(p.project)        AS project_name,
    TRIM(p.street)         AS street_name,
    TRIM(p.developer_name) AS developer_name,
    TRY_CAST(NULLIF(LOWER(TRIM(p.expected_top_year)), 'na') AS INTEGER) AS expected_top_year,
    COALESCE(TRY_CAST(p.total_units AS INTEGER), 0) AS total_units,
    COALESCE(TRY_CAST(p.no_of_condo AS INTEGER), 0) AS condo_units,
    COALESCE(TRY_CAST(p.no_of_apartment AS INTEGER), 0) AS apartment_units,
    COALESCE(TRY_CAST(p.no_of_terrace AS INTEGER), 0)
      + COALESCE(TRY_CAST(p.no_of_semi_detached AS INTEGER), 0)
      + COALESCE(TRY_CAST(p.no_of_detached_house AS INTEGER), 0) AS landed_units,
    p.ods_file_path,
    p.ingest_dt
FROM stg_sg_ura_pipeline p
LEFT JOIN seed_sg_district d
    ON LPAD(TRIM(p.district), 2, '0') = LPAD(TRIM(d.district_code), 2, '0')
WHERE p.ingest_dt = (SELECT MAX(ingest_dt) FROM stg_sg_ura_pipeline);


-- 6. Unified Cross-Country Global Residential Transaction View (Conformed 16 Columns)
--    Designed so Japan (dwd_jp_real_estate_txn) plugs in seamlessly with one UNION ALL block.
CREATE OR REPLACE VIEW dwd_global_resi_txn AS
SELECT
    t.txn_id,
    'SG'                        AS country_code,
    '新加坡'                     AS country_zh,
    'sg_ura'                    AS source_name,
    t.txn_year,
    t.txn_quarter,
    t.txn_ym                    AS txn_month,
    '新加坡'                     AS metro_zh,
    COALESCE(p.area_tier_zh, '未知') AS area_tier_zh,
    COALESCE(t.district_zh, '第' || t.district_code || '邮区') AS district_zh,
    t.asset_category_zh,
    COALESCE(p.display_name_zh, t.project_name) AS asset_name,
    COALESCE(t.tenure_type_zh, '未知') AS tenure_zh,
    t.area_sqm,
    t.price_sgd                 AS price_local,
    'SGD'                       AS currency_code,
    t.price_cny,
    t.unit_price_cny_sqm,
    json_object(
        'property_key', t.property_key,
        'market_segment', t.market_segment,
        'sale_type_zh', t.sale_type_zh,
        'floor_range', t.floor_range,
        'psf_sgd', t.psf_sgd
    )                           AS ext_attrs_json
FROM dwd_sg_private_txn t
LEFT JOIN dim_sg_property p
    ON t.property_key = p.property_key

UNION ALL

SELECT
    h.txn_id,
    'SG'                        AS country_code,
    '新加坡'                     AS country_zh,
    'sg_hdb'                    AS source_name,
    h.txn_year,
    h.txn_quarter,
    h.txn_ym                    AS txn_month,
    '新加坡'                     AS metro_zh,
    COALESCE(h.area_tier_zh, '未知') AS area_tier_zh,
    h.town_zh                   AS district_zh,
    '公共组屋'                   AS asset_category_zh,
    h.town_zh || ' Blk ' || h.block_no || ' (' || h.flat_type_zh || ')' AS asset_name,
    '99年地契(组屋)'             AS tenure_zh,
    h.area_sqm,
    h.resale_price_sgd          AS price_local,
    'SGD'                       AS currency_code,
    h.price_cny,
    h.unit_price_cny_sqm,
    json_object(
        'property_key', h.property_key,
        'flat_type_zh', h.flat_type_zh,
        'remaining_lease_zh', h.remaining_lease_zh,
        'storey_range', h.storey_range,
        'is_million_dollar_hdb', h.is_million_dollar_hdb
    )                           AS ext_attrs_json
FROM dwd_sg_hdb_resale h;
