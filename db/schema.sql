-- 阶段一基线。MySQL 条件注释指定自增与字符集，SQLite 使用 INTEGER PRIMARY KEY 自动编号。
CREATE TABLE IF NOT EXISTS schema_migration (
	version VARCHAR(64) NOT NULL,
	applied_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
	checksum VARCHAR(64) NOT NULL,
	PRIMARY KEY (version)
) /*!80000 ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 */;

CREATE TABLE IF NOT EXISTS audit_log (
	id INTEGER NOT NULL /*!80000 AUTO_INCREMENT */,
	biz_type VARCHAR(32) NOT NULL,
	biz_id INTEGER NOT NULL,
	action VARCHAR(32) NOT NULL,
	before_json JSON,
	after_json JSON,
	trace_id VARCHAR(64) NOT NULL,
	created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
	PRIMARY KEY (id)
) /*!80000 ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 */;

CREATE TABLE IF NOT EXISTS idempotency_record (
	id INTEGER NOT NULL /*!80000 AUTO_INCREMENT */,
	scope VARCHAR(128) NOT NULL,
	request_id VARCHAR(36) NOT NULL,
	request_hash VARCHAR(64) NOT NULL,
	status VARCHAR(16) NOT NULL,
	stage VARCHAR(16),
	response_status INTEGER,
	response_body_json JSON,
	lease_expires_at DATETIME,
	updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
	created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
	PRIMARY KEY (id),
	UNIQUE (scope, request_id)
) /*!80000 ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 */;

CREATE TABLE IF NOT EXISTS meeting (
	id INTEGER NOT NULL /*!80000 AUTO_INCREMENT */,
	title VARCHAR(255) NOT NULL CHECK (length(trim(title)) > 0),
	meeting_date DATE NOT NULL,
	meeting_hour VARCHAR(5) NOT NULL CHECK (meeting_hour IN (
		'00:00','01:00','02:00','03:00','04:00','05:00','06:00','07:00',
		'08:00','09:00','10:00','11:00','12:00','13:00','14:00','15:00',
		'16:00','17:00','18:00','19:00','20:00','21:00','22:00','23:00')),
	participants JSON NOT NULL DEFAULT ('[]'),
	allocation_revision INTEGER NOT NULL DEFAULT '0',
	model_name VARCHAR(128),
	deleted BOOL NOT NULL DEFAULT '0',
	updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
	created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
	PRIMARY KEY (id)
) /*!80000 ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 */;

CREATE TABLE IF NOT EXISTS meeting_document (
	id INTEGER NOT NULL /*!80000 AUTO_INCREMENT */,
	meeting_id INTEGER NOT NULL,
	version INTEGER NOT NULL,
	active_meeting_id INTEGER,
	raw_text MEDIUMTEXT NOT NULL,
	normalized_text MEDIUMTEXT NOT NULL,
	content_hash VARCHAR(64) NOT NULL,
	char_count INTEGER NOT NULL,
	estimated_tokens INTEGER NOT NULL,
	created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
	PRIMARY KEY (id),
	UNIQUE (meeting_id, version),
	FOREIGN KEY(meeting_id) REFERENCES meeting (id) ON DELETE RESTRICT,
	UNIQUE (active_meeting_id),
	FOREIGN KEY(active_meeting_id) REFERENCES meeting (id) ON DELETE RESTRICT
) /*!80000 ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 */;

CREATE TABLE IF NOT EXISTS meeting_segment (
	id INTEGER NOT NULL /*!80000 AUTO_INCREMENT */,
	document_id INTEGER NOT NULL,
	segment_index INTEGER NOT NULL,
	speaker VARCHAR(128),
	text MEDIUMTEXT NOT NULL,
	char_start INTEGER NOT NULL,
	char_end INTEGER NOT NULL,
	uncertain BOOL NOT NULL DEFAULT '0',
	PRIMARY KEY (id),
	UNIQUE (document_id, segment_index),
	FOREIGN KEY(document_id) REFERENCES meeting_document (id) ON DELETE CASCADE
) /*!80000 ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 */;

CREATE TABLE IF NOT EXISTS minutes (
	id INTEGER NOT NULL /*!80000 AUTO_INCREMENT */,
	meeting_id INTEGER NOT NULL,
	document_id INTEGER,
	status VARCHAR(16) NOT NULL,
	needs_regenerate BOOL NOT NULL DEFAULT '0',
	summary_needs_regenerate BOOL NOT NULL DEFAULT '0',
	generation_attempt_id VARCHAR(36),
	target_document_id INTEGER,
	source_content_hash VARCHAR(64),
	base_revision_no INTEGER,
	lease_expires_at DATETIME,
	last_generation_error TEXT,
	summary MEDIUMTEXT NOT NULL,
	summary_source_refs JSON NOT NULL,
	revision_no INTEGER NOT NULL DEFAULT '0',
	model_name VARCHAR(128),
	prompt_version VARCHAR(32),
	updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
	created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
	PRIMARY KEY (id),
	UNIQUE (meeting_id),
	FOREIGN KEY(meeting_id) REFERENCES meeting (id) ON DELETE RESTRICT,
	FOREIGN KEY(document_id) REFERENCES meeting_document (id) ON DELETE RESTRICT,
	FOREIGN KEY(target_document_id) REFERENCES meeting_document (id) ON DELETE RESTRICT
) /*!80000 ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 */;

CREATE TABLE IF NOT EXISTS llm_call_log (
	id INTEGER NOT NULL /*!80000 AUTO_INCREMENT */,
	trace_id VARCHAR(64) NOT NULL,
	attempt_no INTEGER NOT NULL,
	biz_type VARCHAR(32) NOT NULL,
	minutes_id INTEGER,
	biz_id INTEGER NOT NULL,
	provider VARCHAR(64) NOT NULL,
	model_name VARCHAR(128) NOT NULL,
	prompt_version VARCHAR(32) NOT NULL,
	ttft_ms INTEGER,
	latency_ms INTEGER NOT NULL,
	finish_reason VARCHAR(64),
	prompt_tokens INTEGER,
	completion_tokens INTEGER,
	cached_tokens INTEGER,
	retried BOOL NOT NULL,
	status VARCHAR(16) NOT NULL,
	error_category VARCHAR(32),
	error_message TEXT,
	response_excerpt TEXT,
	created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
	PRIMARY KEY (id),
	FOREIGN KEY(minutes_id) REFERENCES minutes (id) ON DELETE RESTRICT
) /*!80000 ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 */;

CREATE TABLE IF NOT EXISTS minutes_item (
	id INTEGER NOT NULL /*!80000 AUTO_INCREMENT */,
	minutes_id INTEGER NOT NULL,
	item_type VARCHAR(16) NOT NULL,
	ordinal INTEGER NOT NULL,
	content MEDIUMTEXT NOT NULL,
	owner VARCHAR(255),
	owner_status VARCHAR(16) NOT NULL,
	due_date DATE,
	due_date_raw TEXT,
	due_date_status VARCHAR(16) NOT NULL,
	due_time_display VARCHAR(128),
	confidence INTEGER NOT NULL DEFAULT 100 CHECK (confidence BETWEEN 0 AND 100),
	confirmation_source VARCHAR(24) NOT NULL DEFAULT 'ai_confirmed'
		CHECK (confirmation_source IN ('ai_confirmed','manual_confirmed','unconfirmed')),
	status VARCHAR(32) NOT NULL,
	source_refs JSON NOT NULL,
	evidence_status VARCHAR(16) NOT NULL,
	review_hint TEXT,
	is_manually_edited BOOL NOT NULL DEFAULT '0',
	deleted_at DATETIME,
	updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
	created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
	PRIMARY KEY (id),
	FOREIGN KEY(minutes_id) REFERENCES minutes (id) ON DELETE RESTRICT
) /*!80000 ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 */;
