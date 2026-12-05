from __future__ import annotations

DOMAIN = "shelfshare"

CONF_BASE_URL = "base_url"
CONF_API_KEY = "api_key"
CONF_ACCOUNT_ID = "account_id"
CONF_SCAN_INTERVAL = "scan_interval"
CONF_REMINDER_DEFAULT = "reminder_default"
CONF_REMINDER_OVERRIDES = "reminder_overrides"
DEFAULT_REMINDER_MINUTES = 45
MAX_REMINDER_MINUTES = 61 * 24 * 60
REMINDER_OFF = -1
EVENT_REMINDER_DUE = "shelfshare_calendar_reminder_due"
SERVICE_CALENDAR_REMINDER_DETAILS = "calendar_reminder_details"
SERVICE_ACKNOWLEDGE_CALENDAR_REMINDER = "acknowledge_calendar_reminder"
ATTR_REMINDER_ID = "reminder_id"
CONF_LENDING_REMINDERS = "lending_reminders"
LENDING_NOTICE_TYPES = ("pickup", "club_due", "club_overdue", "personal")
EVENT_LENDING_REMINDER_DUE = "shelfshare_lending_reminder_due"
SERVICE_LENDING_REMINDER_DETAILS = "lending_reminder_details"
SERVICE_ACKNOWLEDGE_LENDING_REMINDER = "acknowledge_lending_reminder"
CONF_EVENT_ALERTS = "event_alerts"
EVENT_EVENT_ALERT_DUE = "shelfshare_event_alert_due"
SERVICE_EVENT_ALERT_DETAILS = "event_alert_details"
SERVICE_ACKNOWLEDGE_EVENT_ALERT = "acknowledge_event_alert"
SERVICE_GAME_TABLE = "game_table"

DEFAULT_NAME = "ShelfShare"
DEFAULT_SCAN_INTERVAL = 300

SUMMARY_PATH = "/functions/v1/home-assistant-summary"
ACTION_PATH = "/functions/v1/home-assistant-action"
DIAGNOSTICS_PATH = "/functions/v1/home-assistant-diagnostics"

PLATFORMS = ["sensor", "calendar"]

SERVICE_MARK_NOTIFICATION_READ = "mark_notification_read"
SERVICE_COMPLETE_NOTIFICATION = "complete_notification"
SERVICE_RUN_NOTIFICATION_ACTION = "run_notification_action"
SERVICE_REFRESH_NOW = "refresh_now"
SERVICE_GET_DIAGNOSTICS = "get_diagnostics"

ATTR_ENTRY_ID = "entry_id"
ATTR_NOTIFICATION_ID = "notification_id"
ATTR_NOTIFICATION_TYPE = "notification_type"
ATTR_RELATED_ID = "related_id"
ATTR_DECISION = "decision"
