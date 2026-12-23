-- =============================================================================
-- Layer: DWS (Singapore High-Value Analytical Summary Tables)
-- =============================================================================

-- 1. Singapore Condo/Private Property Real Gross Rental Yield Leaderboard (Trailing 12 Months)
--    Joins real URA sales PSF vs real IRAS rental PSF + cross-checks against URA official rental median!
CREATE OR REPLACE TABLE dws_sg_property_yield_12m AS
WITH anchor AS (
    SELECT
        MAX(txn_ym) AS max_txn_ym,
        -- Rolling 12-month start based on latest transaction month
        strftime(
            strptime(MAX(txn_ym) || '-01', '%Y-%m-%d') - INTERVAL 11 MONTH,
            '%Y-%m'
        ) AS min_12m_ym
    FROM dwd_sg_private_txn
),
-- Canonical project profile (collapse multiple streets of same non-generic condo)
proj_profile AS (
    SELECT
        project_name_std,
        ANY_VALUE(property_key) AS canonical_property_key,
        ANY_VALUE(project_or_block_name) AS project_name,
        ANY_VALUE(project_name_zh) AS project_name_zh,
        ANY_VALUE(display_name_zh) AS display_name_zh,
        MODE(district_code) AS district_code,
        MODE(district_zh) AS district_zh,
        MODE(market_segment) AS market_segment,
        MODE(market_segment_zh) AS market_segment_zh,
        MODE(asset_category_zh) AS asset_category_zh,
        MODE(asset_subtype_zh) AS asset_subtype_zh,
        MODE(tenure_type_zh) FILTER (WHERE tenure_type_zh IS NOT NULL) AS tenure_type_zh,
        MIN(lease_start_year) AS lease_start_year,
        BOOL_OR(is_generic_placeholder) AS is_generic_placeholder,
        BOOL_OR(is_landed) AS is_landed
    FROM dim_sg_property
    WHERE housing_sector = 'PRIVATE'
    GROUP BY project_name_std
),
sales_12m AS (
    SELECT
        t.project_name_std,
        COUNT(*) AS txn_cnt_12m,
        ROUND(MEDIAN(t.psf_sgd), 2) AS median_sale_psf_sgd,
        ROUND(MEDIAN(t.psm_sgd), 2) AS median_sale_psm_sgd,
        ROUND(MEDIAN(t.unit_price_cny_sqm), 0) AS median_sale_cny_sqm,
        ROUND(MEDIAN(t.price_sgd), 0) AS median_sale_price_sgd,
        ROUND(MEDIAN(t.area_sqm), 1) AS median_sale_area_sqm,
        MAX(t.txn_ym) AS latest_txn_ym
    FROM dwd_sg_private_txn t
    CROSS JOIN anchor a
    WHERE t.txn_ym >= a.min_12m_ym
    GROUP BY t.project_name_std
),
rentals_12m AS (
    SELECT
        r.project_name_std,
        COUNT(*) AS rental_cnt_12m,
        ROUND(MEDIAN(r.est_rent_psf_sgd), 2) AS median_rent_psf_sgd,
        ROUND(MEDIAN(r.rent_sgd), 0) AS median_monthly_rent_sgd,
        MAX(r.lease_ym) AS latest_lease_ym
    FROM dwd_sg_private_rental r
    CROSS JOIN anchor a
    WHERE r.lease_ym >= a.min_12m_ym
      AND r.est_rent_psf_sgd IS NOT NULL
    GROUP BY r.project_name_std
),
official_latest AS (
    SELECT
        project_name_std,
        ref_period AS official_ref_period,
        ROUND(MEDIAN(official_rent_psf_median), 2) AS official_median_rent_psf
    FROM dwd_sg_rental_median_official
    GROUP BY project_name_std, ref_period
    QUALIFY DENSE_RANK() OVER (PARTITION BY project_name_std ORDER BY ref_period DESC) = 1
)
SELECT
    p.canonical_property_key AS property_key,
    p.project_name_std,
    p.project_name,
    p.project_name_zh,
    p.display_name_zh,
    p.district_code,
    p.district_zh,
    p.market_segment,
    p.market_segment_zh,
    p.asset_category_zh,
    p.asset_subtype_zh,
    p.tenure_type_zh,
    p.lease_start_year,
    a.min_12m_ym || ' ~ ' || a.max_txn_ym AS stat_window,
    s.txn_cnt_12m,
    s.median_sale_psf_sgd,
    s.median_sale_psm_sgd,
    s.median_sale_cny_sqm,
    s.median_sale_price_sgd,
    s.median_sale_area_sqm,
    r.rental_cnt_12m,
    r.median_rent_psf_sgd,
    r.median_monthly_rent_sgd,
    ROUND((r.median_rent_psf_sgd * 12.0 / s.median_sale_psf_sgd) * 100.0, 2) AS gross_yield_pct,
    o.official_ref_period,
    o.official_median_rent_psf,
    CASE
        WHEN o.official_median_rent_psf > 0
        THEN ROUND((o.official_median_rent_psf * 12.0 / s.median_sale_psf_sgd) * 100.0, 2)
        ELSE NULL
    END AS official_check_yield_pct,
    CASE
        WHEN o.official_median_rent_psf > 0
        THEN ROUND(ABS(r.median_rent_psf_sgd - o.official_median_rent_psf) / o.official_median_rent_psf * 100.0, 2)
        ELSE NULL
    END AS rent_psf_diff_vs_official_pct,
    s.latest_txn_ym,
    r.latest_lease_ym
FROM proj_profile p
CROSS JOIN anchor a
INNER JOIN sales_12m s
    ON p.project_name_std = s.project_name_std
INNER JOIN rentals_12m r
    ON p.project_name_std = r.project_name_std
LEFT JOIN official_latest o
    ON p.project_name_std = o.project_name_std
WHERE NOT p.is_generic_placeholder
  AND NOT p.is_landed
  AND s.median_sale_psf_sgd > 0
  AND r.median_rent_psf_sgd > 0;


-- 2. Singapore 28 Postal Districts Supply & Demand Pressure Summary
CREATE OR REPLACE TABLE dws_sg_district_supply_demand AS
WITH anchor AS (
    SELECT
        MAX(txn_ym) AS max_txn_ym,
        strftime(strptime(MAX(txn_ym) || '-01', '%Y-%m-%d') - INTERVAL 11 MONTH, '%Y-%m') AS min_12m_ym
    FROM dwd_sg_private_txn
),
sales_dist AS (
    SELECT
        t.district_code,
        COUNT(*) AS txn_cnt_12m,
        COUNT(*) FILTER (WHERE t.sale_type_code = '1') AS new_sale_cnt_12m,
        COUNT(*) FILTER (WHERE t.sale_type_code = '3') AS resale_cnt_12m,
        ROUND(MEDIAN(t.psf_sgd), 2) AS median_sale_psf_sgd,
        ROUND(MEDIAN(t.unit_price_cny_sqm), 0) AS median_sale_cny_sqm
    FROM dwd_sg_private_txn t
    CROSS JOIN anchor a
    WHERE t.txn_ym >= a.min_12m_ym
    GROUP BY t.district_code
),
rent_dist AS (
    SELECT
        r.district_code,
        COUNT(*) AS rental_cnt_12m,
        ROUND(MEDIAN(r.est_rent_psf_sgd), 2) AS median_rent_psf_sgd
    FROM dwd_sg_private_rental r
    CROSS JOIN anchor a
    WHERE r.lease_ym >= a.min_12m_ym
      AND r.est_rent_psf_sgd IS NOT NULL
    GROUP BY r.district_code
),
pipe_dist AS (
    SELECT
        district_code,
        COUNT(*) AS pipeline_project_cnt,
        SUM(total_units) AS pipeline_total_units,
        SUM(condo_units + apartment_units) AS pipeline_non_landed_units,
        SUM(landed_units) AS pipeline_landed_units
    FROM dwd_sg_supply_pipeline
    GROUP BY district_code
)
SELECT
    LPAD(TRIM(d.district_code), 2, '0') AS district_code,
    d.geo_key,
    d.district_zh,
    d.popular_landmarks_zh,
    d.default_segment AS market_segment,
    d.area_tier_zh,
    a.min_12m_ym || ' ~ ' || a.max_txn_ym AS stat_window,
    COALESCE(s.txn_cnt_12m, 0) AS txn_cnt_12m,
    COALESCE(s.new_sale_cnt_12m, 0) AS new_sale_cnt_12m,
    COALESCE(s.resale_cnt_12m, 0) AS resale_cnt_12m,
    s.median_sale_psf_sgd,
    s.median_sale_cny_sqm,
    COALESCE(r.rental_cnt_12m, 0) AS rental_cnt_12m,
    r.median_rent_psf_sgd,
    CASE
        WHEN s.median_sale_psf_sgd > 0 AND r.median_rent_psf_sgd > 0
        THEN ROUND((r.median_rent_psf_sgd * 12.0 / s.median_sale_psf_sgd) * 100.0, 2)
        ELSE NULL
    END AS district_gross_yield_pct,
    COALESCE(p.pipeline_project_cnt, 0) AS pipeline_project_cnt,
    COALESCE(p.pipeline_total_units, 0) AS pipeline_total_units,
    COALESCE(p.pipeline_non_landed_units, 0) AS pipeline_non_landed_units,
    CASE
        WHEN COALESCE(s.txn_cnt_12m, 0) > 0
        THEN ROUND(COALESCE(p.pipeline_total_units, 0) * 1.0 / s.txn_cnt_12m, 2)
        ELSE NULL
    END AS pipeline_to_annual_sales_ratio
FROM seed_sg_district d
CROSS JOIN anchor a
LEFT JOIN sales_dist s ON LPAD(TRIM(d.district_code), 2, '0') = s.district_code
LEFT JOIN rent_dist r  ON LPAD(TRIM(d.district_code), 2, '0') = r.district_code
LEFT JOIN pipe_dist p  ON LPAD(TRIM(d.district_code), 2, '0') = p.district_code
ORDER BY LPAD(TRIM(d.district_code), 2, '0');


-- 3. Singapore HDB 26 Towns Monthly Price & Million-Dollar Flat Trends
CREATE OR REPLACE TABLE dws_sg_hdb_town_monthly AS
SELECT
    txn_ym,
    txn_year,
    txn_quarter,
    town_en,
    town_zh,
    region_zh,
    area_tier_zh,
    COUNT(*) AS txn_cnt,
    COUNT(*) FILTER (WHERE is_million_dollar_hdb) AS million_dollar_cnt,
    ROUND(COUNT(*) FILTER (WHERE is_million_dollar_hdb) * 100.0 / COUNT(*), 2) AS million_dollar_share_pct,
    ROUND(MEDIAN(resale_price_sgd), 0) AS median_price_sgd,
    ROUND(MAX(resale_price_sgd), 0) AS max_price_sgd,
    ROUND(MEDIAN(psm_sgd), 2) AS median_psm_sgd,
    ROUND(MEDIAN(unit_price_cny_sqm), 0) AS median_cny_sqm,
    ROUND(MEDIAN(remaining_lease_years), 1) AS median_remaining_lease_years
FROM dwd_sg_hdb_resale
GROUP BY txn_ym, txn_year, txn_quarter, town_en, town_zh, region_zh, area_tier_zh;
