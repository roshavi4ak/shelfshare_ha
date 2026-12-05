# ShelfShare Home Assistant release checklist

## Validate and prepare

- Update `manifest.json`, changelog and release notes.
- Run `python scripts/validate.py`; it validates all YAML documents, rejects
  duplicate keys and checks all five translation structures.
- Run `pytest -q` on the advertised minimum and current Home Assistant versions.
- In the monorepo, run the summary Deno tests, endpoint type checks, relevant
  Flutter tests, localization sync/gen-l10n and the theme-token guard.
- Ensure tests/translations/workflows reach the split repository. Run hassfest.
- Package the manual-install archive and verify it contains no caches, test output
  or credentials. Keep source-directory installation in HACS/Marketplace.

## Backend companion

- Deploy `home-assistant-summary`, `home-assistant-action`, and
  `home-assistant-diagnostics` using the release owner's normal procedure.
- 0.3.2 requires no database migration. Do not apply old migrations.
- For 0.4.0, have the release owner apply and verify the tracked calendar,
  packing, lending, Event observations and game table migrations. Then deploy
  the updated summary, play-review and MCP functions and matching web release.
- Configure the shared play-review signing secret and the Rules Assistant service
  settings in the companion functions.
- `HA_APP_URL` optionally overrides the public notification destination; it must
  be an HTTPS URL without credentials. Default: `https://app.belovezem.com`.
- Verify synthetic-account summaries and read/open/snooze controls; accept and
  decline must still require confirmation in ShelfShare.

## Runtime and upgrade verification

- Upgrade an existing HACS installation; confirm config entry, entity unique IDs,
  customized entity IDs and dashboards remain.
- Exercise HACS → Marketplace migration on the final supported 2026.11 release,
  plus a fresh custom-link install. Source/runtime tests do not replace this check.
- Connect two accounts to the same backend; actions require an explicit account.
- Replace a key for the same account; reject a key belonging to another account.
- Verify the expired-legacy-entry guidance and backend URL reconfiguration.
- Exercise read-only/expired/revoked keys, offline/timeout, bad payloads, rate-limit
  backoff and recovery. Last data must become unavailable rather than zero.
- Download diagnostics and inspect them for any personal content or credentials.
- Check English, Bulgarian, German, Spanish and French entities/config/actions.
- Verify per-Event and per-date reminder timing, loan renewal and pickup, and an
  Event move, cancellation and restoration reaching the selected phone once.
- Test tagged copies, the shelf light, default and game-specific room actions,
  the timer after restart, and separate host and guest dashboards.
- End a session while offline, reopen the review after recovery, and confirm once
  as the host. Try the same link as a different signed-in member.
- Test the local Assist agenda, packing, game picker and cited rules. Check a
  deferred answer after selecting another game. Verify native MCP Client OAuth
  independently before offering that connection mode.
- Revoke temporary test keys after verification.

## Publish

- Review and sync the split repository without overwriting unrelated local changes.
- Publish a full versioned release only after validation and release-owner review.
- Verify the custom-link install/update and any required restart.
- For later catalog submission, choose a license and supply repository metadata and
  approved branding, then run the manual HACS catalog-validation workflow with no
  ignored checks. A catalog submission is not required to update custom-link users.
