# Security Policy

## Supported Versions

Security fixes are provided for the latest `3.x` release of this maintained
fork.

## Reporting a Vulnerability

Please do not publish credentials, tokens, or exploitable details in a public
issue. Use the repository's private GitHub Security Advisory flow:

https://github.com/GlowsSama/gemini-balance/security/advisories/new

Include the affected version, reproduction steps, impact, and any suggested
mitigation. Reports will be acknowledged as soon as practical.

## Deployment Guidance

- Set a strong, random `AUTH_TOKEN`; never use an example value.
- Restrict management endpoints to trusted networks where possible.
- Terminate TLS in front of the service and set `ADMIN_COOKIE_SECURE=true`
  when HTTPS is handled by a reverse proxy.
- Keep `CORS_ALLOW_ORIGINS` empty unless browser access from another origin is
  explicitly required. List exact origins and never combine credentials with
  `*`.
- Protect `.env`, database files, logs, and backups as secrets.
- Run the container as the provided unprivileged user and keep dependencies
  updated through reviewed pull requests.

This policy applies to this maintenance fork. The original project is available
at https://github.com/snailyp/gemini-balance.
