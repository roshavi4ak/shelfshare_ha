# Changelog

All notable changes to the ShelfShare Home Assistant integration are documented in this file.

## 0.4.0 (release candidate)

- Add a native, read-only Game Night Calendar for each linked account on a compatible backend.
- Display hosted and confirmed Events with effective recurring dates and links to ShelfShare.
- Continue loading the existing sensors and actions when the backend has yet to advertise calendar support.
- Add account defaults and Event, series and individual-date reminder overrides.
- Include a private packing notification blueprint with reschedule checks and restart-safe delivery acknowledgements.
- Add opt-in reminders for ready pickups, club loan deadlines, overdue club loans and personal loan reminder dates.
- Detect confirmed Event moves, venue changes, cancellations and restorations, with a private notification blueprint.
- Pick games from your collection or group, select a box with NFC, find its shelf, and run independent table timers and room presets.
- Provide host and guest dashboard examples and a private, account-bound play review after End Game.
- Add local Assist intents for next Event, packing, game picks, and cited, opt-in rules answers.

## [0.3.2] - 2026-10-28

### Fixed
- Notification decisions offer only open and snooze. Accept/decline remain subject to confirmation inside ShelfShare.
- Notification opening can return a ShelfShare URL to scripts and automations.
- Summary totals use account-scoped queries, complete pagination and authoritative collection ownership, with active lending statuses matching the app.
- Shared-series event summaries resolve occurrence dates, overrides and cancellations.
- Backend/query failures no longer turn into healthy empty summaries; polling preserves the last snapshot as unavailable and respects rate limits.
- Several accounts can use the same backend. Key replacement and reconfiguration preserve existing entities and reject switching to another known account.
- Ambiguous actions require explicit account selection.
- Complete English, Bulgarian, German, Spanish and French translations cover setup, errors, sensors and actions.
- Downloadable diagnostics omit credentials, identifiers and personal content; detailed state attributes exclude identity fields and Recorder history.
- Multi-document examples validate without duplicate keys; automated runtime tests cover Home Assistant 2024.8.0 and 2026.10.4.
- HACS metadata and Marketplace installation guidance updated.

### Backend/application companion changes
- Deploy the updated summary/action/diagnostics functions with the application changes.
- ShelfShare Settings supports read-only keys by default, optional notification actions and 30/90/365-day expiry. Existing keys retain their scopes and expiry.
- No database migration is required.

## [0.3.1] - 2026-03-01

### Fixed
- Summary endpoint now counts libraries and upcoming events using the same membership rules as the app (`owner/creator OR members`).
- `libraries_count` and `owned_libraries_count` now match app data for users who own libraries but are not explicitly in `members`.

### Changed
- Added richer sensor attributes:
	- `sensor.shelfshare_libraries` includes `libraries`
	- `sensor.shelfshare_owned_libraries` includes owned `libraries`
	- `sensor.shelfshare_collection_games` includes `collection_preview`
	- lend/borrow sensors now expose direction-specific active lend lists.

## [0.3.0] - 2026-03-01

### Added
- New `shelfshare.get_diagnostics` service with response payload support.
- New `sensor.shelfshare_api_health` diagnostic sensor.
- New backend endpoint `home-assistant-diagnostics` for key health and rate-limit visibility.
- Server-side idempotency guard for duplicate `notification_action` calls.

### Changed
- Integration manifest version bumped to `0.3.0`.
- Release docs/checklist expanded for diagnostics endpoint/service validation.

## [0.2.0] - 2026-02-28

### Added
- New `shelfshare.refresh_now` service for immediate coordinator refresh.
- Backend request telemetry table and endpoint logging for Home Assistant API traffic.
- Endpoint-side API key rate limiting controls for summary/action calls.

### Changed
- Integration manifest version bumped to `0.2.0`.
- Release checklist now requires changelog + release notes template usage.

## [0.1.0] - 2026-02-28

### Added
- Initial ShelfShare Home Assistant custom integration.
- Sensors for upcoming events, lending/borrowing counts, collection/library counts, unread/actionable notifications.
- Services for `mark_notification_read`, `complete_notification`, and `run_notification_action`.
- Packaging workflow, release script, and smoke-test script.
