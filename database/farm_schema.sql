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
