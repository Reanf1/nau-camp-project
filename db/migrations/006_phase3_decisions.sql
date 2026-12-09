-- 决策材料采用不可变版本，历史答案保留当时的材料清单与判断。
CREATE TABLE IF NOT EXISTS decision_topic (
    id INTEGER NOT NULL /*!80000 AUTO_INCREMENT */ PRIMARY KEY,
    title VARCHAR(255) NOT NULL, description TEXT NOT NULL,
    material_set_revision INTEGER NOT NULL DEFAULT 0, deleted BOOL NOT NULL DEFAULT 0,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP /*!80000 (6) */,
    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP /*!80000 (6) */
) /*!80000 ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 */;
CREATE TABLE IF NOT EXISTS topic_material (
    id INTEGER NOT NULL /*!80000 AUTO_INCREMENT */ PRIMARY KEY,
    topic_id INTEGER NOT NULL, kind VARCHAR(24) NOT NULL,
    source_minutes_id INTEGER, current_version INTEGER NOT NULL, archived_at DATETIME(6),
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP /*!80000 (6) */,
    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP /*!80000 (6) */,
    CHECK (kind IN ('minutes_snapshot','requirement','schedule','document','other')),
    FOREIGN KEY(topic_id) REFERENCES decision_topic(id),
    FOREIGN KEY(source_minutes_id) REFERENCES minutes(id)
) /*!80000 ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 */;
CREATE TABLE IF NOT EXISTS material_revision (
    id INTEGER NOT NULL /*!80000 AUTO_INCREMENT */ PRIMARY KEY, material_id INTEGER NOT NULL,
    version INTEGER NOT NULL, kind VARCHAR(24) NOT NULL, title VARCHAR(255) NOT NULL, source_filename VARCHAR(255), source_format VARCHAR(16) NOT NULL,
    normalized_text MEDIUMTEXT NOT NULL, content_hash VARCHAR(64) NOT NULL, char_count INTEGER NOT NULL,
    segments_json JSON NOT NULL, source_minutes_revision INTEGER,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP /*!80000 (6) */,
    CHECK (source_format IN ('paste','minutes','txt','md','docx','xlsx','pdf')),
    UNIQUE(material_id, version), FOREIGN KEY(material_id) REFERENCES topic_material(id)
) /*!80000 ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 */;
CREATE TABLE IF NOT EXISTS decision_answer (
    id INTEGER NOT NULL /*!80000 AUTO_INCREMENT */ PRIMARY KEY, topic_id INTEGER NOT NULL, speech_job_id INTEGER,
    request_id VARCHAR(36) NOT NULL, question_text MEDIUMTEXT NOT NULL, material_set_revision INTEGER NOT NULL,
    material_snapshot_json JSON NOT NULL, judgment_status VARCHAR(32) NOT NULL, result_json JSON NOT NULL,
    model_name VARCHAR(128) NOT NULL, prompt_version VARCHAR(32) NOT NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP /*!80000 (6) */,
    CHECK (judgment_status IN ('sufficient','insufficient_evidence')),
    UNIQUE(topic_id, request_id), FOREIGN KEY(topic_id) REFERENCES decision_topic(id),
    FOREIGN KEY(speech_job_id) REFERENCES speech_job(id)
) /*!80000 ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 */;
