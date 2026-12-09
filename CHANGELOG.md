# Changelog

All notable changes to this maintained fork are documented in this file.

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
