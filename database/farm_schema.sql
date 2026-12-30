CREATE TABLE IF NOT EXISTS ingestions_log (
    ingestion_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    file_name TEXT NOT NULL,
    file_hash VARCHAR(64) NOT NULL UNIQUE,
    file_type VARCHAR(50) NOT NULL,
    source_exported_at TIMESTAMP WITH TIME ZONE,
    ingested_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    status VARCHAR(20) NOT NULL,
    records_processed INT DEFAULT 0,
    coverage_report JSONB
);

CREATE TABLE IF NOT EXISTS animals (
    animal_uuid UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    gov_id VARCHAR(20) UNIQUE,
    farm_tag VARCHAR(20) NOT NULL,
    rfid_chip VARCHAR(30),
    dam_gov_id VARCHAR(20),
    birth_date DATE,
    sex CHAR(1),
    breed VARCHAR(20),
    herd_status VARCHAR(20) NOT NULL DEFAULT 'ACTIVE',
    current_group VARCHAR(50),
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS animal_identifiers (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    animal_uuid UUID REFERENCES animals(animal_uuid),
    source_system VARCHAR(30) NOT NULL,
    external_id VARCHAR(50) NOT NULL,
    valid_from DATE NOT NULL,
    valid_to DATE,
    UNIQUE (source_system, external_id, valid_from)
);

CREATE TABLE IF NOT EXISTS cattle_master_state (
    animal_uuid UUID PRIMARY KEY REFERENCES animals(animal_uuid),
    farm_tag VARCHAR(20) NOT NULL,
    herd_status VARCHAR(20) NOT NULL,
    current_group VARCHAR(50),
    last_milk_date DATE,
    last_daily_yield DECIMAL(6,2),
    weekly_ecm DECIMAL(6,2),
    last_milk_source VARCHAR(30),
    data_freshness JSONB,
    marked_for_exit BOOLEAN NOT NULL DEFAULT FALSE,
    needs_review BOOLEAN DEFAULT FALSE,
    review_reason TEXT,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS events_ledger (
    event_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    animal_uuid UUID REFERENCES animals(animal_uuid),
    event_category VARCHAR(30) NOT NULL,
    event_date TIMESTAMP WITH TIME ZONE NOT NULL,
    source_system VARCHAR(30) NOT NULL,
    ingestion_id UUID REFERENCES ingestions_log(ingestion_id),
    numeric_value DECIMAL(10,3),
    payload JSONB NOT NULL,
    UNIQUE (animal_uuid, event_category, event_date, source_system)
);

CREATE TABLE IF NOT EXISTS chat_sessions (
    session_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    farm_id VARCHAR(20) NOT NULL,
    title TEXT,
    summary TEXT,
    summarized_count INT NOT NULL DEFAULT 0,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_chat_sessions_farm_updated
    ON chat_sessions (farm_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS chat_messages (
    message_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    session_id UUID NOT NULL REFERENCES chat_sessions(session_id) ON DELETE CASCADE,
    role VARCHAR(20) NOT NULL CHECK (role IN ('user', 'assistant')),
    content TEXT NOT NULL,
    tool_calls JSONB,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_chat_messages_session_created
    ON chat_messages (session_id, created_at ASC);

CREATE TABLE IF NOT EXISTS afimilk_daily_metrics (
    metric_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    animal_uuid UUID REFERENCES animals(animal_uuid),
    farm_tag VARCHAR(20) NOT NULL,
    report_date DATE NOT NULL,
    report_slot VARCHAR(10) NOT NULL,
    report_at TIMESTAMP WITH TIME ZONE NOT NULL,
    ingestion_id UUID REFERENCES ingestions_log(ingestion_id),
    group_no VARCHAR(20),
    lactation INT,
    days_in_milk INT,
    insem_count INT,
    days_after_insem INT,
    gynecological_status VARCHAR(50),
    daily_yield DECIMAL(6,2),
    total_milk_yield DECIMAL(10,2),
    ecm_today DECIMAL(6,2),
    ecm_lactation DECIMAL(10,2),
    daily_fat DECIMAL(6,3),
    avg_fat_lactation DECIMAL(6,3),
    daily_protein DECIMAL(6,3),
    avg_protein_lactation DECIMAL(6,3),
    peak_milk_yield DECIMAL(6,2),
    persistency_pct DECIMAL(6,2),
    intake_day_minus_1 DECIMAL(8,2),
    intake_day_minus_2 DECIMAL(8,2),
    iof_21_49 DECIMAL(8,2),
    iof_21_70 DECIMAL(8,2),
    iof_21_98 DECIMAL(8,2),
    iof_21_147 DECIMAL(8,2),
    rumination_minutes INT,
    eating_minutes INT,
    dry_quarter VARCHAR(30),
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    UNIQUE (farm_tag, report_date, report_slot)
);

CREATE INDEX IF NOT EXISTS idx_afimilk_metrics_date
    ON afimilk_daily_metrics (report_date DESC, report_slot DESC);

CREATE INDEX IF NOT EXISTS idx_afimilk_metrics_animal
    ON afimilk_daily_metrics (animal_uuid, report_date DESC);

CREATE TABLE IF NOT EXISTS farm_reference_tables (
    table_key VARCHAR(64) PRIMARY KEY,
    catalog_name VARCHAR(80),
    title TEXT,
    hebrew_name TEXT,
    command_id INT,
    headers JSONB NOT NULL,
    row_count INT NOT NULL DEFAULT 0,
    report_date DATE,
    source_file TEXT,
    ingestion_id UUID REFERENCES ingestions_log(ingestion_id),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS farm_reference_rows (
    ref_row_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    table_key VARCHAR(64) NOT NULL REFERENCES farm_reference_tables(table_key) ON DELETE CASCADE,
    row_index INT NOT NULL,
    item_code VARCHAR(64),
    item_name TEXT,
    is_active BOOLEAN,
    row_data JSONB NOT NULL,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    UNIQUE (table_key, row_index)
);

CREATE INDEX IF NOT EXISTS idx_farm_ref_rows_table_code
    ON farm_reference_rows (table_key, item_code);

CREATE INDEX IF NOT EXISTS idx_farm_ref_rows_table_name
    ON farm_reference_rows (table_key, item_name);

CREATE TABLE IF NOT EXISTS afimilk_rumination_history (
    history_id BIGSERIAL PRIMARY KEY,
    animal_uuid UUID REFERENCES animals(animal_uuid),
    farm_tag TEXT NOT NULL,
    report_date DATE NOT NULL,
    daily_rumination_min INTEGER,
    daily_eating_min INTEGER,
    rumin_session1_min INTEGER,
    rumin_session2_min INTEGER,
    rumin_deviation_pct NUMERIC(6,2),
    eating_session1_min INTEGER,
    eating_session2_min INTEGER,
    eating_deviation_pct NUMERIC(6,2),
    source_name TEXT NOT NULL DEFAULT 'INGESTION_DATA',
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (farm_tag, report_date)
);

CREATE INDEX IF NOT EXISTS idx_afimilk_rum_tag_date
    ON afimilk_rumination_history (farm_tag, report_date DESC);

CREATE INDEX IF NOT EXISTS idx_afimilk_rum_uuid_date
    ON afimilk_rumination_history (animal_uuid, report_date DESC);

CREATE TABLE IF NOT EXISTS noa_daily_milk (
    milk_id BIGSERIAL PRIMARY KEY,
    animal_uuid UUID REFERENCES animals(animal_uuid),
    farm_tag TEXT NOT NULL,
    milk_date DATE NOT NULL,
    lactation INTEGER,
    days_in_milk INTEGER,
    group_name TEXT,
    milk_kg NUMERIC(8,2),
    milkings_count INTEGER,
    aff_group_1 TEXT,
    aff_group_2 TEXT,
    aff_group_3 TEXT,
    ingestion_id UUID REFERENCES ingestions_log(ingestion_id),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (farm_tag, milk_date)
);

CREATE INDEX IF NOT EXISTS idx_noa_daily_milk_tag_date
    ON noa_daily_milk (farm_tag, milk_date DESC);

CREATE INDEX IF NOT EXISTS idx_noa_daily_milk_uuid_date
    ON noa_daily_milk (animal_uuid, milk_date DESC);

CREATE TABLE IF NOT EXISTS cattleeye_observations (
    obs_id BIGSERIAL PRIMARY KEY,
    animal_uuid UUID REFERENCES animals(animal_uuid),
    raw_cow_id TEXT NOT NULL,
    farm_tag TEXT,
    observed_at_utc TIMESTAMPTZ NOT NULL,
    observed_date_il DATE NOT NULL,
    mobility_score NUMERIC(6,2),
    bcs NUMERIC(5,2),
    source_file TEXT,
    ingestion_id UUID REFERENCES ingestions_log(ingestion_id),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (raw_cow_id, observed_at_utc)
);

CREATE INDEX IF NOT EXISTS idx_cattleeye_obs_uuid_date
    ON cattleeye_observations (animal_uuid, observed_date_il DESC, observed_at_utc DESC);

CREATE INDEX IF NOT EXISTS idx_cattleeye_obs_date
    ON cattleeye_observations (observed_date_il DESC);

CREATE TABLE IF NOT EXISTS cattleeye_tags (
    tag_id BIGSERIAL PRIMARY KEY,
    animal_uuid UUID REFERENCES animals(animal_uuid),
    raw_cow_id TEXT NOT NULL UNIQUE,
    farm_tag TEXT,
    mobility_score NUMERIC(6,2),
    tags JSONB NOT NULL DEFAULT '[]'::jsonb,
    synced_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS afimilk_live_feed_status (
    feed_key VARCHAR(40) PRIMARY KEY,
    last_report_at TIMESTAMPTZ NOT NULL,
    last_file_name TEXT NOT NULL,
    active_count INT NOT NULL DEFAULT 0,
    active_cows JSONB NOT NULL DEFAULT '[]'::jsonb,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS afimilk_ready_for_insem (
    ready_id BIGSERIAL PRIMARY KEY,
    animal_uuid UUID REFERENCES animals(animal_uuid),
    farm_tag VARCHAR(20) NOT NULL,
    cow_flags VARCHAR(16) NOT NULL DEFAULT '',
    report_date DATE NOT NULL,
    first_seen_at TIMESTAMPTZ NOT NULL,
    last_seen_at TIMESTAMPTZ NOT NULL,
    branch TEXT,
    group_no VARCHAR(20),
    gynecological_status TEXT,
    lactation INT,
    insem_count INT,
    age_months NUMERIC(6,2),
    days_in_milk INT,
    avg_daily_milk NUMERIC(6,2),
    days_after_heat INT,
    days_after_insem INT,
    heat_onset TEXT,
    heat_end TEXT,
    insem_window TEXT,
    conception_chance TEXT,
    activity_dev_1 INT,
    activity_dev_2 INT,
    days_since_group_change INT,
    days_since_trim INT,
    days_after_preg_check INT,
    rec_bull_1_id TEXT,
    rec_bull_1_name TEXT,
    rec_bull_2_id TEXT,
    rec_bull_2_name TEXT,
    alert_code TEXT,
    source_file TEXT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (farm_tag, report_date)
);

CREATE INDEX IF NOT EXISTS idx_afi_ready_date
    ON afimilk_ready_for_insem (report_date DESC, last_seen_at DESC);

CREATE TABLE IF NOT EXISTS afimilk_health_anomalies (
    anom_id BIGSERIAL PRIMARY KEY,
    animal_uuid UUID REFERENCES animals(animal_uuid),
    farm_tag VARCHAR(20) NOT NULL,
    cow_flags VARCHAR(16) NOT NULL DEFAULT '',
    report_date DATE NOT NULL,
    report_at TIMESTAMPTZ NOT NULL,
    group_no VARCHAR(20),
    days_in_milk INT,
    eats_flag VARCHAR(16),
    avg_daily_milk NUMERIC(6,2),
    yield_rate_dev_1 INT,
    yield_rate_dev_2 INT,
    cond_dev_1 INT,
    cond_dev_2 INT,
    pct_dev_1 INT,
    pct_dev_2 INT,
    daily_yield_dev_pct INT,
    daily_yield NUMERIC(6,2),
    alert_code TEXT,
    source_file TEXT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (farm_tag, report_date)
);

CREATE INDEX IF NOT EXISTS idx_afi_health_anom_date
    ON afimilk_health_anomalies (report_date DESC, report_at DESC);

-- ---------------------------------------------------------------------------
-- Canonical Event View: deduplicates cross-source overlap while preserving raw ledger
-- Priority 1: Dedicated NOA reports (DIAG_TREAT, INSEM, CALVING, ABORTION, DRY_OFF, EXIT, VET_VISIT*)
-- Priority 2: Bulk legacy / snapshot / milking (NOA_YEZIA, ICBA_DAT, NOA_HERD)
-- Priority 3: Summary noa_allevents duplicates (kept only when Priority 1/2 absent on same cow+day+category)
-- ---------------------------------------------------------------------------
CREATE OR REPLACE VIEW v_canonical_events AS
WITH normalized AS (
    SELECT
        event_id,
        animal_uuid,
        CASE
            WHEN event_category = 'INSEMINATION' THEN 'INSEM'
            ELSE event_category
        END AS canonical_category,
        event_category AS raw_category,
        event_date,
        event_date::date AS event_day,
        source_system,
        ingestion_id,
        numeric_value,
        payload,
        CASE
            WHEN source_system = 'NOA_EVENTS'
                 AND COALESCE(payload->>'event_type', '') NOT IN (
                     'אבחנות וטיפולים', 'הזרעות', 'המלטות', 'הפלות', 'יבושים', 'יציאות'
                 ) THEN 1
            WHEN source_system = 'NOA_YEZIA' THEN 2
            WHEN source_system = 'NOA_EVENTS' THEN 3
            ELSE 2
        END AS source_priority
    FROM events_ledger
),
best_tier AS (
    SELECT
        animal_uuid,
        canonical_category,
        event_day,
        MIN(source_priority) AS min_priority
    FROM normalized
    GROUP BY animal_uuid, canonical_category, event_day
),
deduped AS (
    SELECT
        n.*,
        ROW_NUMBER() OVER (
            PARTITION BY
                n.animal_uuid,
                n.canonical_category,
                n.event_day,
                COALESCE(n.payload->>'event_type', ''),
                COALESCE((n.payload->'fields')::jsonb - '#' - 'סמן', n.payload::jsonb - '#' - 'סמן')
            ORDER BY n.event_date DESC, n.event_id DESC
        ) AS dup_rn
    FROM normalized n
    JOIN best_tier b
      ON n.animal_uuid = b.animal_uuid
     AND n.canonical_category = b.canonical_category
     AND n.event_day = b.event_day
     AND n.source_priority = b.min_priority
)
SELECT
    d.event_id,
    d.animal_uuid,
    d.canonical_category AS event_category,
    d.raw_category,
    d.event_date,
    d.event_day,
    d.source_system,
    d.ingestion_id,
    d.numeric_value,
    d.payload,
    d.source_priority
FROM deduped d
WHERE d.dup_rn = 1;

ALTER TABLE animals ADD COLUMN IF NOT EXISTS genetic_ecm_bv DECIMAL(8,2);

CREATE TABLE IF NOT EXISTS bull_genetic_merits (
    bull_id VARCHAR(30) PRIMARY KEY,
    bull_name TEXT,
    breed VARCHAR(40),
    ecm_bv DECIMAL(8,2),
    ecm_pd20 DECIMAL(8,2),
    milk_kg DECIMAL(8,2),
    fat_kg DECIMAL(8,2),
    protein_kg DECIMAL(8,2),
    ati DECIMAL(8,2),
    source_name TEXT,
    proof_date DATE,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

-- =========================================================================
-- 13. BakAI-II Native Treatments & Injections Unified Schema
-- =========================================================================

CREATE TABLE IF NOT EXISTS method_catalog (
    method_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    farm_id VARCHAR(20) NOT NULL DEFAULT '0320013',
    name TEXT NOT NULL,
    noa_treatment_code VARCHAR(32),
    noa_treatment_name TEXT,
    verb TEXT,
    info_url TEXT,
    icon_url TEXT,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    UNIQUE (farm_id, name)
);

CREATE TABLE IF NOT EXISTS drug_catalog (
    drug_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    farm_id VARCHAR(20) NOT NULL DEFAULT '0320013',
    name TEXT NOT NULL,
    noa_code VARCHAR(32),
    noa_name TEXT,
    noa_group TEXT,
    package_type TEXT,
    package_volume TEXT,
    unit TEXT,
    in_farmer_use BOOLEAN,
    available_in_noa BOOLEAN,
    dose TEXT,
    default_injections TEXT,
    per_day TEXT,
    milk_discard_days INTEGER,
    meat_discard_days INTEGER, -- NULL unless explicitly verified; never coerce NULL -> 0
    allowed_pregnant TEXT,
    method TEXT,
    info_url TEXT,
    description TEXT,
    source_flags JSONB DEFAULT '{}'::jsonb,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    UNIQUE (farm_id, name)
);
CREATE INDEX IF NOT EXISTS idx_drug_catalog_farm_noa ON drug_catalog (farm_id, noa_code);

CREATE TABLE IF NOT EXISTS drug_code_map (
    map_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    farm_id VARCHAR(20) NOT NULL DEFAULT '0320013',
    app_drug TEXT NOT NULL,
    noa_code VARCHAR(32),
    noa_name TEXT,
    confidence TEXT,
    verified BOOLEAN NOT NULL DEFAULT FALSE,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    UNIQUE (farm_id, app_drug)
);

CREATE TABLE IF NOT EXISTS treatment_tasks (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    farm_id VARCHAR(20) NOT NULL DEFAULT '0320013',
    injection_date DATE NOT NULL,
    section VARCHAR(24) NOT NULL CHECK (section IN ('treatment', 'sync', 'discard')),
    cow_number VARCHAR(32) NOT NULL,
    drug TEXT NOT NULL,
    treatment_type TEXT,
    dose TEXT,
    times_per_day TEXT,
    start_date DATE,
    end_date DATE,
    done BOOLEAN NOT NULL DEFAULT FALSE,
    done_at TIMESTAMP WITH TIME ZONE,
    done_by TEXT,
    done_by_code_id UUID,
    source VARCHAR(32) NOT NULL DEFAULT 'manual',
    reason TEXT,
    reason_noa_code INTEGER,
    reason_noa_name TEXT,
    reason_leg TEXT,
    reason_note TEXT,
    pregnant_warning BOOLEAN NOT NULL DEFAULT FALSE,
    pregnant_days INTEGER,
    pregnant_warning_text TEXT,
    milk_discard_required BOOLEAN NOT NULL DEFAULT FALSE,
    milk_discard_until DATE,
    milk_ok_date DATE,
    meat_discard_days INTEGER,
    meat_ok_date DATE,
    image_url TEXT,
    method_image_url TEXT,
    protocol_name TEXT,
    protocol_steps TEXT,
    notes TEXT,
    external_key TEXT,
    protocol_id UUID,
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE,
    created_by TEXT,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    UNIQUE (farm_id, external_key)
);
CREATE INDEX IF NOT EXISTS idx_treatment_tasks_farm_date ON treatment_tasks (farm_id, injection_date DESC, cow_number) WHERE is_deleted = FALSE;
CREATE INDEX IF NOT EXISTS idx_treatment_tasks_cow ON treatment_tasks (farm_id, cow_number, injection_date DESC) WHERE is_deleted = FALSE;

CREATE TABLE IF NOT EXISTS sync_protocols (
    protocol_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    farm_id VARCHAR(20) NOT NULL DEFAULT '0320013',
    protocol_type VARCHAR(32) NOT NULL CHECK (protocol_type IN ('sync', 'double_ovsynch', 'calf_diarrhea')),
    cow_number VARCHAR(32) NOT NULL,
    group_num TEXT,
    start_date DATE,
    note TEXT,
    marked_exit TEXT,
    previous_sync TEXT,
    steps_json JSONB DEFAULT '[]'::jsonb,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    external_key TEXT,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    UNIQUE (farm_id, external_key)
);

CREATE TABLE IF NOT EXISTS treatment_rules_config (
    farm_id VARCHAR(20) PRIMARY KEY,
    rules_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    notes TEXT,
    updated_by TEXT,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS treatment_sync_meta (
    farm_id VARCHAR(20) PRIMARY KEY,
    synced_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    source_name TEXT,
    details JSONB DEFAULT '{}'::jsonb
);

CREATE TABLE IF NOT EXISTS app_state_versions (
    farm_id VARCHAR(20) NOT NULL,
    app_key VARCHAR(40) NOT NULL,
    version BIGINT NOT NULL DEFAULT 1,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    PRIMARY KEY (farm_id, app_key)
);

CREATE TABLE IF NOT EXISTS noa_treatment_outbox (
    outbox_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    farm_id VARCHAR(20) NOT NULL DEFAULT '0320013',
    task_id UUID REFERENCES treatment_tasks(id) ON DELETE CASCADE,
    cow_number VARCHAR(32) NOT NULL,
    treatment_date DATE NOT NULL,
    app_drug TEXT NOT NULL,
    noa_drug_code VARCHAR(32),
    noa_drug_name TEXT,
    noa_diag_code INTEGER,
    noa_diag_name TEXT,
    noa_treat_code INTEGER,
    verb TEXT,
    dose TEXT,
    times_per_day TEXT,
    repeat_days INTEGER DEFAULT 1,
    notes TEXT,
    queue_line TEXT,
    status VARCHAR(20) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'needs_review', 'sent', 'verified', 'skipped', 'failed')),
    error_message TEXT,
    claim_token TEXT,
    lease_until TIMESTAMPTZ,
    attempt_count INTEGER NOT NULL DEFAULT 0,
    write_stage TEXT,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    UNIQUE (farm_id, cow_number, treatment_date, app_drug)
);

-- Shared lock schema reserved cleanly for Inseminator & Vet Visit apps
CREATE TABLE IF NOT EXISTS cow_work_claims (
    claim_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    farm_id VARCHAR(20) NOT NULL,
    app_key VARCHAR(32) NOT NULL,
    work_date DATE NOT NULL,
    cow_number VARCHAR(32) NOT NULL,
    claimed_by TEXT NOT NULL,
    claimed_code_id UUID,
    device_id TEXT,
    claimed_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    expires_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT (NOW() + INTERVAL '30 minutes'),
    UNIQUE (farm_id, app_key, work_date, cow_number)
);

-- ============================================================
-- Vet Visit App
-- ============================================================

CREATE TABLE IF NOT EXISTS vet_visits (
    visit_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    farm_id VARCHAR(20) NOT NULL DEFAULT '0320013',
    visit_date DATE NOT NULL,
    vet_name TEXT,
    status VARCHAR(24) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'completed', 'archived')),
    notes TEXT,
    created_by TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (farm_id, visit_date)
);

CREATE TABLE IF NOT EXISTS vet_voice_recordings (
    recording_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    farm_id VARCHAR(20) NOT NULL DEFAULT '0320013',
    visit_date DATE NOT NULL,
    cow_number VARCHAR(32) NOT NULL,
    mime_type TEXT NOT NULL DEFAULT 'audio/webm',
    audio_bytes BYTEA NOT NULL,
    duration_sec NUMERIC(7,2),
    transcript TEXT,
    extracted_json JSONB DEFAULT '{}'::jsonb,
    ai_model TEXT,
    created_by TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_vet_recordings_cow
    ON vet_voice_recordings (farm_id, cow_number, visit_date DESC, created_at DESC);

CREATE TABLE IF NOT EXISTS vet_visit_cows (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    visit_id UUID REFERENCES vet_visits(visit_id) ON DELETE CASCADE,
    farm_id VARCHAR(20) NOT NULL DEFAULT '0320013',
    visit_date DATE NOT NULL,
    cow_number VARCHAR(32) NOT NULL,
    group_num TEXT,
    reason TEXT,
    visit_type TEXT,
    cow_status TEXT,
    diagnoses_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    treatments_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    expected_codes_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    vet_bcs NUMERIC(4,2),
    vet_notes TEXT,
    raw_transcript TEXT,
    smart_brief TEXT,
    primary_recording_id UUID REFERENCES vet_voice_recordings(recording_id) ON DELETE SET NULL,
    caught BOOLEAN NOT NULL DEFAULT FALSE,
    caught_by TEXT,
    caught_at TIMESTAMPTZ,
    catch_irrelevant BOOLEAN NOT NULL DEFAULT FALSE,
    catch_irrelevant_reason TEXT,
    added_in_app BOOLEAN NOT NULL DEFAULT FALSE,
    needs_followup BOOLEAN NOT NULL DEFAULT FALSE,
    send_to_trim BOOLEAN NOT NULL DEFAULT FALSE,
    sync_candidate BOOLEAN NOT NULL DEFAULT FALSE,
    deleted_in_app BOOLEAN NOT NULL DEFAULT FALSE,
    sync_approved BOOLEAN,
    sync_treat_name TEXT,
    status VARCHAR(24) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'in_progress', 'completed', 'cancelled')),
    examined_by TEXT,
    examined_at TIMESTAMPTZ,
    external_key TEXT,
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (farm_id, visit_date, cow_number)
);

CREATE INDEX IF NOT EXISTS idx_vet_visit_cows_date
    ON vet_visit_cows (farm_id, visit_date DESC, cow_number) WHERE is_deleted = FALSE;

CREATE TABLE IF NOT EXISTS vet_followup_summons (
    summon_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    farm_id VARCHAR(20) NOT NULL DEFAULT '0320013',
    cow_number VARCHAR(32) NOT NULL,
    target_date DATE NOT NULL,
    source_diag_date DATE,
    reason TEXT,
    summon_kind VARCHAR(24) NOT NULL DEFAULT 'חוזר',
    status VARCHAR(24) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'added', 'dismissed')),
    added_visit_date DATE,
    notes TEXT,
    external_key TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (farm_id, cow_number, target_date)
);

CREATE TABLE IF NOT EXISTS noa_vet_outbox (
    outbox_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    farm_id VARCHAR(20) NOT NULL DEFAULT '0320013',
    cow_visit_id UUID REFERENCES vet_visit_cows(id) ON DELETE CASCADE,
    cow_number VARCHAR(32) NOT NULL,
    visit_date DATE NOT NULL,
    event_kind VARCHAR(32) NOT NULL DEFAULT 'vet_exam',
    diag_name TEXT,
    noa_diag_code INTEGER,
    treat_name TEXT,
    noa_treat_code INTEGER,
    drug_name TEXT,
    noa_drug_code TEXT,
    vet_bcs NUMERIC(4,2),
    notes TEXT,
    status VARCHAR(20) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'needs_review', 'sent', 'verified', 'failed', 'skipped')),
    error_message TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- ============================================================
-- Mating Engine & Inseminator App (3 Sion + 3 Fertility Split)
-- ============================================================

CREATE TABLE IF NOT EXISTS bull_catalog (
    bull_pk UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    farm_id VARCHAR(20) NOT NULL DEFAULT '0320013',
    bull_id VARCHAR(32) NOT NULL,
    bull_name TEXT NOT NULL,
    company VARCHAR(24) NOT NULL DEFAULT 'שיאון',
    is_dairy BOOLEAN NOT NULL DEFAULT TRUE,
    is_beef BOOLEAN NOT NULL DEFAULT FALSE,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    on_board BOOLEAN NOT NULL DEFAULT TRUE,
    is_sexed BOOLEAN NOT NULL DEFAULT FALSE,
    sire_id TEXT,
    sire_name TEXT,
    mgs_id TEXT,
    mgs_name TEXT,
    milk_bv NUMERIC(8,2),
    fat_bv NUMERIC(8,2),
    fat_pct_bv NUMERIC(6,3),
    protein_bv NUMERIC(8,2),
    protein_pct_bv NUMERIC(6,3),
    ecm_bv NUMERIC(8,2),
    pi_score NUMERIC(8,2),
    fertility_index NUMERIC(6,2),
    scs_score NUMERIC(6,2),
    calving_ease NUMERIC(6,2),
    in_stock BOOLEAN NOT NULL DEFAULT TRUE,
    source TEXT,
    raw_payload JSONB DEFAULT '{}'::jsonb,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (farm_id, bull_id)
);

CREATE INDEX IF NOT EXISTS idx_bull_catalog_company
    ON bull_catalog (farm_id, company, is_active, on_board);

CREATE TABLE IF NOT EXISTS cow_pedigree_merits (
    farm_id VARCHAR(20) NOT NULL DEFAULT '0320013',
    farm_tag VARCHAR(20) NOT NULL,
    gov_id TEXT,
    cow_name TEXT,
    group_num TEXT,
    lactation INTEGER,
    age_months NUMERIC(6,2),
    is_heifer BOOLEAN NOT NULL DEFAULT FALSE,
    dam_gov_id TEXT,
    sire_id TEXT,
    sire_name TEXT,
    mgs_id TEXT,
    mgs_name TEXT,
    mmgs_id TEXT,
    mmgs_name TEXT,
    milk_bv NUMERIC(8,2),
    fat_bv NUMERIC(8,2),
    protein_bv NUMERIC(8,2),
    ecm_bv NUMERIC(8,2),
    pi_score NUMERIC(8,2),
    calving_ease NUMERIC(6,2),
    proven_305_milk NUMERIC(8,2),
    proven_305_ecm NUMERIC(8,2),
    extended_traits JSONB NOT NULL DEFAULT '{}'::jsonb,
    source TEXT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (farm_id, farm_tag)
);

CREATE TABLE IF NOT EXISTS mating_criteria (
    farm_id VARCHAR(20) PRIMARY KEY DEFAULT '0320013',
    criteria_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    perion_board_url TEXT,
    sion_board_url TEXT DEFAULT 'https://akol.co.il/SionFin/Bulls/Read',
    updated_by TEXT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS mating_recommendations (
    rec_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    farm_id VARCHAR(20) NOT NULL DEFAULT '0320013',
    farm_tag VARCHAR(20) NOT NULL,
    gov_id TEXT,
    cow_name TEXT,
    group_num TEXT,
    lactation INTEGER,
    cow_pi NUMERIC(8,2),
    cow_milk_bv NUMERIC(8,2),
    cow_ecm_bv NUMERIC(8,2),
    sion_bulls JSONB NOT NULL DEFAULT '[]'::jsonb,
    fertility_bulls JSONB NOT NULL DEFAULT '[]'::jsonb,
    beef_recommended BOOLEAN NOT NULL DEFAULT FALSE,
    beef_reasons JSONB NOT NULL DEFAULT '[]'::jsonb,
    best_sion_bull_id TEXT,
    best_sion_bull_name TEXT,
    best_fertility_bull_id TEXT,
    best_fertility_bull_name TEXT,
    engine_version TEXT DEFAULT 'bakai2-mating-v1',
    computed_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (farm_id, farm_tag)
);

CREATE INDEX IF NOT EXISTS idx_mating_recs_farm_tag
    ON mating_recommendations (farm_id, farm_tag);

CREATE TABLE IF NOT EXISTS insem_visits (
    visit_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    farm_id VARCHAR(20) NOT NULL DEFAULT '0320013',
    visit_date DATE NOT NULL,
    company VARCHAR(24) NOT NULL DEFAULT 'שיאון',
    inseminator_name TEXT,
    status VARCHAR(24) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'completed')),
    message_text TEXT,
    message_sent_at TIMESTAMPTZ,
    created_by TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (farm_id, visit_date)
);

CREATE TABLE IF NOT EXISTS insem_candidates (
    candidate_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    farm_id VARCHAR(20) NOT NULL DEFAULT '0320013',
    visit_id UUID REFERENCES insem_visits(visit_id) ON DELETE SET NULL,
    work_date DATE NOT NULL,
    cow_number VARCHAR(32) NOT NULL,
    group_num TEXT,
    lactation INTEGER,
    insem_count INTEGER,
    days_in_milk INTEGER,
    gynec_status TEXT,
    source VARCHAR(32) NOT NULL DEFAULT 'manual',
    heat_onset TEXT,
    insem_window TEXT,
    conception_chance TEXT,
    is_heifer BOOLEAN NOT NULL DEFAULT FALSE,
    in_visit BOOLEAN NOT NULL DEFAULT FALSE,
    caught BOOLEAN NOT NULL DEFAULT FALSE,
    caught_by TEXT,
    caught_at TIMESTAMPTZ,
    status VARCHAR(24) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'in_progress', 'completed', 'skipped', 'cancelled')),
    insem_company VARCHAR(24),
    chosen_bull_id TEXT,
    chosen_bull_name TEXT,
    manual_bull_id TEXT,
    manual_bull_name TEXT,
    is_beef BOOLEAN NOT NULL DEFAULT FALSE,
    submission_reason TEXT,
    not_insem_reason TEXT,
    recorded_by TEXT,
    recorded_at TIMESTAMPTZ,
    notes TEXT,
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (farm_id, work_date, cow_number)
);

CREATE TABLE IF NOT EXISTS insem_catch_extras (
    extra_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    farm_id VARCHAR(20) NOT NULL DEFAULT '0320013',
    work_date DATE NOT NULL,
    cow_number VARCHAR(32) NOT NULL,
    reason_short TEXT NOT NULL,
    reason_full TEXT,
    reason_code TEXT,
    worker_name TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_insem_candidates_date
    ON insem_candidates (farm_id, work_date DESC, cow_number) WHERE is_deleted = FALSE;

CREATE TABLE IF NOT EXISTS insem_executions (
    exec_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    farm_id VARCHAR(20) NOT NULL DEFAULT '0320013',
    candidate_id UUID REFERENCES insem_candidates(candidate_id) ON DELETE SET NULL,
    work_date DATE NOT NULL,
    insem_time TIME,
    cow_number VARCHAR(32) NOT NULL,
    company VARCHAR(24) NOT NULL,
    bull_id VARCHAR(32) NOT NULL,
    bull_name TEXT NOT NULL,
    is_beef BOOLEAN NOT NULL DEFAULT FALSE,
    is_sexed BOOLEAN NOT NULL DEFAULT FALSE,
    inseminator_name TEXT,
    embryo_ecm_bv NUMERIC(8,2),
    inbreeding_pct NUMERIC(6,3),
    criteria_passed BOOLEAN NOT NULL DEFAULT TRUE,
    criteria_note TEXT,
    notes TEXT,
    created_by TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_insem_exec_cow
    ON insem_executions (farm_id, cow_number, work_date DESC);

CREATE TABLE IF NOT EXISTS noa_insem_outbox (
    outbox_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    farm_id VARCHAR(20) NOT NULL DEFAULT '0320013',
    exec_id UUID REFERENCES insem_executions(exec_id) ON DELETE CASCADE,
    cow_number VARCHAR(32) NOT NULL,
    work_date DATE NOT NULL,
    company VARCHAR(24),
    bull_id VARCHAR(32) NOT NULL,
    bull_name TEXT,
    inseminator_name TEXT,
    status VARCHAR(20) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'needs_review', 'sent', 'verified', 'failed', 'skipped')),
    error_message TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS worker_app_profiles (
    profile_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    farm_id VARCHAR(20) NOT NULL DEFAULT '0320013',
    worker_name TEXT NOT NULL,
    role_type VARCHAR(32) NOT NULL DEFAULT 'inseminator',
    company VARCHAR(24),
    code_hint VARCHAR(16),
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (farm_id, worker_name, role_type)
);

-- =========================================================================
-- 14. BakAI-II Hoof Care & Lameness Tracking (טילוף ומעקב)
-- =========================================================================

CREATE TABLE IF NOT EXISTS trim_rules (
    farm_id VARCHAR(20) PRIMARY KEY DEFAULT '0320013',
    recent_trim_days INTEGER NOT NULL DEFAULT 10,
    urgent_score NUMERIC(6,2) NOT NULL DEFAULT 70,
    urgent_rise NUMERIC(6,2) NOT NULL DEFAULT 25,
    rise_days INTEGER NOT NULL DEFAULT 4,
    medium_min_score NUMERIC(6,2) NOT NULL DEFAULT 60,
    medium_min_rise NUMERIC(6,2) NOT NULL DEFAULT 5,
    queue_min INTEGER NOT NULL DEFAULT 10,
    urgent_top_severe INTEGER NOT NULL DEFAULT 10,
    urgent_top_trend INTEGER NOT NULL DEFAULT 5,
    trend_min_rise NUMERIC(6,2) NOT NULL DEFAULT 10,
    updated_by TEXT,
    updated_note TEXT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS trim_tasks (
    task_id TEXT PRIMARY KEY DEFAULT gen_random_uuid()::text,
    farm_id VARCHAR(20) NOT NULL DEFAULT '0320013',
    cow_number VARCHAR(32) NOT NULL,
    group_name TEXT,
    source VARCHAR(40) NOT NULL DEFAULT 'דרישה ידנית',
    request_reason TEXT,
    urgency VARCHAR(24) NOT NULL DEFAULT 'רגיל',
    mobility_score NUMERIC(6,2),
    request_date DATE,
    status VARCHAR(24) NOT NULL DEFAULT 'ממתין',
    needs_followup BOOLEAN NOT NULL DEFAULT FALSE,
    antibiotic_recommended BOOLEAN NOT NULL DEFAULT FALSE,
    followup_due_date DATE,
    trim_date DATE,
    notes TEXT,
    mobility_days TEXT,
    mobility_trend TEXT,
    noa_outbox_sent BOOLEAN NOT NULL DEFAULT FALSE,
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_trim_tasks_queue
    ON trim_tasks (farm_id, status, urgency, mobility_score DESC) WHERE is_deleted = FALSE;
CREATE INDEX IF NOT EXISTS idx_trim_tasks_cow
    ON trim_tasks (farm_id, cow_number, trim_date DESC) WHERE is_deleted = FALSE;

CREATE TABLE IF NOT EXISTS trim_results (
    result_id TEXT PRIMARY KEY DEFAULT gen_random_uuid()::text,
    farm_id VARCHAR(20) NOT NULL DEFAULT '0320013',
    task_id TEXT,
    cow_number VARCHAR(32) NOT NULL,
    trim_date DATE,
    leg VARCHAR(32) NOT NULL,
    leg_status VARCHAR(24) NOT NULL DEFAULT 'תקין',
    findings JSONB NOT NULL DEFAULT '[]'::jsonb,
    diagnoses JSONB NOT NULL DEFAULT '[]'::jsonb,
    finding_other TEXT,
    treatment TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_trim_results_task
    ON trim_results (farm_id, task_id, leg);
CREATE INDEX IF NOT EXISTS idx_trim_results_cow
    ON trim_results (farm_id, cow_number, trim_date DESC);

CREATE TABLE IF NOT EXISTS trim_rounds (
    id TEXT PRIMARY KEY DEFAULT gen_random_uuid()::text,
    farm_id VARCHAR(20) NOT NULL DEFAULT '0320013',
    round_id VARCHAR(64) NOT NULL,
    label TEXT,
    status VARCHAR(24) NOT NULL DEFAULT 'בביצוע',
    planned_cows INTEGER,
    trimmed_count INTEGER NOT NULL DEFAULT 0,
    started_at TIMESTAMPTZ,
    closed_at TIMESTAMPTZ,
    closed_by TEXT,
    note TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (farm_id, round_id)
);

CREATE TABLE IF NOT EXISTS trim_round_cows (
    id TEXT PRIMARY KEY DEFAULT gen_random_uuid()::text,
    farm_id VARCHAR(20) NOT NULL DEFAULT '0320013',
    round_id VARCHAR(64) NOT NULL,
    cow_number VARCHAR(32) NOT NULL,
    group_name TEXT,
    sort_order INTEGER,
    status VARCHAR(24) NOT NULL DEFAULT 'ממתין',
    trim_date DATE,
    last_trim_date DATE,
    days_since_last_trim INTEGER,
    mobility_score NUMERIC(6,2),
    dim INTEGER,
    lactation INTEGER,
    age_months NUMERIC(6,2),
    pregnancy_days INTEGER,
    notes TEXT,
    marked_at TIMESTAMPTZ,
    marked_by TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (farm_id, round_id, cow_number)
);

CREATE TABLE IF NOT EXISTS afimilk_heat_graph_hourly (
    hourly_id BIGSERIAL PRIMARY KEY,
    farm_id VARCHAR(20) NOT NULL DEFAULT '0320013',
    farm_tag VARCHAR(20) NOT NULL,
    animal_uuid UUID REFERENCES animals(animal_uuid),
    hour_ts TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    hour_index INT NOT NULL,
    heat_index INT,
    rumination_dev NUMERIC(7,2),
    eating_dev NUMERIC(7,2),
    source_file TEXT,
    ingestion_id UUID REFERENCES ingestions_log(ingestion_id),
    ingested_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (farm_tag, hour_ts)
);

CREATE INDEX IF NOT EXISTS idx_afi_heat_graph_tag_ts
    ON afimilk_heat_graph_hourly (farm_tag, hour_ts DESC);
CREATE INDEX IF NOT EXISTS idx_afi_heat_graph_uuid_ts
    ON afimilk_heat_graph_hourly (animal_uuid, hour_ts DESC);
CREATE INDEX IF NOT EXISTS idx_afi_heat_graph_ts
    ON afimilk_heat_graph_hourly (hour_ts DESC);

CREATE TABLE IF NOT EXISTS afimilk_rumination_runs (
    run_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    farm_id VARCHAR(20) NOT NULL,
    mode VARCHAR(30) NOT NULL DEFAULT 'queue',
    source_mode VARCHAR(30) NOT NULL DEFAULT 'manual',
    requested_cows JSONB NOT NULL DEFAULT '[]'::jsonb,
    skip_existing BOOLEAN NOT NULL DEFAULT FALSE,
    status VARCHAR(30) NOT NULL DEFAULT 'pending',
    exit_code INT,
    cow_list_file TEXT,
    output_dir TEXT,
    manifest_path TEXT,
    log_path TEXT,
    saved_count INT NOT NULL DEFAULT 0,
    skipped_count INT NOT NULL DEFAULT 0,
    no_graph_count INT NOT NULL DEFAULT 0,
    failed_cows JSONB NOT NULL DEFAULT '[]'::jsonb,
    uploaded_count INT NOT NULL DEFAULT 0,
    upload_errors JSONB NOT NULL DEFAULT '[]'::jsonb,
    manifest_rows JSONB NOT NULL DEFAULT '[]'::jsonb,
    log_tail TEXT,
    job_id INT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    completed_at TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_afi_rum_runs_farm
    ON afimilk_rumination_runs (farm_id, created_at DESC);



