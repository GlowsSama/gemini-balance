# Changelog

All notable changes to this maintained fork are documented in this file.

## [3.0.12] - 2026-12-15

### Changed

- Version bump for release pipeline connectivity verification. No functional
  code changes.

## [3.0.11] - 2026-12-10

### Fixed

- Prevent the model picker's UI list from being submitted as an unknown
  configuration field, which caused the full configuration form to return
  HTTP 400.
- Avoid parsing `SAFETY_SETTINGS` as a generic string array before populating
  its dedicated editor.
- Surface the server's unified `error.message` response in configuration save
  failures instead of only showing a generic HTTP status.

## [3.0.10] - 2026-12-10

### Fixed

- Store UTC-naive timestamps in database `TIMESTAMP` columns so PostgreSQL
  writes work correctly with `asyncpg`.
- Normalize timestamps for startup setting synchronization, configuration
  saves, error logs, request logs, and Files API records.
- Keep timestamp filtering and expiration checks consistent with the database
  representation.

### Verification

- Full test suite: 133 tests passed.

## [3.0.9] - 2026-12-10

### Fixed

- Use driver-specific async connection pool options so PostgreSQL starts with
  `asyncpg` instead of failing on the unsupported SQLAlchemy `pool_recycle`
  argument.
- Keep `pool_recycle` for the MySQL async driver while using
  `max_inactive_connection_lifetime` for PostgreSQL.

### Verification

- Full test suite: 129 tests passed.

## [3.0.8] - 2026-12-10

### Fixed

- Show actionable API error messages in the database configuration panel,
  including failures returned by the application's unified error format.
- Explain that `/app/data` must be writable by container UID `10001` when
  saving a database startup configuration fails due to filesystem permissions.

### Documentation

- Add Unraid-compatible ownership and permission commands for the persistent
  data bind mount.

### Verification

- Full test suite: 128 tests passed.

## [3.0.7] - 2026-12-10

### Added

- Add a database connection and migration panel to the admin configuration
  page for SQLite, PostgreSQL, and MySQL.
- Add connection testing, startup configuration persistence, environment
  fallback, and current-database-to-empty-target migration.
- Stream table copies in batches, reset PostgreSQL identity sequences, and
  clean up target tables if saving the startup configuration fails.
- Validate SQLite database paths as relative paths under `data/`.

### Changed

- Keep SQLite as the default database so the application can start without a
  separate MySQL service.
- Persist WebUI database selections in `data/database.json` with `0600`
  permissions; the file takes precedence over `.env` on restart.
- Restrict the database configuration API to database fields and mask stored
  passwords.
- Run database connection checks outside the async event loop.
- Consolidate the configuration page into API, model, advanced, and logging
  tabs, with low-frequency integrations, proxy, streaming, scheduler, safety,
  upload, and log-retention settings collapsed by default.
- Group Key routing, failure, cooldown, timeout, and retry controls into a
  collapsed `Key behavior` section.
- Expose Files API cleanup and user-isolation settings in a collapsed advanced
  section instead of requiring environment-only configuration.
- Add model search, AI Studio category filters, and batch show/hide controls to
  the model management page.
- Show dependent advanced settings only when their parent feature is enabled,
  reducing unrelated configuration controls.
- Clarify configuration labels for retry, failure, routing, and model-filter
  behavior.
- Document the difference between the full `/v1/chat/completions` adapter and
  direct `/openai/v1/chat/completions` forwarding.

### Fixed

- Validate configuration updates before writing to the database, discard only
  invalid database overrides during startup, and avoid partial in-memory
  updates when persistence fails.
- Restore environment and `.env` values on reset with system environment
  precedence, while preserving the active database connection settings.
- Keep legacy model filters visible in the UI and clearly mark models they
  block, without overriding the newer model visibility controls.
- Validate the Files API cleanup interval so invalid values cannot create
  broken scheduler state.
- Fix mobile navigation wrapping and footer overlap on narrow screens.

### Packaging

- Publish the rolling `dev` image from `main` only. Version tags no longer
  overwrite `latest`; updating `latest` requires an explicit manual workflow
  run.
- Use the rolling `dev` image in the default Compose file.

### Verification

- Full test suite: 127 tests passed.

## [3.0.6] - 2026-12-10

### Added

- Classify Gemini models into AI Studio-style groups: text output,
  multimodal generation, Decisions API, agents, Live API, and other models.
- Add category badges, per-category counts, and category filtering to the model
  visibility panel.

### Changed

- Apply the model visibility panel's bulk show/hide actions to the current
  search and category filter instead of always changing every model.
- Keep derived models grouped with their base model and classify generated
  image aliases as multimodal models.

### Verification

- Added regression coverage for all model categories and derived image model
  classification.
- Full test suite: 75 tests passed.

## [3.0.5] - 2026-12-10

### Fixed

- Preserve Gemini `thoughtSignature` values across OpenAI Chat Completions and
  Responses API function-call round trips.
- Recover signatures from a bounded in-process `call_id` cache when clients
  discard the compatibility field while replaying tool-call history.
- Emit a terminal `response.failed` SSE event when the upstream Responses stream
  fails after `response.created`, instead of closing the connection without a
  completion event.

### Verification

- Added regression coverage for signature replay, Responses function-call
  round trips, streaming signatures, and failed-stream termination.

## [3.0.4] - 2026-12-10

### Added

- Add configurable Key routing strategies for Gemini and Vertex Express keys:
  `load_balance` for sequential round-robin, `weighted` for smooth weighted
  round-robin, and `single_key_exhausted` for staying on the active Key until
  it is unavailable.
- Add per-Key weights to the admin configuration page. Missing weights default
  to `1`, and configured weights are limited to `1-1000`.
- Accept compatibility aliases for routing strategy names while persisting the
  normalized strategy value.

### Changed

- Keep `load_balance` as the default so existing deployments retain their
  current sequential polling behavior.
- Apply the selected routing strategy consistently to normal Gemini Keys and
  Vertex Express Keys, including health, cooldown, disabled, and failure checks.
- Mask Key values in the weight editor using the same sensitive-field handling
  as the existing API Key configuration.

### Fixed

- Select a healthy Key for file uploads instead of bypassing cooldown and
  disabled-key checks.

### Verification

- Added regression coverage for strategy aliases, database persistence,
  sequential routing, smooth weighted distribution, single-Key switching, and
  Vertex routing.
- Full test suite: 69 tests passed.

### Notes

- Gemini's model-list API does not expose real remaining quota. The
  `single_key_exhausted` strategy switches only after upstream rate limiting,
  quota exhaustion, cooldown, authentication failure, or repeated request
  failures.

## [3.0.3] - 2026-12-10

### Added

- Add optional PostgreSQL support through `docker-compose.postgres.yml`, with
  `psycopg2` for synchronous SQLAlchemy connections and `asyncpg` for the
  application database pool.
- Add a model visibility panel to the admin configuration page. Models can be
  searched, hidden individually, or hidden in bulk, including derived
  `-search`, `-image`, `-non-thinking`, and `-chat` aliases.
- Add `HIDDEN_MODELS` and normalize entries from comma-separated strings or
  JSON lists, including deduplication and removal of the `models/` prefix.

### Changed

- Disable and comment out the legacy free-tier allowlist in `.env.example`.
  Manual visibility filtering is the recommended default because Gemini's
  model-list API does not expose account tier or `0/0` quota state.
- Keep the default Docker Compose deployment on SQLite. PostgreSQL is an
  explicit overlay and does not replace the simple default setup.

### Fixed

- Reject hidden models consistently in native Gemini, OpenAI-compatible, and
  Responses API requests.
- Keep hidden models visible to the admin panel with `enabled=false` so they
  can be selected again without losing them from the UI.
- Ensure the `-chat` proxy suffix is accepted only for `CREATE_IMAGE_MODEL`.

## [3.0.2] - 2026-12-10

### Added

- Publish a rolling `dev` container tag from `main` and release tags. Pull
  `ghcr.io/glowssama/gemini-balance:dev` to get the latest development image
  without changing the image tag.
- Add the OpenAI Responses API compatibility routes `/responses`,
  `/v1/responses`, and `/openai/v1/responses`, including text, function calls,
  JSON schema output, and SSE events.
- Add an optional free-tier model allowlist. The Gemini model-list API does not
  expose account tier or `0/0` quota information, so filtering is intentionally
  an explicit, editable allowlist rather than a guessed quota check.

### Fixed

- Convert Responses `function_call_output` items to Gemini `functionResponse`
  parts and preserve the function name through `call_id`.
- Merge all Gemini response parts during streaming so text and function calls
  are not lost when the first part is not the only meaningful part.
- Map OpenAI `tool_choice` to Gemini `functionCallingConfig`, set
  `finish_reason=tool_calls`, and map structured `response_format` requests to
  Gemini JSON generation settings.
- Return a clear HTTP 400 for `previous_response_id` because the proxy is
  stateless; clients must send the full input history instead of silently
  receiving an unrelated response.

### Verification

- Added regression coverage for Responses routes, function-call round trips,
  streaming function-call events, free-tier filtering, tool schemas, and
  structured output.
- Tested the compatibility paths with `gemini-2.5-flash-lite` where available.

## [3.0.1] - 2026-12-10

### Fixed

- Strip `strict` and recursively remove `additionalProperties` from tool
  schemas before converting them to Gemini `FunctionDeclaration` payloads.
- Preserve user-defined property names that happen to match unsupported JSON
  Schema keywords.
- Apply the shared schema sanitizer to the OpenAI-compatible, native Gemini,
  and Vertex Express chat paths.

### Verification

- Reproduced the reported Gemini HTTP 400 with a nested function schema.
- Confirmed the same request succeeds with `gemini-2.5-flash-lite` after the
  fix and returns a valid function call.

## [3.0.0] - 2026-12-10

This is the first maintenance-fork release. It focuses on current Gemini API
compatibility, safe retry behavior, administrator authentication, and
reproducible deployment.

### Security

- Require administrator authentication for configuration, key management,
  statistics, scheduler, and error-log APIs.
- Support administrator authentication through `Authorization: Bearer`,
  `x-admin-token`, and the same-origin admin cookie.
- Use constant-time token comparison and redact API keys in logs.
- Harden admin cookies with `HttpOnly`, `SameSite=Strict`, `Path=/`, and
  automatic or explicit `Secure`.
- Reject cross-site cookie-authenticated mutations.
- Stop reflecting unexpected internal exception text to clients.
- Disable credentialed wildcard CORS and require explicit allowed origins.

### Reliability

- Use SQLite as the default database and no longer require MySQL for a basic
  deployment.
- Reuse a shared `httpx.AsyncClient` and close it during application shutdown.
- Preserve upstream status codes and `Retry-After` headers.
- Permanently disable keys only for authentication failures; apply temporary
  cooldowns for rate limits, network errors, and upstream 5xx responses.
- Avoid replaying a streamed response on another key after output has started.
- Correctly release and rotate ordinary and Vertex keys after retryable errors.

### Gemini Compatibility

- Send upstream Gemini API keys through `x-goog-api-key`.
- Accept unknown request fields and forward them to Gemini.
- Preserve native Gemini non-streaming responses, including multiple parts,
  `thoughtSignature`, and tool calls.
- Preserve raw SSE payloads for Gemini and Vertex streaming.
- Add `MODEL_ALIASES` and combined `-search`, `-image`, and `-non-thinking`
  suffix resolution.
- Protect Vertex payload construction when `generationConfig` is absent.

### Packaging

- Pin runtime dependencies to the tested release set.
- Run the container as an unprivileged user.
- Publish multi-architecture images to
  `ghcr.io/glowssama/gemini-balance`.
- Add compilation, regression-test, dependency-audit, Docker, and GitHub
  Release workflows.

### Upgrade Notes

- `DATABASE_TYPE` now defaults to `sqlite`. Set `DATABASE_TYPE=mysql` and fill
  the `MYSQL_*` values to keep an existing MySQL deployment.
- Set a strong, unique `AUTH_TOKEN`. Example values from `.env.example` must
  never be used in production.
- Browser clients that call the API across origins must list exact origins in
  `CORS_ALLOW_ORIGINS`.
- If TLS terminates at a reverse proxy, set `ADMIN_COOKIE_SECURE=true`.

This release does not claim to address a specific CVE. Security-sensitive
deployments should review [SECURITY.md](SECURITY.md) and the license before
upgrading.
