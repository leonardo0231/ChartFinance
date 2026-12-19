ALTER TABLE signal_event ADD COLUMN mirror_account TEXT;
CREATE INDEX signal_event_mirror ON signal_event(mirror_account, created_at);
CREATE INDEX signal_event_account ON signal_event(account_key, created_at);

ALTER TABLE order_intent ADD COLUMN change_json TEXT;
