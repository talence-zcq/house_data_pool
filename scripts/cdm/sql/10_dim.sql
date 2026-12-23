-- =============================================================================
-- Layer: DIM (Conformed Utility Dimensions + Unified Singapore Property Master)
-- =============================================================================

-- 1. Exchange Rate Reference Table (from seeds/dim_fx_rate.csv)
CREATE OR REPLACE TABLE dim_fx_rate AS
SELECT
    UPPER(TRIM(currency_code)) AS currency_code,
    TRIM(currency_zh)          AS currency_zh,
    CAST(rate_to_cny AS DOUBLE) AS rate_to_cny,
    CAST(effective_date AS DATE) AS effective_date,
    TRIM(source_note)          AS source_note
FROM seed_fx_rate;


-- 2. Unified Cross-Country Geography Area Dimension
--    Currently covers Singapore 28 postal districts + 26 HDB towns.
--    Japan municipalities (XIT002) will union cleanly into this table once loaded.
CREATE OR REPLACE TABLE dim_geo_area AS
SELECT
    TRIM(geo_key)              AS geo_key,
    'SG'                       AS country_code,
    '新加坡'                    AS country_zh,
    '新加坡'                    AS metro_zh,
    'SG_DISTRICT'              AS geo_level,
    LPAD(TRIM(district_code), 2, '0') AS area_code,
    TRIM(district_en)          AS area_name_raw,
    TRIM(district_zh)          AS area_name_zh,
    TRIM(popular_landmarks_zh) AS area_tags_zh,
    TRIM(default_segment)      AS market_segment,
    TRIM(area_tier_zh)         AS area_tier_zh
FROM seed_sg_district

UNION ALL

SELECT
    TRIM(geo_key)              AS geo_key,
    'SG'                       AS country_code,
    '新加坡'                    AS country_zh,
    '新加坡'                    AS metro_zh,
    'SG_HDB_TOWN'              AS geo_level,
    UPPER(TRIM(town_en))       AS area_code,
    UPPER(TRIM(town_en))       AS area_name_raw,
    TRIM(town_zh)              AS area_name_zh,
    TRIM(region_zh)            AS area_tags_zh,
    CASE
        WHEN TRIM(area_tier_zh) = '核心区' THEN 'CCR'
        WHEN TRIM(area_tier_zh) = '中环区' THEN 'RCR'
        ELSE 'OCR'
    END                        AS market_segment,
    TRIM(area_tier_zh)         AS area_tier_zh
FROM seed_sg_town;


-- 3. Unified Singapore Property Master Dimension (Star-Schema Denormalized)
--    Combines ALL Singapore URA private projects (PROJECT grain) + HDB blocks (BLOCK grain)
--    into a single bilingual master table so fact tables only need ONE dim join.
CREATE OR REPLACE TABLE dim_sg_property AS
WITH ura_union_raw AS (
    SELECT
        UPPER(TRIM(project)) AS project_std,
        TRIM(project)        AS project_raw,
        UPPER(TRIM(street))  AS street_std,
        TRIM(street)         AS street_raw,
        LPAD(TRIM(district), 2, '0') AS district_code,
        NULLIF(TRIM(market_segment), '') AS market_segment,
        TRY_CAST(NULLIF(TRIM(x), '') AS DOUBLE) AS x_svy21,
        TRY_CAST(NULLIF(TRIM(y), '') AS DOUBLE) AS y_svy21,
        TRIM(property_type)  AS property_type_raw,
        TRIM(tenure)         AS tenure_raw,
        'sg_ura_txn'         AS src_group,
        1                    AS src_priority
    FROM stg_sg_ura_txn

    UNION ALL

    SELECT
        UPPER(TRIM(project)) AS project_std,
        TRIM(project)        AS project_raw,
        UPPER(TRIM(street))  AS street_std,
        TRIM(street)         AS street_raw,
        LPAD(TRIM(district), 2, '0') AS district_code,
        NULL                 AS market_segment,
        TRY_CAST(NULLIF(TRIM(x), '') AS DOUBLE) AS x_svy21,
        TRY_CAST(NULLIF(TRIM(y), '') AS DOUBLE) AS y_svy21,
        TRIM(property_type)  AS property_type_raw,
        NULL                 AS tenure_raw,
        'sg_ura_rental'      AS src_group,
        2                    AS src_priority
    FROM stg_sg_ura_rental

    UNION ALL

    SELECT
        UPPER(TRIM(project)) AS project_std,
        TRIM(project)        AS project_raw,
        UPPER(TRIM(street))  AS street_std,
        TRIM(street)         AS street_raw,
        LPAD(TRIM(district), 2, '0') AS district_code,
        NULL                 AS market_segment,
        TRY_CAST(NULLIF(TRIM(x), '') AS DOUBLE) AS x_svy21,
        TRY_CAST(NULLIF(TRIM(y), '') AS DOUBLE) AS y_svy21,
        'Non-landed Properties' AS property_type_raw,
        NULL                 AS tenure_raw,
        'sg_ura_rental'      AS src_group,
        3                    AS src_priority
    FROM stg_sg_ura_rental_median
),
ura_projects_agg AS (
    SELECT
        'SG_URA_' || SUBSTR(MD5(project_std || '|' || street_std), 1, 16) AS property_key,
        project_std,
        ANY_VALUE(project_raw) AS project_raw,
        street_std,
        ANY_VALUE(street_raw)  AS street_raw,
        MODE(district_code) FILTER (WHERE district_code IS NOT NULL AND district_code != '') AS district_code,
        MODE(market_segment) FILTER (WHERE market_segment IS NOT NULL) AS market_segment,
        AVG(x_svy21) FILTER (WHERE x_svy21 IS NOT NULL) AS x_svy21,
        AVG(y_svy21) FILTER (WHERE y_svy21 IS NOT NULL) AS y_svy21,
        -- Prefer specific txn property type (Condo/Apt/EC) over coarse rental property type
        COALESCE(
            MODE(property_type_raw) FILTER (WHERE src_priority = 1 AND property_type_raw IS NOT NULL),
            MODE(property_type_raw) FILTER (WHERE property_type_raw IS NOT NULL)
        ) AS primary_property_type_raw,
        CASE
            WHEN COUNT(*) FILTER (WHERE src_priority = 1) > 0 THEN 'sg_ura_txn'
            ELSE 'sg_ura_rental'
        END AS primary_src_group,
        MODE(tenure_raw) FILTER (WHERE tenure_raw IS NOT NULL AND tenure_raw != '' AND UPPER(tenure_raw) != 'NA') AS primary_tenure_raw
    FROM ura_union_raw
    WHERE project_std IS NOT NULL AND project_std != ''
    GROUP BY project_std, street_std
),
ura_dim AS (
    SELECT
        u.property_key,
        'SG'                        AS country_code,
        'PRIVATE'                   AS housing_sector,
        '私宅'                       AS housing_sector_zh,
        'PROJECT'                   AS entity_level,
        u.project_std               AS project_name_std,
        u.project_raw               AS project_or_block_name,
        hp.project_name_zh          AS project_name_zh,
        CASE
            WHEN hp.project_name_zh IS NOT NULL THEN u.project_raw || '（' || hp.project_name_zh || '）'
            ELSE u.project_raw
        END                         AS display_name_zh,
        u.street_raw                AS street_name,
        NULL                        AS block_no,
        u.district_code,
        'SG_D' || u.district_code   AS geo_key,
        d.district_en               AS district_en,
        d.district_zh               AS district_zh,
        d.popular_landmarks_zh      AS area_tags_zh,
        NULL                        AS town_en,
        NULL                        AS town_zh,
        COALESCE(u.market_segment, d.default_segment) AS market_segment,
        ms.label_zh                 AS market_segment_zh,
        d.area_tier_zh              AS area_tier_zh,
        u.primary_property_type_raw AS property_type_raw,
        COALESCE(pt.asset_category_zh, '公寓') AS asset_category_zh,
        COALESCE(pt.asset_subtype_zh, u.primary_property_type_raw) AS asset_subtype_zh,
        COALESCE(CAST(pt.is_landed AS BOOLEAN), FALSE) AS is_landed,
        u.primary_tenure_raw        AS tenure_raw,
        CASE
            WHEN u.primary_tenure_raw IS NULL THEN NULL
            WHEN LOWER(u.primary_tenure_raw) LIKE '%freehold%' THEN '永久地契'
            WHEN regexp_matches(LOWER(u.primary_tenure_raw), '999\s*yr') THEN '999年地契(类永久)'
            WHEN regexp_matches(LOWER(u.primary_tenure_raw), '99\s*yr') THEN '99年地契'
            WHEN regexp_matches(LOWER(u.primary_tenure_raw), '\d+\s*yr') THEN regexp_extract(u.primary_tenure_raw, '(\d+)', 1) || '年地契'
            ELSE u.primary_tenure_raw
        END                         AS tenure_type_zh,
        TRY_CAST(regexp_extract(u.primary_tenure_raw, 'from\s*(\d{4})', 1) AS INTEGER) AS lease_start_year,
        u.x_svy21,
        u.y_svy21,
        (
            u.project_std IN (
                'LANDED HOUSING DEVELOPMENT',
                'RESIDENTIAL APARTMENTS',
                'APARTMENT',
                'TERRACE HOUSE',
                'SEMI-DETACHED HOUSE',
                'DETACHED HOUSE',
                'CONDOMINIUM DEVELOPMENT'
            )
            OR u.project_std LIKE 'LANDED HOUSING%'
        )                           AS is_generic_placeholder
    FROM ura_projects_agg u
    LEFT JOIN seed_sg_district d
        ON u.district_code = LPAD(TRIM(d.district_code), 2, '0')
    LEFT JOIN seed_sg_enum ms
        ON ms.enum_group = 'market_segment'
       AND ms.raw_code = COALESCE(u.market_segment, d.default_segment)
    LEFT JOIN seed_property_type pt
        ON pt.source_group = u.primary_src_group
       AND pt.raw_type = u.primary_property_type_raw
    LEFT JOIN seed_sg_hot_projects hp
        ON hp.project_name_upper = u.project_std
),
hdb_blocks_agg AS (
    SELECT
        'SG_HDB_' || SUBSTR(MD5(UPPER(TRIM(town)) || '|' || UPPER(TRIM(block)) || '|' || UPPER(TRIM(street_name))), 1, 16) AS property_key,
        UPPER(TRIM(town))        AS town_en,
        TRIM(block)              AS block_no,
        TRIM(street_name)        AS street_name,
        MIN(TRY_CAST(lease_commence_date AS INTEGER)) AS lease_start_year
    FROM stg_sg_hdb_resale
    GROUP BY UPPER(TRIM(town)), UPPER(TRIM(block)), UPPER(TRIM(street_name)), TRIM(block), TRIM(street_name)
    QUALIFY ROW_NUMBER() OVER (PARTITION BY property_key ORDER BY lease_start_year ASC NULLS LAST) = 1
),
hdb_dim AS (
    SELECT
        h.property_key,
        'SG'                        AS country_code,
        'HDB'                       AS housing_sector,
        '组屋'                       AS housing_sector_zh,
        'BLOCK'                     AS entity_level,
        h.town_en || ' BLK ' || h.block_no AS project_name_std,
        'BLK ' || h.block_no || ' ' || h.street_name AS project_or_block_name,
        COALESCE(t.town_zh, h.town_en) || ' Blk ' || h.block_no AS project_name_zh,
        COALESCE(t.town_zh, h.town_en) || ' Blk ' || h.block_no || ' (' || h.street_name || ')' AS display_name_zh,
        h.street_name,
        h.block_no,
        NULL                        AS district_code,
        t.geo_key                   AS geo_key,
        NULL                        AS district_en,
        NULL                        AS district_zh,
        t.region_zh                 AS area_tags_zh,
        h.town_en,
        t.town_zh,
        CASE
            WHEN t.area_tier_zh = '核心区' THEN 'CCR'
            WHEN t.area_tier_zh = '中环区' THEN 'RCR'
            ELSE 'OCR'
        END                         AS market_segment,
        CASE
            WHEN t.area_tier_zh = '核心区' THEN '核心中央区(CCR)'
            WHEN t.area_tier_zh = '中环区' THEN '其他中央区(RCR)'
            ELSE '中央区以外(OCR)'
        END                         AS market_segment_zh,
        t.area_tier_zh              AS area_tier_zh,
        'HDB'                       AS property_type_raw,
        '公共组屋'                   AS asset_category_zh,
        '政府公共组屋(HDB)'          AS asset_subtype_zh,
        FALSE                       AS is_landed,
        '99 yrs HDB lease'          AS tenure_raw,
        '99年地契(组屋)'             AS tenure_type_zh,
        h.lease_start_year,
        NULL                        AS x_svy21,
        NULL                        AS y_svy21,
        FALSE                       AS is_generic_placeholder
    FROM hdb_blocks_agg h
    LEFT JOIN seed_sg_town t
        ON UPPER(TRIM(t.town_en)) = h.town_en
)
SELECT * FROM ura_dim
UNION ALL
SELECT * FROM hdb_dim;
