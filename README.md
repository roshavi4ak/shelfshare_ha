# ShelfShare for Home Assistant

Connect ShelfShare to Home Assistant using a named, scoped API key. The integration
provides collection/library counts, active lending counts, upcoming Event previews,
notification controls, last sync and API health. It polls every five minutes by
default; configure 30–3,600 seconds in integration options.

## Install

On Home Assistant 2026.11+, use **Settings → Marketplace → Add from link** with:

https://github.com/roshavi4ak/shelfshare_ha

On older supported versions, add that URL in **HACS → Custom repositories** with
category **Integration**. Install ShelfShare, then restart if requested. Existing
HACS installations migrate with Home Assistant's Marketplace upgrade. ShelfShare
remains community content; it is not currently in the shared catalog.

[HACS/Marketplace transition](https://www.hacs.xyz/docs/marketplace/)

## Connect an account

1. In ShelfShare Settings, create a named Home Assistant key. Read-only access is
   enough for sensors; enable notification actions only if needed. Choose expiry.
   Existing access to the Settings section follows the application's current rollout.
2. Copy the key immediately; it is shown once. Use the same backend base URL as your
   ShelfShare installation (the Supabase/API base URL, not the web frontend).
3. In Home Assistant, open **Settings → Devices & services → Add integration → ShelfShare**.
4. Enter that URL, key, and an optional meaningful account label.

HTTPS is required for public backends. Local/private addresses also support HTTP.
URL credentials, query parameters and fragments are rejected, and API credentials
are never forwarded through redirects. Each household member can add their own
account using the same backend.

## Game Night Calendar

When the backend supports the calendar, ShelfShare adds a read-only calendar per
connected account. It shows published Events you host or have confirmed, including
separate dates for recurring Events. Moved dates use their current times and cancelled
dates are omitted. Each item description includes its ShelfShare link.

Open **Calendar** in Home Assistant or add its standard calendar card. The same
entity works with `calendar.get_events` and ordinary HA calendar triggers. It uses
the existing read-only key. If you connect before the backend upgrade, reload the
ShelfShare integration afterwards to add the calendar.

### Set your reminder times

Open the connected ShelfShare account’s **Configure** screen. Enable an account
default under **Default reminder** and set how many minutes before the start to
send it. Under **Event or date reminder**, choose an upcoming Event or a date in
a recurring series. Choose inherited timing, a custom lead time or skip. Use
**Recurring series reminder** to apply a rule to the entire series. An individual
date can override the series rule, including a series that normally skips reminders.
The picker lists dates in the next 62 days. Lead times can range from the event
start to 61 days in advance.

Import the [Game Night Reminder blueprint](examples/game-night-reminder.yaml)
and create one automation per account. Select the ShelfShare account and enter
your private phone’s `notify.mobile_app_…` action. A notification opens the exact
Event date and separates series-wide packing items from games promised for that
date’s tables. You can optionally enter the exact game room venue name and select
room-prep actions. Use automations only for a destination you intend to receive
your packing list. [Home Assistant blueprint import](https://www.home-assistant.io/docs/automation/using_blueprints/)

The packing, lending and Event change blueprints also accept a dedicated private
`notify.…` action. A Telegram or Discord destination can receive the message and
link if you have configured that action in Home Assistant. Reserve those
destinations for the member who owns the connected account.

Reminder timing follows changes to the Event start. Cancelled or ineligible dates
are skipped. If Home Assistant reconnects before an Event begins, it can send a
reminder it missed while offline. After the automation acknowledges delivery,
the reminder stays complete across restarts and later reschedules.

## Loan and pickup reminders

Open the connected account’s **Configure → Lending reminders** to enable the
categories you want. Ready-hold notifications can arrive as soon as the hold is
ready or a chosen number of hours before pickup expires. Club loans have
separate due-soon and overdue settings. For personal loans the alert uses your
ShelfShare reminder date. Renewing a club loan updates its future alerts.

Import the [Loan and Pickup Reminder blueprint](examples/loan-reminder.yaml).
Select your account and private phone notification action. Each reminder links to
the relevant Library or personal loan. Categories start off and are configured
per Home Assistant account. [Home Assistant blueprint import](https://www.home-assistant.io/docs/automation/using_blueprints/)

## Event change alerts

Enable **Event change alerts** in the account’s Configure screen and import the
[Event Change Alert blueprint](examples/event-change-alert.yaml). Select the account
and your phone. The integration starts observing upcoming dates after you enable
it. A successful sync can report a time or venue change, cancellation or restoration
for an observed date. The alert opens that date in ShelfShare.

## Set up a game table

1. Enable Home Assistant packages and copy the [room package](examples/game-room-package.yaml).
   Set the **ShelfShare account entry** helper to the entry ID of the account that
   owns the table and set **ShelfShare host phone notification action** to that
   person’s `notify.mobile_app_…` action. The service editor can generate YAML
   containing the entry ID when you choose the account.
2. Copy the [host dashboard](examples/game-room-dashboard.yaml) into a dashboard
   using its raw configuration editor. Add the [guest display](examples/game-room-guest-dashboard.yaml)
   as a separate dashboard. Keep the host dashboard on a trusted device. A guest
   display limits what the dashboard shows. Access to the Home Assistant instance
   and its entities is governed by Home Assistant's permissions.
3. Use `shelfshare.game_table` with `command: pick`, `players: 5`, and
   `max_minutes: 60` in Developer Tools or a script. Add `usernames` for a named
   group or `owned_by` for games the host owns. Use a returned game ID and name
   in the host dashboard’s game fields and choose **Select game for this table**.
   For scripts, use `command: select` and your table identifier, then call
   `load_kit` to show the game’s setup and score sheet when available.
4. Import the [Box Tag and Room Preset blueprint](examples/table-game-tag-and-room.yaml).
   Make one automation per box. Map each tag to a game, shelf label, optional
   shelf light or script, and optional setup and cleanup actions. For multiple
   copies at one table, choose one default for manually selected games. A scan
   picks the specific tagged copy. For games without a preset, import the
   [Default Room Preset blueprint](examples/table-room-fallback.yaml) and enter
   the comma-separated IDs of games that already have a preset.
5. Set turn length and warning time on the host dashboard. Import the
   [Turn Cues blueprint](examples/table-turn-cues.yaml) and choose light or
   audio actions. To use a physical button, create a device-trigger automation
   and call `script.shelfshare_new_turn`, `timer.pause`, `timer.start`,
   or `script.shelfshare_end_room` as appropriate.

Keep the tablet open to the room dashboard to see game changes automatically.
Use **Open game kit and score sheet** or **Open game** to open ShelfShare. Any
automatic navigation away from the dashboard depends on your tablet or kiosk
integration. Find Game Box can send the host a phone link even without a shelf
light. For a second table, copy the package and give its table, helpers, scripts,
automation IDs and dashboards unique names. Timer controls and already selected
games remain available when ShelfShare is unreachable.

### End Game and review a play

Use the host dashboard or call `script.shelfshare_end_room`. It finishes the local
session, stops the timer and runs the room’s cleanup actions. The review link goes
to the host’s configured phone. Sign in as the linked ShelfShare account, add
players and results as needed, and confirm the play. A completed session stays
available in Home Assistant if ShelfShare was offline. Run **Send play review to
host phone** when the connection returns or when a 24-hour review link expires.
Use `review_id` to reopen or discard a particular session via the table action.

## Ask Assist and get rules at the table

Copy the [Assist package](examples/assist-package.yaml) and add the
[English sentences](examples/assist-sentences-en.yaml) under `custom_sentences/en/`.
Use an English Home Assistant Assist pipeline on a private installation or device
you trust with your account’s agenda and packing list. Try “When is my next game
night?”, “What do I need to bring?” or “What can five of us play in an hour?”

For rules, create a ShelfShare key with **Read game rules**, reconfigure the
connected account with it, and select the intended game or edition. Ask
“Ask ShelfShare rules [your question]”. Add the
[Rulebook Answer blueprint](examples/rule-answer-notification.yaml) to send the
answer and page citations to a selected phone. If the answer takes longer,
Assist acknowledges the request and the same automation delivers the answer
when ready. Supported rulebooks and waiting requests depend on the backend
and active Home Assistant instance.

## Keys, recovery and upgrades

Replace a revoked/expired key through the integration's reauthentication prompt.
Use **Reconfigure** to change the backend URL or key for the same account. A key for
a different known account is rejected. Existing config-entry/entity IDs, customized
names and history remain intact. A healthy legacy URL-only entry learns its account
identity on the next successful setup. For an expired legacy entry, verify that its
replacement key belongs to the original account before confirming recovery.

## Actions

All actions accept optional `entry_id`; use Home Assistant's account selector.
When several accounts are loaded, selection is required rather than picking one.

- `shelfshare.refresh_now`: refresh sensors, the calendar and enabled lending reminders when available.
- `shelfshare.get_diagnostics`: return redacted local/server health counters.
- `shelfshare.game_table`: pick games, manage a table, retrieve an agenda or review, and ask rules when enabled.
- `shelfshare.mark_notification_read`: `notification_id`.
- `shelfshare.complete_notification`: `notification_id`; completion does not accept
  an invitation, a loan, or any other request.
- `shelfshare.run_notification_action`: `notification_id`, `notification_type`,
  `related_id`, and `decision` (`view` or `snooze`; default `view`).
  `view` records that the notification was opened and returns its app URL when an
  action response is requested. The caller must open that URL. `snooze` suppresses
  this notification type for one hour. Accept/decline require confirmation in
  ShelfShare and are deliberately not offered here.

[Action examples](examples/service-calls.yaml) · [English dashboard example](examples/lovelace-dashboard.yaml)

## Data and privacy

Counts are totals; list attributes are bounded previews. Active loans follow the
application's `accepted`, `lend`, and `shipped back` states, excluding archived rows.
Shared-series Events use effective occurrence dates and cancellation overrides.
Failed reads mark data unavailable instead of publishing false zeros; API health
remains available to explain failure/recovery. Rate limits use bounded backoff.

Download diagnostics through **Settings → Devices & services → ShelfShare** or the
response-capable action. Diagnostics exclude keys, account/member IDs, titles,
notification text and collection/loan payloads. Detailed sensor attributes are
excluded from Recorder history; existing history is not retroactively removed.
Notifications expose technical references and an app URL, rather than private
message text. Never put API keys in shared dashboard YAML.

Setup, entities and actions are translated into English, Bulgarian, German,
Spanish and French. Dashboard YAML is an editable English example.

## Development and validation

The monorepo source is `home_assistant/shelfshare`; publication uses the dedicated
`shelfshare_ha` repository. The integration uses ordinary source-directory
installation. Do not enable `zip_release` for the general manual-install archive.

```sh
python -m pip install -r tests/requirements.txt
python scripts/validate.py
python -m pytest -q
python scripts/package_release.py --version 0.4.0
```

Use Python 3.14 for the current test requirements. The separate
`tests/requirements-min.txt` validates Home Assistant 2024.8.0 with Python 3.12 and
historical transitive dependency constraints. CI runs both versions. Automatic
hassfest runs in the split repository; the manual catalog-validation workflow
runs HACS without ignored checks once the publisher supplies catalog metadata,
license and branding. Catalog submission is separate from custom-link updates.

Use `scripts/smoke_test_endpoints.py` only against an explicitly selected synthetic
account/notification. Action smoke tests mutate that test account. Never commit keys.
See [release checklist](RELEASE_CHECKLIST.md).

The monorepo's `scripts/sync_split_repo.ps1` can mirror files into the sibling
`release/shelfshare_ha` checkout. Inspect its dry run and the destination's local
changes before using mirror mode. Publication requires a separate reviewed release.
