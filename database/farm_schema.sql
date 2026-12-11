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
