-- alembic head: 0011
-- 이 파일은 tests/parity/memory_schema.py 가 레포의 마이그레이션으로 지은 SQLite 꼴이다. 손으로 고치지 않는다.

-- table alembic_version
CREATE TABLE alembic_version (
	version_num VARCHAR(32) NOT NULL,
	CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num)
);

-- table runs
CREATE TABLE runs (
	run_id VARCHAR(64) NOT NULL,
	ts VARCHAR(40) NOT NULL,
	date VARCHAR(10) NOT NULL,
	structure_id VARCHAR(120),
	structure_name TEXT,
	mode VARCHAR(32),
	status VARCHAR(32),
	"query" TEXT,
	calls INTEGER,
	seconds FLOAT,
	tokens_total BIGINT,
	cost_usd FLOAT,
	rating INTEGER,
	rating_comment TEXT,
	workspace TEXT,
	mock_run BOOLEAN,
	source VARCHAR(32),
	platform_agent VARCHAR(32),
	schema INTEGER,
	run_dir TEXT NOT NULL,
	file_mtime_ns BIGINT NOT NULL,
	file_size BIGINT NOT NULL,
	indexed_at VARCHAR(40) NOT NULL,
	doc JSON NOT NULL, org_id VARCHAR(64), workspace_id VARCHAR(64),
	PRIMARY KEY (run_id)
);

-- index ix_runs_ts
CREATE INDEX ix_runs_ts ON runs (ts);

-- index ix_runs_date
CREATE INDEX ix_runs_date ON runs (date);

-- index ix_runs_structure_id
CREATE INDEX ix_runs_structure_id ON runs (structure_id);

-- index ix_runs_status
CREATE INDEX ix_runs_status ON runs (status);

-- table run_calls
CREATE TABLE run_calls (
	id INTEGER NOT NULL,
	run_id VARCHAR(64) NOT NULL,
	seq INTEGER NOT NULL,
	ts VARCHAR(40) NOT NULL,
	date VARCHAR(10) NOT NULL,
	mock_run BOOLEAN,
	platform_agent VARCHAR(32),
	node VARCHAR(160),
	iteration INTEGER,
	agent_id VARCHAR(120),
	model VARCHAR(120),
	submodel VARCHAR(160),
	status VARCHAR(32),
	tokens_in BIGINT NOT NULL,
	tokens_out BIGINT NOT NULL,
	tokens_total BIGINT NOT NULL,
	tokens_cached BIGINT NOT NULL,
	requests BIGINT NOT NULL,
	tokens_estimated BOOLEAN NOT NULL,
	cost_usd FLOAT,
	seconds FLOAT NOT NULL,
	ledger_in BIGINT,
	ledger_out BIGINT,
	ledger_total BIGINT,
	ledger_estimated BOOLEAN NOT NULL,
	ledger_source VARCHAR(40),
	ledger_requests BIGINT NOT NULL,
	ledger_cached BIGINT NOT NULL,
	ledger_cost_usd FLOAT,
	ledger_seconds FLOAT NOT NULL,
	error TEXT, org_id VARCHAR(64), workspace_id VARCHAR(64), effort VARCHAR(32), task_kind VARCHAR(32),
	PRIMARY KEY (id),
	FOREIGN KEY(run_id) REFERENCES runs (run_id) ON DELETE CASCADE
);

-- index ix_run_calls_run_id
CREATE INDEX ix_run_calls_run_id ON run_calls (run_id);

-- index ix_run_calls_model_date
CREATE INDEX ix_run_calls_model_date ON run_calls (model, date);

-- index ix_run_calls_agent_date
CREATE INDEX ix_run_calls_agent_date ON run_calls (agent_id, date);

-- table chat_sessions
CREATE TABLE chat_sessions (
	id VARCHAR(64) NOT NULL,
	updated_at VARCHAR(40) NOT NULL,
	title TEXT,
	turns INTEGER,
	file_mtime_ns BIGINT,
	doc JSON NOT NULL, org_id VARCHAR(64), workspace_id VARCHAR(64),
	PRIMARY KEY (id)
);

-- index ix_chat_sessions_updated_at
CREATE INDEX ix_chat_sessions_updated_at ON chat_sessions (updated_at);

-- table app_state
CREATE TABLE app_state (
	"key" VARCHAR(64) NOT NULL,
	updated_at VARCHAR(40) NOT NULL,
	value JSON NOT NULL,
	PRIMARY KEY ("key")
);

-- table memory_sources
CREATE TABLE memory_sources (
	id INTEGER NOT NULL,
	memory_id VARCHAR(40) NOT NULL,
	origin VARCHAR(16) NOT NULL,
	by_agent VARCHAR(160),
	by_user VARCHAR(64),
	connection VARCHAR(64),
	task_id VARCHAR(160),
	session_id VARCHAR(160),
	run_id VARCHAR(64),
	created_at DATETIME NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(memory_id) REFERENCES memory_entries (id) ON DELETE CASCADE
);

-- index ix_memory_sources_memory_id
CREATE INDEX ix_memory_sources_memory_id ON memory_sources (memory_id);

-- table memory_revisions
CREATE TABLE memory_revisions (
	revision_id VARCHAR(40) NOT NULL,
	memory_id VARCHAR(40) NOT NULL,
	version INTEGER NOT NULL,
	body TEXT,
	body_hash VARCHAR(64),
	status VARCHAR(16) NOT NULL,
	tags JSON NOT NULL,
	importance FLOAT NOT NULL,
	valid_from DATETIME,
	valid_to DATETIME,
	recorded_at DATETIME NOT NULL,
	invalidated_at DATETIME,
	temporal_origin VARCHAR(16) NOT NULL,
	operation VARCHAR(16) NOT NULL,
	supersedes_revision_id VARCHAR(40),
	by_agent VARCHAR(160),
	by_user VARCHAR(64),
	connection VARCHAR(64),
	session_id VARCHAR(160),
	run_id VARCHAR(64),
	search_tsv TEXT,
	PRIMARY KEY (revision_id),
	CONSTRAINT ck_memory_revisions_status CHECK (status IN ('inferred', 'confirmed', 'retired')),
	CONSTRAINT ck_memory_revisions_origin CHECK (temporal_origin IN ('explicit', 'write_time', 'legacy_unknown')),
	CONSTRAINT ck_memory_revisions_valid CHECK (valid_from IS NULL OR valid_to IS NULL OR valid_from < valid_to),
	CONSTRAINT ck_memory_revisions_recorded CHECK (invalidated_at IS NULL OR recorded_at < invalidated_at),
	CONSTRAINT ck_memory_revisions_body CHECK (body IS NULL OR length(body) <= 4000),
	FOREIGN KEY(memory_id) REFERENCES memory_entries (id) ON DELETE CASCADE
);

-- index ix_memory_revisions_memory
CREATE INDEX ix_memory_revisions_memory ON memory_revisions (memory_id, invalidated_at);

-- index ix_memory_revisions_recorded
CREATE INDEX ix_memory_revisions_recorded ON memory_revisions (memory_id, recorded_at);

-- index ix_memory_revisions_hash
CREATE INDEX ix_memory_revisions_hash ON memory_revisions (body_hash);

-- table memory_revision_fts
CREATE VIRTUAL TABLE memory_revision_fts USING fts5(revision_id UNINDEXED, body, tokenize = 'porter unicode61');

-- trigger tg_memory_revision_fts_ai
CREATE TRIGGER tg_memory_revision_fts_ai AFTER INSERT ON memory_revisions WHEN new.body IS NOT NULL BEGIN INSERT INTO memory_revision_fts (revision_id, body) VALUES (new.revision_id, new.body); END;

-- trigger tg_memory_revision_fts_ad
CREATE TRIGGER tg_memory_revision_fts_ad AFTER DELETE ON memory_revisions BEGIN DELETE FROM memory_revision_fts WHERE revision_id = old.revision_id; END;

-- trigger tg_memory_revision_fts_au
CREATE TRIGGER tg_memory_revision_fts_au AFTER UPDATE OF body ON memory_revisions BEGIN DELETE FROM memory_revision_fts WHERE revision_id = old.revision_id; INSERT INTO memory_revision_fts (revision_id, body) SELECT new.revision_id, new.body WHERE new.body IS NOT NULL; END;

-- table memory_jobs
CREATE TABLE memory_jobs (
	job_id VARCHAR(40) NOT NULL,
	kind VARCHAR(16) NOT NULL,
	dedupe_key VARCHAR(200) NOT NULL,
	memory_id VARCHAR(40),
	revision_id VARCHAR(40),
	fingerprint VARCHAR(64),
	generation INTEGER NOT NULL,
	state VARCHAR(16) NOT NULL,
	attempts INTEGER NOT NULL,
	next_attempt_at DATETIME,
	lease_owner VARCHAR(64),
	lease_until DATETIME,
	error_code VARCHAR(40),
	created_at DATETIME NOT NULL,
	updated_at DATETIME NOT NULL,
	finished_at DATETIME,
	PRIMARY KEY (job_id),
	CONSTRAINT uq_memory_jobs_dedupe UNIQUE (dedupe_key),
	CONSTRAINT ck_memory_jobs_state CHECK (state IN ('queued', 'leased', 'done', 'failed', 'paused', 'cancelled'))
);

-- index ix_memory_jobs_state
CREATE INDEX ix_memory_jobs_state ON memory_jobs (state, next_attempt_at);

-- index ix_memory_jobs_memory
CREATE INDEX ix_memory_jobs_memory ON memory_jobs (memory_id);

-- table memory_job_attempts
CREATE TABLE memory_job_attempts (
	job_id VARCHAR(40) NOT NULL,
	attempt_no INTEGER NOT NULL,
	provider VARCHAR(32),
	model VARCHAR(200),
	endpoint_host VARCHAR(255),
	generation INTEGER NOT NULL,
	status VARCHAR(16) NOT NULL,
	error_code VARCHAR(40),
	started_at DATETIME NOT NULL,
	ended_at DATETIME,
	reservation_id VARCHAR(40),
	reserved_micros BIGINT NOT NULL,
	cost_micros BIGINT,
	usage_kind VARCHAR(16),
	PRIMARY KEY (job_id, attempt_no),
	CONSTRAINT ck_memory_job_attempts_status CHECK (status IN ('intent', 'ok', 'error', 'unknown')),
	FOREIGN KEY(job_id) REFERENCES memory_jobs (job_id) ON DELETE CASCADE
);

-- table memory_job_inputs
CREATE TABLE memory_job_inputs (
	job_id VARCHAR(40) NOT NULL,
	attempt_no INTEGER NOT NULL,
	ordinal INTEGER NOT NULL,
	memory_id VARCHAR(40) NOT NULL,
	revision_id VARCHAR(40),
	version INTEGER,
	role VARCHAR(16) NOT NULL,
	PRIMARY KEY (job_id, attempt_no, ordinal),
	CONSTRAINT fk_memory_job_inputs_attempt FOREIGN KEY(job_id, attempt_no) REFERENCES memory_job_attempts (job_id, attempt_no) ON DELETE CASCADE
);

-- index ix_memory_job_inputs_memory
CREATE INDEX ix_memory_job_inputs_memory ON memory_job_inputs (memory_id);

-- table memory_budget_days
CREATE TABLE memory_budget_days (
	payer VARCHAR(64) NOT NULL,
	day VARCHAR(10) NOT NULL,
	reserved_micros BIGINT NOT NULL,
	spent_micros BIGINT NOT NULL,
	updated_at DATETIME NOT NULL,
	PRIMARY KEY (payer, day)
);

-- table memory_budget_reservations
CREATE TABLE memory_budget_reservations (
	reservation_id VARCHAR(40) NOT NULL,
	payer VARCHAR(64) NOT NULL,
	day VARCHAR(10) NOT NULL,
	job_id VARCHAR(40),
	amount_micros BIGINT NOT NULL,
	state VARCHAR(16) NOT NULL,
	created_at DATETIME NOT NULL,
	settled_at DATETIME,
	PRIMARY KEY (reservation_id),
	CONSTRAINT ck_memory_budget_reservations_state CHECK (state IN ('held', 'settled', 'released', 'unknown'))
);

-- index ix_memory_budget_reservations_day
CREATE INDEX ix_memory_budget_reservations_day ON memory_budget_reservations (payer, day, state);

-- table memory_requests
CREATE TABLE memory_requests (
	writer_key VARCHAR(255) NOT NULL,
	request_id VARCHAR(128) NOT NULL,
	operation VARCHAR(32) NOT NULL,
	payload_hash VARCHAR(64) NOT NULL,
	response JSON NOT NULL,
	created_at DATETIME NOT NULL,
	PRIMARY KEY (writer_key, request_id)
);

-- index ix_memory_requests_created_at
CREATE INDEX ix_memory_requests_created_at ON memory_requests (created_at);

-- table memory_core_blocks
CREATE TABLE memory_core_blocks (
	block_id VARCHAR(40) NOT NULL,
	partition_key VARCHAR(512) NOT NULL,
	label VARCHAR(32) NOT NULL,
	scope VARCHAR(16) NOT NULL,
	owner_id VARCHAR(64),
	agent_id VARCHAR(160) NOT NULL,
	task_id VARCHAR(160),
	mutability VARCHAR(16) NOT NULL,
	char_limit INTEGER NOT NULL,
	position INTEGER NOT NULL,
	body TEXT NOT NULL,
	version INTEGER NOT NULL,
	written_by_person BOOLEAN NOT NULL,
	created_at DATETIME NOT NULL,
	updated_at DATETIME NOT NULL,
	PRIMARY KEY (block_id),
	CONSTRAINT uq_memory_core_blocks_label UNIQUE (partition_key, label),
	CONSTRAINT ck_memory_core_blocks_mutability CHECK (mutability IN ('human_locked', 'agent_owned')),
	CONSTRAINT ck_memory_core_blocks_scope CHECK (scope IN ('personal', 'task')),
	CONSTRAINT ck_memory_core_blocks_size CHECK (length(body) <= char_limit)
);

-- index ix_memory_core_blocks_agent
CREATE INDEX ix_memory_core_blocks_agent ON memory_core_blocks (agent_id, owner_id);

-- table memory_core_revisions
CREATE TABLE memory_core_revisions (
	block_id VARCHAR(40) NOT NULL,
	version INTEGER NOT NULL,
	body TEXT NOT NULL,
	operation VARCHAR(16) NOT NULL,
	by_agent VARCHAR(160),
	by_user VARCHAR(64),
	connection VARCHAR(64),
	session_id VARCHAR(160),
	run_id VARCHAR(64),
	recorded_at DATETIME NOT NULL,
	PRIMARY KEY (block_id, version),
	FOREIGN KEY(block_id) REFERENCES memory_core_blocks (block_id) ON DELETE CASCADE
);

-- table memory_links
CREATE TABLE memory_links (
	link_id VARCHAR(40) NOT NULL,
	source_id VARCHAR(40) NOT NULL,
	target_id VARCHAR(40) NOT NULL,
	relation VARCHAR(16) NOT NULL,
	origin VARCHAR(16) NOT NULL,
	by_agent VARCHAR(160),
	by_user VARCHAR(64),
	connection VARCHAR(64),
	session_id VARCHAR(160),
	run_id VARCHAR(64),
	created_at DATETIME NOT NULL,
	PRIMARY KEY (link_id),
	CONSTRAINT uq_memory_links_edge UNIQUE (source_id, target_id, relation),
	CONSTRAINT ck_memory_links_self CHECK (source_id <> target_id),
	CONSTRAINT ck_memory_links_relation CHECK (relation IN ('related', 'supports', 'contradicts', 'supersedes', 'derived_from', 'part_of')),
	CONSTRAINT ck_memory_links_origin CHECK (origin IN ('human', 'agent', 'auto')),
	FOREIGN KEY(source_id) REFERENCES memory_entries (id) ON DELETE CASCADE,
	FOREIGN KEY(target_id) REFERENCES memory_entries (id) ON DELETE CASCADE
);

-- index ix_memory_links_target
CREATE INDEX ix_memory_links_target ON memory_links (target_id);

-- table memory_captures
CREATE TABLE memory_captures (
	capture_id VARCHAR(40) NOT NULL,
	run_id VARCHAR(64) NOT NULL,
	memory_id VARCHAR(40) NOT NULL,
	task_id VARCHAR(160) NOT NULL,
	project_key TEXT,
	state VARCHAR(16) NOT NULL,
	reason VARCHAR(64),
	attempts INTEGER NOT NULL,
	curator VARCHAR(160),
	curator_run_id VARCHAR(64),
	written INTEGER NOT NULL,
	linked INTEGER NOT NULL,
	lease_until DATETIME,
	created_at DATETIME NOT NULL,
	updated_at DATETIME NOT NULL,
	PRIMARY KEY (capture_id),
	CONSTRAINT uq_memory_captures_run UNIQUE (run_id),
	CONSTRAINT uq_memory_captures_memory UNIQUE (memory_id),
	CONSTRAINT ck_memory_captures_state CHECK (state IN ('queued', 'running', 'done', 'failed', 'skipped', 'refused')),
	CONSTRAINT ck_memory_captures_counts CHECK (attempts >= 0 AND written >= 0 AND linked >= 0),
	FOREIGN KEY(memory_id) REFERENCES memory_entries (id) ON DELETE CASCADE
);

-- index ix_memory_captures_state
CREATE INDEX ix_memory_captures_state ON memory_captures (state, updated_at);

-- table memory_entries
CREATE TABLE "memory_entries" (
	id VARCHAR(40) NOT NULL,
	scope VARCHAR(16) NOT NULL,
	owner_id VARCHAR(64),
	task_id VARCHAR(160),
	owner_agent_id VARCHAR(160),
	workspace_id VARCHAR(64),
	org_id VARCHAR(64),
	kind VARCHAR(16) NOT NULL,
	status VARCHAR(16) NOT NULL,
	body TEXT NOT NULL,
	body_hash VARCHAR(64) NOT NULL,
	tags JSON NOT NULL,
	importance FLOAT NOT NULL,
	support INTEGER NOT NULL,
	origin VARCHAR(16) NOT NULL,
	by_agent VARCHAR(160),
	by_user VARCHAR(64),
	connection VARCHAR(64),
	session_id VARCHAR(160),
	run_id VARCHAR(64),
	version INTEGER NOT NULL,
	created_at DATETIME NOT NULL,
	updated_at DATETIME NOT NULL,
	last_used_at DATETIME,
	retired_at DATETIME,
	retired_reason VARCHAR(32),
	purged_at DATETIME,
	latest_revision_id VARCHAR(40),
	locked_at DATETIME, locked_by VARCHAR(64), locked_name VARCHAR(120),
	PRIMARY KEY (id),
	CONSTRAINT ck_memory_entries_scope CHECK (scope IN ('personal', 'task', 'agent', 'workspace', 'org')),
	CONSTRAINT ck_memory_entries_agent_owner CHECK ((scope <> 'agent' AND owner_agent_id IS NULL) OR (scope = 'agent' AND owner_agent_id IS NOT NULL)),
	CONSTRAINT ck_memory_entries_kind CHECK (kind IN ('semantic', 'episodic')),
	CONSTRAINT ck_memory_entries_status CHECK (status IN ('inferred', 'confirmed', 'retired')),
	CONSTRAINT ck_memory_entries_origin CHECK (origin IN ('human', 'agent_api', 'run_promotion', 'import')),
	CONSTRAINT ck_memory_entries_importance CHECK (importance >= 0 AND importance <= 1),
	CONSTRAINT ck_memory_entries_support CHECK (support >= 1),
	CONSTRAINT ck_memory_entries_body CHECK (length(body) <= 4000)
);

-- index ix_memory_entries_scope_owner
CREATE INDEX ix_memory_entries_scope_owner ON memory_entries (scope, owner_id);

-- index ix_memory_entries_scope_task
CREATE INDEX ix_memory_entries_scope_task ON memory_entries (scope, task_id);

-- index ix_memory_entries_scope_agent
CREATE INDEX ix_memory_entries_scope_agent ON memory_entries (scope, owner_agent_id);

-- index ix_memory_entries_body_hash
CREATE INDEX ix_memory_entries_body_hash ON memory_entries (scope, body_hash);

-- index ix_memory_entries_by_agent
CREATE INDEX ix_memory_entries_by_agent ON memory_entries (by_agent);

-- index ix_memory_entries_created_at
CREATE INDEX ix_memory_entries_created_at ON memory_entries (created_at);

-- index ix_memory_entries_status
CREATE INDEX ix_memory_entries_status ON memory_entries (status);

-- table memory_sealed
CREATE TABLE memory_sealed (
	memory_id VARCHAR(40) NOT NULL,
	token VARCHAR(64) NOT NULL,
	body TEXT NOT NULL,
	PRIMARY KEY (memory_id, token),
	FOREIGN KEY(memory_id) REFERENCES memory_entries (id) ON DELETE CASCADE
);

-- table memory_access
CREATE TABLE memory_access (
	access_id VARCHAR(40) NOT NULL,
	memory_id VARCHAR(40) NOT NULL,
	session_key VARCHAR(160) NOT NULL,
	agent_id VARCHAR(160) NOT NULL,
	owner_id VARCHAR(64),
	run_id VARCHAR(64),
	reason TEXT NOT NULL,
	state VARCHAR(16) NOT NULL,
	asked_at DATETIME NOT NULL,
	decided_at DATETIME,
	decided_by VARCHAR(64),
	expires_at DATETIME,
	used_at DATETIME,
	PRIMARY KEY (access_id),
	CONSTRAINT uq_memory_access_asker UNIQUE (memory_id, session_key, agent_id),
	CONSTRAINT ck_memory_access_state CHECK (state IN ('waiting', 'allowed', 'refused', 'ended')),
	FOREIGN KEY(memory_id) REFERENCES memory_entries (id) ON DELETE CASCADE
);

-- index ix_memory_access_state
CREATE INDEX ix_memory_access_state ON memory_access (state, asked_at);

-- table memory_vectors
CREATE TABLE memory_vectors (
	memory_id VARCHAR(40) NOT NULL,
	model VARCHAR(200) NOT NULL,
	dim INTEGER NOT NULL,
	embedding vector NOT NULL,
	created_at DATETIME NOT NULL,
	body_hash VARCHAR(64),
	fingerprint VARCHAR(64),
	PRIMARY KEY (memory_id, model),
	FOREIGN KEY(memory_id) REFERENCES memory_entries (id) ON DELETE CASCADE
);
