UPDATE project_event SET source_kind = 'system'
WHERE action = 'delete_meeting' AND source_kind = 'manual';
