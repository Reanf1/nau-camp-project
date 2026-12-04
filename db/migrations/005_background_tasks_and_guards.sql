-- 后台记录和两种人工核对状态独立保存，既有会议和台账条目继续沿用原编号。
CREATE TABLE IF NOT EXISTS background_task (
    id INTEGER NOT NULL /*!80000 AUTO_INCREMENT */ PRIMARY KEY,
    task_type VARCHAR(24) NOT NULL CHECK (task_type IN ('speech_transcribe','minutes_generate','allocation_suggest')),
    status VARCHAR(12) NOT NULL CHECK (status IN ('queued','running','succeeded','failed')),
    title TEXT NOT NULL, meeting_id INTEGER, speech_job_id INTEGER, attempt_id VARCHAR(36),
    progress_current INTEGER NOT NULL DEFAULT 0, progress_total INTEGER NOT NULL DEFAULT 0,
    progress_text VARCHAR(128) NOT NULL, error_message TEXT, result JSON,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP /*!80000 (6) */,
    started_at DATETIME(6), finished_at DATETIME(6),
    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP /*!80000 (6) */,
    FOREIGN KEY (meeting_id) REFERENCES meeting(id),
    FOREIGN KEY (speech_job_id) REFERENCES speech_job(id)
) /*!80000 ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 */;

CREATE TABLE IF NOT EXISTS minutes_date_warning (
    item_id INTEGER NOT NULL PRIMARY KEY,
    suggested_due_display VARCHAR(128) NOT NULL,
    FOREIGN KEY (item_id) REFERENCES minutes_item(id)
) /*!80000 ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 */;

CREATE TABLE IF NOT EXISTS kept_stale_contribution (
    event_id INTEGER NOT NULL PRIMARY KEY,
    FOREIGN KEY (event_id) REFERENCES project_event(id)
) /*!80000 ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 */;

CREATE TABLE IF NOT EXISTS meeting_suggestion_lease (
    meeting_id INTEGER NOT NULL PRIMARY KEY,
    attempt_id VARCHAR(36) NOT NULL,
    FOREIGN KEY (meeting_id) REFERENCES meeting(id)
) /*!80000 ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 */;
