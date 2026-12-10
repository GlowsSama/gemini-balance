[Read this document in Chinese](README_ZH.md)

# Gemini Balance - Maintained Fork

<p align="center">
  <a href="https://www.python.org/"><img src="https://img.shields.io/badge/Python-3.12-blue.svg" alt="Python"></a>
  <a href="https://fastapi.tiangolo.com/"><img src="https://img.shields.io/badge/FastAPI-0.162-green.svg" alt="FastAPI"></a>
  <a href="https://www.uvicorn.org/"><img src="https://img.shields.io/badge/Uvicorn-running-purple.svg" alt="Uvicorn"></a>
  <a href="https://github.com/GlowsSama/gemini-balance/releases"><img src="https://img.shields.io/github/v/release/GlowsSama/gemini-balance" alt="Latest release"></a>
</p>

> **Maintenance fork**: This repository is maintained from
> [snailyp/gemini-balance](https://github.com/snailyp/gemini-balance). It is not
> the original upstream. Version `3.0.7` adds WebUI database selection and
> migration, optional PostgreSQL deployment, model visibility controls, Gemini
> compatibility, administrator authentication, and retry behavior.
>
> **License**: This project remains licensed under
> [CC BY-NC 4.0](LICENSE). Commercial use, resale, paid API hosting, and other
> commercial distribution are prohibited. Preserve attribution to the original
> author when redistributing or modifying the project.

---

## 📖 Project Introduction

**Gemini Balance** is a FastAPI service that proxies and load-balances Google
Gemini API requests. It manages multiple Gemini and Vertex API keys, provides
OpenAI-compatible endpoints, and includes an authenticated administration UI.

The maintained fork focuses on forward-compatible request handling, native
Gemini response passthrough, safe key rotation, and a deployment path that works
without an external database. See [CHANGELOG.md](CHANGELOG.md) for the `3.0.6`
changes and [SECURITY.md](SECURITY.md) before exposing the service publicly.

<details>
<summary>📂 View Project Structure</summary>

```plaintext
app/
├── config/       # Configuration management
├── core/         # Core application logic (FastAPI instance creation, middleware, etc.)
├── database/     # Database models and connections
├── domain/       # Business domain objects
├── exception/    # Custom exceptions
├── handler/      # Request handlers
├── log/          # Logging configuration
├── main.py       # Application entry point
├── middleware/   # FastAPI middleware
├── router/       # API routes (Gemini, OpenAI, status page, etc.)
├── scheduler/    # Scheduled tasks (e.g., Key status check)
├── service/      # Business logic services (chat, Key management, statistics, etc.)
├── static/       # Static files (CSS, JS)
├── templates/    # HTML templates (e.g., Key status page)
└── utils/        # Utility functions
```
</details>

---

## ✨ Feature Highlights

*   **Multi-Key Routing**: Choose sequential load balancing, weighted smooth round-robin, or single-key mode that switches only after the active key is exhausted or cooling down.
*   **Authenticated Administration**: Configuration, key management, scheduler, statistics, and error-log APIs require `AUTH_TOKEN`.
*   **Gemini Compatibility**: Sends upstream keys with `x-goog-api-key`, accepts forward-compatible request fields, and preserves native JSON/SSE responses.
*   **Responses API**: Provides `/v1/responses` and `/openai/v1/responses` adapters for text, function calls, structured JSON, and SSE streaming.
*   **Model Visibility Panel**: Search, select, and bulk show/hide models in the admin configuration page. Hidden models are removed from downstream lists and request validation.
*   **Optional PostgreSQL**: Keep SQLite as the default, or select PostgreSQL/MySQL in the admin UI and copy the current data into an empty target before restarting.
*   **Safe Retries**: Honors `Retry-After`, applies temporary cooldowns for `429`/`5xx`/network failures, and never replays a stream after output has started.
*   **Model Aliases**: Use `MODEL_ALIASES` and combine `-search`, `-image`, and `-non-thinking` suffixes, such as `fast-search-image-non-thinking`.
*   **Visual Configuration**: Configurations modified through the admin backend take effect immediately without restarting.
    ![Configuration Panel](files/image4.png)
*   **Dual Protocol API Compatibility**: Supports both Gemini and OpenAI CHAT API formats.
    *   OpenAI Base URL: `http://localhost:8000(/hf)/v1`
    *   Gemini Base URL: `http://localhost:8000(/gemini)/v1beta`
*   **Image-Text Chat & Modification**: Configure models with `IMAGE_MODELS` to support image-text chat and editing. Use the `configured_model-image` model name to invoke.
    ![Chat with Image Generation](files/image6.png)
    ![Modify Image](files/image7.png)
*   **Web Search**: Configure models with `SEARCH_MODELS` to support web search. Use the `configured_model-search` model name to invoke.
    ![Web Search](files/image8.png)
*   **Key Status Monitoring**: Provides a `/keys_status` page (authentication required) for real-time monitoring.
    ![Monitoring Panel](files/image.png)
*   **Detailed Logging**: Provides detailed error logs for easy troubleshooting.
    ![Call Details](files/image1.png)
    ![Log List](files/image2.png)
    ![Log Details](files/image3.png)
*   **Flexible Key Addition**: Add keys in batches using the `gemini_key` regex, with automatic deduplication.
    ![Add Key](files/image5.png)
*   **Failure Retry & Auto-Disable**: Automatically retries failed API requests (`MAX_RETRIES`) and disables keys after excessive failures (`MAX_FAILURES`).
*   **Comprehensive API Compatibility**:
    *   **Embeddings API**: Fully compatible with the OpenAI `embeddings` API format.
    *   **Image Generation API**: Adapts the `imagen-3.0-generate-002` model to the OpenAI image generation API format.
*   **Automatic Model List Maintenance**: Automatically fetches and syncs the latest model lists from Gemini and OpenAI.
*   **Proxy Support**: Supports HTTP/SOCKS5 proxies (`PROXIES`).
*   **Docker Support**: Provides Docker images for both AMD and ARM architectures.
    *   Image Address: `ghcr.io/glowssama/gemini-balance:latest`
    *   Rolling development image: `ghcr.io/glowssama/gemini-balance:dev`

---

## 🚀 Quick Start

### Option 1: Docker Compose (Recommended)

1.  **Get `docker-compose.yml`**:
    Download the `docker-compose.yml` file from the project repository.
2.  **Prepare `.env` file**:
    Copy `.env.example` to `.env`. Set `API_KEYS`, `ALLOWED_TOKENS`, and a strong,
    random `AUTH_TOKEN`. SQLite is the default and requires no database service.
3.  **Start Services**:
    In the directory containing `docker-compose.yml` and `.env`, run:
    ```bash
    docker-compose up -d
    ```

    To use PostgreSQL instead:
    ```bash
    docker compose -f docker-compose.yml -f docker-compose.postgres.yml up -d
    ```
    Set `PGSQL_USER`, `PGSQL_PASSWORD`, and `PGSQL_DATABASE` in `.env` first.
    PostgreSQL data is stored in a separate named volume.

### Switch Databases from the Web UI

SQLite is the default and requires no external database service. Open
“Database connection and migration” in the admin configuration page to test a
connection, save a startup configuration, or copy the current tables into an
empty target database.

To migrate an existing deployment:

1. Back up the current database and `/app/data`.
2. Keep the current application and MySQL running, then start an empty
   PostgreSQL service.
3. Enter the PostgreSQL host, port, user, password, and database name in the
   admin page, then click “Test connection”.
4. Click “Migrate existing data and switch”. The target must be empty; the
   migration endpoint never overwrites existing tables.
5. After a successful migration, restart the `gemini-balance` container. The
   selection is stored in `data/database.json` and takes precedence over
   `.env`.
6. Verify settings, models, logs, and file records before stopping MySQL.

Persist `/app/data` in the container, for example:

```yaml
volumes:
  - /mnt/user/Docker/gemini-balance/data:/app/data
```

Without this mount, SQLite and `data/database.json` disappear when the
container is recreated. To return to environment-based configuration, use
“Restore environment configuration” in the same panel and restart the
container. The startup file contains database passwords, is written with
`0600` permissions, and must not be committed to Git.

The application runs as UID `10001`. When `/app/data` is a host bind mount,
make sure that directory is writable by that UID:

```bash
mkdir -p /mnt/user/Docker/gemini-balance/data
chown -R 10001:10001 /mnt/user/Docker/gemini-balance/data
chmod 700 /mnt/user/Docker/gemini-balance/data
```

### Option 2: Docker Command

1.  **Pull Image**:
    ```bash
    docker pull ghcr.io/glowssama/gemini-balance:latest
    ```
    For the latest build from `main`, pull `:dev` instead:
    ```bash
    docker pull ghcr.io/glowssama/gemini-balance:dev
    ```
    Pushing `main` updates only `:dev`. Version tags publish their versioned
    image tags; `:latest` is updated only by an explicit manual workflow run.
2.  **Prepare `.env` file**:
    Copy `.env.example` to `.env` and configure it.
3.  **Run Container**:
    ```bash
    docker run -d -p 8000:8000 --name gemini-balance \
    -v gemini-balance-data:/app/data \
    --env-file .env \
    ghcr.io/glowssama/gemini-balance:latest
    ```
    *   `-d`: Detached mode.
    *   `-p 8000:8000`: Map container port 8000 to host.
    *   `-v gemini-balance-data:/app/data`: Mount a named volume for SQLite data and persistent files.
    *   `--env-file .env`: Load environment variables.

### Option 3: Local Development

1.  **Clone and Install**:
    ```bash
    git clone https://github.com/GlowsSama/gemini-balance.git
    cd gemini-balance
    pip install -r requirements.txt
    ```
2.  **Configure Environment**:
    Copy `.env.example` to `.env` and configure it.
3.  **Start Application**:
    ```bash
    uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
    ```
    Access the application at `http://localhost:8000`.

---

## ⚙️ API Endpoints

### Gemini API Format (`/gemini/v1beta`)

This endpoint is directly forwarded to official Gemini API format endpoint, without advanced features.

*   `GET /models`: List available Gemini models.
*   `POST /models/{model_name}:generateContent`: Generate content.
*   `POST /models/{model_name}:streamGenerateContent`: Stream content generation.

### OpenAI API Format

#### Advanced OpenAI Compatibility (HF Style)

Use these routes for the full compatibility adapter, including tool calls,
streaming adaptation, model visibility, and fake streaming.

*   `GET /hf/v1/models`: List models.
*   `POST /hf/v1/chat/completions`: Chat completion.
*   `POST /hf/v1/embeddings`: Create text embeddings.
*   `POST /hf/v1/images/generations`: Generate images.

#### Standard OpenAI Compatibility

The `/v1/chat/completions` route uses the full OpenAI Chat adapter, including
tools, streaming, model aliases, and model visibility filtering.

*   `POST /v1/chat/completions`: OpenAI Chat completion adapter.

The `/openai` routes are direct compatibility forwarding and do not add the
advanced Chat adaptation layer.

*   `GET /openai/v1/models`: List models.
*   `POST /openai/v1/chat/completions`: Direct OpenAI-compatible forwarding.
*   `POST /openai/v1/embeddings`: Create text embeddings.
*   `POST /openai/v1/images/generations`: Generate images.
*   `POST /responses`: Responses API shorthand used by some Codex-compatible clients.
*   `POST /v1/responses`: OpenAI Responses API compatibility adapter.
*   `POST /openai/v1/responses`: Responses API adapter under the prefixed route.

Responses API support is stateless. `previous_response_id` is rejected with
HTTP 400; send the complete conversation in `input` instead.

---

<details>
<summary>📋 View Full Configuration List</summary>

| Configuration Item | Description | Default Value |
| :--- | :--- | :--- |
| **Database** | | |
| `DATABASE_TYPE` | `sqlite`, `mysql`, or `postgresql` | `sqlite` |
| `SQLITE_DATABASE` | Relative SQLite filename under `data/` | `default_db` |
| `MYSQL_HOST` | MySQL host address | `localhost` |
| `MYSQL_SOCKET` | MySQL socket address | `/var/run/mysqld/mysqld.sock` |
| `MYSQL_PORT` | MySQL port | `3306` |
| `MYSQL_USER` | MySQL username | `your_db_user` |
| `MYSQL_PASSWORD` | MySQL password | `your_db_password` |
| `MYSQL_DATABASE` | MySQL database name | `defaultdb` |
| `PGSQL_HOST` | PostgreSQL host when `DATABASE_TYPE=postgresql` | `localhost` |
| `PGSQL_PORT` | PostgreSQL port when `DATABASE_TYPE=postgresql` | `5432` |
| `PGSQL_USER` | PostgreSQL username when `DATABASE_TYPE=postgresql` | `gemini_balance` |
| `PGSQL_PASSWORD` | PostgreSQL password when `DATABASE_TYPE=postgresql` | `change_me` |
| `PGSQL_DATABASE` | PostgreSQL database name when `DATABASE_TYPE=postgresql` | `gemini_balance` |
| `PGSQL_SSL_MODE` | PostgreSQL SSL mode | empty or `disable` |
| **API** | | |
| `API_KEYS` | **Required**, list of Gemini API keys | `[]` |
| `ALLOWED_TOKENS` | **Required**, list of access tokens | `[]` |
| `AUTH_TOKEN` | Super admin token, defaults to the first of `ALLOWED_TOKENS` | `sk-123456` |
| `ADMIN_SESSION_EXPIRE` | Admin session expiration time in seconds (5 minutes to 24 hours) | `3600` |
| `ADMIN_COOKIE_SECURE` | Force the admin cookie `Secure` flag; defaults to the request scheme | auto |
| `CORS_ALLOW_ORIGINS` | Exact browser origins allowed to call the API | `[]` |
| `TEST_MODEL` | Model for testing key validity | `gemini-2.5-flash-lite` |
| `IMAGE_MODELS` | Models supporting image generation | `["gemini-2.0-flash-exp", "gemini-2.5-flash-image-preview"]` |
| `SEARCH_MODELS` | Models supporting web search | `["gemini-2.5-flash","gemini-2.5-pro"]` |
| `FILTERED_MODELS` | Disabled models | `[]` |
| `HIDDEN_MODELS` | Models hidden from lists and request validation; editable in the admin panel | `[]` |
| `FREE_TIER_MODEL_FILTER_ENABLED` | Legacy free-tier allowlist switch, commented out in the example config | `false` |
| `FREE_TIER_MODELS` | Legacy free-tier allowlist, commented out in the example config | retained for compatibility |
| `TOOLS_CODE_EXECUTION_ENABLED` | Enable code execution tool | `false` |
| `SHOW_SEARCH_LINK` | Display search result links in response | `true` |
| `SHOW_THINKING_PROCESS` | Display model's thinking process | `true` |
| `THINKING_MODELS` | Models supporting thinking process | `[]` |
| `THINKING_BUDGET_MAP` | Budget map for thinking function (model:budget) | `{}` |
| `MODEL_ALIASES` | Alias-to-model mapping, for example `{"fast":"gemini-2.5-flash"}` | `{}` |
| `URL_NORMALIZATION_ENABLED` | Enable smart URL routing | `false` |
| `URL_CONTEXT_ENABLED` | Enable URL context understanding | `false` |
| `URL_CONTEXT_MODELS` | Models supporting URL context | `[]` |
| `BASE_URL` | Gemini API base URL | `https://generativelanguage.googleapis.com/v1beta` |
| `MAX_FAILURES` | Max failures allowed per key | `3` |
| `MAX_RETRIES` | Max retries for failed API requests | `3` |
| `KEY_COOLDOWN_SECONDS` | Cooldown after a rate-limit response | `60` |
| `KEY_SERVER_ERROR_COOLDOWN_SECONDS` | Cooldown after a network error or upstream `5xx` | `5` |
| `KEY_ROUTING_STRATEGY` | `load_balance`, `weighted`, or `single_key_exhausted` | `load_balance` |
| `API_KEY_WEIGHTS` | Per-key weights for `weighted` routing; missing keys default to `1` | `{}` |
| `CHECK_INTERVAL_HOURS` | Interval (hours) to re-check disabled keys | `1` |
| `TIMEZONE` | Application timezone | `Asia/Shanghai` |
| `TIME_OUT` | Request timeout (seconds) | `300` |
| `PROXIES` | List of proxy servers | `[]` |
| **Logging & Security** | | |
| `LOG_LEVEL` | Log level: `DEBUG`, `INFO`, `WARNING`, `ERROR` | `INFO` |
| `ERROR_LOG_RECORD_REQUEST_BODY` | Record request body in error logs (may contain sensitive information) | `false` |
| `AUTO_DELETE_ERROR_LOGS_ENABLED` | Auto-delete error logs | `true` |
| `AUTO_DELETE_ERROR_LOGS_DAYS` | Error log retention period (days) | `7` |
| `AUTO_DELETE_REQUEST_LOGS_ENABLED`| Auto-delete request logs | `false` |
| `AUTO_DELETE_REQUEST_LOGS_DAYS` | Request log retention period (days) | `30` |
| `SAFETY_SETTINGS` | Content safety thresholds (JSON string) | `[{"category": "HARM_CATEGORY_HARASSMENT", "threshold": "OFF"}, ...]` |
| **Files API** | | |
| `FILES_CLEANUP_ENABLED` | Enable automatic cleanup of expired files | `true` |
| `FILES_CLEANUP_INTERVAL_HOURS` | File cleanup interval in hours, from `1` to `168` | `1` |
| `FILES_USER_ISOLATION_ENABLED` | Isolate files by the caller token | `true` |
| **TTS** | | |
| `TTS_MODEL` | TTS model name | `gemini-2.5-flash-preview-tts` |
| `TTS_VOICE_NAME` | TTS voice name | `Zephyr` |
| `TTS_SPEED` | TTS speed | `normal` |
| **Image Generation** | | |
| `PAID_KEY` | Paid API Key for advanced features | `your-paid-api-key` |
| `CREATE_IMAGE_MODEL` | Image generation model | `imagen-3.0-generate-002` |
| `UPLOAD_PROVIDER` | Image upload provider: `smms`, `picgo`, `cloudflare_imgbed`, `aliyun_oss` | `smms` |
| `OSS_ENDPOINT` | Aliyun OSS public endpoint | `oss-cn-shanghai.aliyuncs.com` |
| `OSS_ACCESS_KEY` | Aliyun AccessKey ID | `LTAI5txxxxxxxxxxxxxxxx` |
| `OSS_ACCESS_KEY_SECRET` | Aliyun AccessKey Secret | `yXxxxxxxxxxxxxxxxxxxxxx` |
| `OSS_BUCKET_NAME` | Aliyun OSS bucket name | `your-bucket-name` |
| `OSS_REGION` | Aliyun OSS region | `cn-shanghai` |
| `SMMS_SECRET_TOKEN` | SM.MS API Token | `your-smms-token` |
| `PICGO_API_KEY` | PicoGo API Key | `your-picogo-apikey` |
| `PICGO_API_URL` | PicoGo API Server URL | `https://www.picgo.net/api/1/upload` |
| `CLOUDFLARE_IMGBED_URL` | CloudFlare ImgBed upload URL | `https://xxxxxxx.pages.dev/upload` |
| `CLOUDFLARE_IMGBED_AUTH_CODE`| CloudFlare ImgBed auth key | `your-cloudflare-imgber-auth-code` |
| `CLOUDFLARE_IMGBED_UPLOAD_FOLDER`| CloudFlare ImgBed upload folder | `""` |
| **Stream Optimizer** | | |
| `STREAM_OPTIMIZER_ENABLED` | Enable stream output optimization | `false` |
| `STREAM_MIN_DELAY` | Minimum stream output delay | `0.016` |
| `STREAM_MAX_DELAY` | Maximum stream output delay | `0.024` |
| `STREAM_SHORT_TEXT_THRESHOLD`| Short text threshold | `10` |
| `STREAM_LONG_TEXT_THRESHOLD` | Long text threshold | `50` |
| `STREAM_CHUNK_SIZE` | Stream output chunk size | `5` |
| **Fake Stream** | | |
| `FAKE_STREAM_ENABLED` | Enable fake streaming | `false` |
| `FAKE_STREAM_EMPTY_DATA_INTERVAL_SECONDS` | Heartbeat interval for fake streaming (seconds) | `5` |

</details>

`single_key_exhausted` cannot read the real remaining quota because the Gemini
model-list API does not expose it. The manager switches keys only after an
upstream quota/rate-limit response, cooldown, authentication failure, or
repeated request failure.

---

## 🤝 Contributing

Pull Requests or Issues are welcome.

[![Contributors](https://contrib.rocks/image?repo=snailyp/gemini-balance)](https://github.com/snailyp/gemini-balance/graphs/contributors)

## ⭐ Star History

[![Star History Chart](https://api.star-history.com/svg?repos=GlowsSama/gemini-balance&type=Date)](https://star-history.com/#GlowsSama/gemini-balance&Date)

## 🎉 Special Thanks

*   [PicGo](https://www.picgo.net/)
*   [SM.MS](https://smms.app/)
*   [CloudFlare-ImgBed](https://github.com/MarSeventh/CloudFlare-ImgBed)

## 🙏 Our Supporters

A special shout-out to [DigitalOcean](https://m.do.co/c/b249dd7f3b4c) for providing the rock-solid and dependable cloud infrastructure that keeps this project humming!

<a href="https://m.do.co/c/b249dd7f3b4c">
  <img src="files/dataocean.svg" alt="DigitalOcean Logo" width="200"/>
</a>

CDN acceleration and security protection for this project are sponsored by [Tencent EdgeOne](https://edgeone.ai/?from=github).

<a href="https://edgeone.ai/?from=github">
  <img src="https://edgeone.ai/media/34fe3a45-492d-4ea4-ae5d-ea1087ca7b4b.png" alt="EdgeOne Logo" width="200"/>
</a>

## 💖 Friendly Projects

*   **[OneLine](https://github.com/chengtx809/OneLine)** by [chengtx809](https://github.com/chengtx809) - AI-driven hot event timeline generation tool.

## 🎁 Project Support

This support link belongs to the original author. The maintenance fork does not
collect donations: [Afdian](https://afdian.com/a/snaily).

## License

This project is licensed under the [CC BY-NC 4.0](LICENSE) (Attribution-NonCommercial) license.
