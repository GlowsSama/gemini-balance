# Gemini Balance - 维护分支

[Read this document in English](README.md)

<p align="center">
  <a href="https://www.python.org/"><img src="https://img.shields.io/badge/Python-3.12-blue.svg" alt="Python"></a>
  <a href="https://fastapi.tiangolo.com/"><img src="https://img.shields.io/badge/FastAPI-0.162-green.svg" alt="FastAPI"></a>
  <a href="https://www.uvicorn.org/"><img src="https://img.shields.io/badge/Uvicorn-running-purple.svg" alt="Uvicorn"></a>
  <a href="https://github.com/GlowsSama/gemini-balance/releases"><img src="https://img.shields.io/github/v/release/GlowsSama/gemini-balance" alt="Latest release"></a>
</p>

> **维护分支说明**：本仓库基于
> [snailyp/gemini-balance](https://github.com/snailyp/gemini-balance) 继续维护，
> 不是原作者仓库。`3.0.7` 主要更新 WebUI 数据库切换与迁移、PostgreSQL
> 可选部署、模型可见性管理、Gemini 兼容性、管理接口鉴权和重试策略。
>
> **许可证**：项目继续采用 [CC BY-NC 4.0](LICENSE) 协议。禁止商业使用、
> 商业倒卖、付费 API 托管及其他直接或间接盈利行为。分发或修改时必须保留
> 对原作者的署名。上游已停更，本分支不代表原作者背书。

---

## 📖 项目简介

**Gemini Balance** 是一个基于 FastAPI 的 Gemini API 代理和负载均衡服务，
支持多 Key 轮询、OpenAI 兼容接口和带认证的管理后台。

本维护分支重点修复请求格式向前兼容、Gemini 原生响应透传、安全轮换和无需
外部数据库的默认部署。升级前请阅读 [CHANGELOG.md](CHANGELOG.md) 和
[SECURITY.md](SECURITY.md)。

<details>
<summary>📂 查看项目结构</summary>

```plaintext
app/
├── config/       # 配置管理
├── core/         # 核心应用逻辑 (FastAPI 实例创建, 中间件等)
├── database/     # 数据库模型和连接
├── domain/       # 业务领域对象
├── exception/    # 自定义异常
├── handler/      # 请求处理器
├── log/          # 日志配置
├── main.py       # 应用入口
├── middleware/   # FastAPI 中间件
├── router/       # API 路由 (Gemini, OpenAI, 状态页等)
├── scheduler/    # 定时任务 (如 Key 状态检查)
├── service/      # 业务逻辑服务 (聊天, Key 管理, 统计等)
├── static/       # 静态文件 (CSS, JS)
├── templates/    # HTML 模板 (如 Key 状态页)
└── utils/        # 工具函数
```
</details>

---

## ✨ 功能亮点

*   **多 Key 路由策略**: 支持顺序负载均衡、按 Key 权重平滑分配，以及单 Key 用尽、限流或冷却后才切换的固定模式。
*   **管理接口鉴权**: 配置、Key 管理、定时任务、统计和错误日志接口统一要求 `AUTH_TOKEN`。
*   **Gemini 兼容性**: 上游请求改用 `x-goog-api-key`，允许未知字段透传，并保留 Gemini 原生 JSON/SSE 响应。
*   **Responses API**: 提供 `/v1/responses` 和 `/openai/v1/responses` 兼容接口，支持文本、函数调用、结构化 JSON 和 SSE 流式事件。
*   **模型可见性面板**: 管理后台支持搜索、逐项勾选和批量显示/隐藏模型；隐藏后不会出现在下发列表，也不能被请求。
*   **可选 PostgreSQL**: 默认仍使用 SQLite；管理后台可选择 PostgreSQL 或 MySQL，并可在空目标库上复制当前数据后重启切换。
*   **安全重试**: 支持 `Retry-After`，对 `429`、`5xx` 和网络错误使用临时冷却；流式响应开始后不会切换 Key 重放。
*   **模型别名**: 支持 `MODEL_ALIASES`，并可组合 `-search`、`-image`、`-non-thinking` 后缀，例如 `fast-search-image-non-thinking`。
*   **可视化配置即时生效**: 通过管理后台修改配置后，无需重启服务即可生效。
    ![配置面板](files/image4.png)
*   **双协议 API 兼容**: 同时支持 Gemini 和 OpenAI 格式的 CHAT API 请求转发。
    *   OpenAI Base URL: `http://localhost:8000(/hf)/v1`
    *   Gemini Base URL: `http://localhost:8000(/gemini)/v1beta`
*   **图文对话与修图**: 通过 `IMAGE_MODELS` 配置支持图文对话和修图功能的模型，调用时使用 `配置模型-image` 模型名。
    ![对话生图](files/image6.png)
    ![修改图片](files/image7.png)
*   **联网搜索**: 通过 `SEARCH_MODELS` 配置支持联网搜索的模型，调用时使用 `配置模型-search` 模型名。
    ![联网搜索](files/image8.png)
*   **Key 状态监控**: 提供 `/keys_status` 页面（需要认证），实时查看各 Key 的状态和使用情况。
    ![监控面板](files/image.png)
*   **详细日志记录**: 提供详细的错误日志，方便排查问题。
    ![调用详情](files/image1.png)
    ![日志列表](files/image2.png)
    ![日志详情](files/image3.png)
*   **灵活的密钥添加**: 支持通过正则表达式 `gemini_key` 批量添加密钥，并自动去重。
    ![添加密钥](files/image5.png)
*   **失败重试与自动禁用**: 自动处理 API 请求失败，进行重试 (`MAX_RETRIES`)，并在 Key 失效次数过多时自动禁用 (`MAX_FAILURES`)，定时检查恢复 (`CHECK_INTERVAL_HOURS`)。
*   **全面的 API 兼容**:
    *   **Embeddings 接口**: 完美适配 OpenAI 格式的 `embeddings` 接口。
    *   **画图接口**: 将 `imagen-3.0-generate-002` 模型接口改造为 OpenAI 画图接口格式。
*   **模型列表自动维护**: 自动获取并同步 Gemini 和 OpenAI 的最新模型列表，兼容 New API。
*   **代理支持**: 支持配置 HTTP/SOCKS5 代理 (`PROXIES`)，方便在特殊网络环境下使用。
*   **Docker 支持**: 提供 AMD 和 ARM 架构的 Docker 镜像，方便快速部署。
    *   镜像地址: `ghcr.io/glowssama/gemini-balance:latest`
    *   滚动开发镜像: `ghcr.io/glowssama/gemini-balance:dev`

---

## 🚀 快速开始

### 方式一：使用 Docker Compose (推荐)

这是最推荐的部署方式，默认使用 SQLite，不需要额外启动数据库。

1.  **下载 `docker-compose.yml`**:
    从项目仓库获取 `docker-compose.yml` 文件。
2.  **准备 `.env` 文件**:
    从 `.env.example` 复制一份并重命名为 `.env`。至少设置 `API_KEYS`、
    `ALLOWED_TOKENS` 和强随机 `AUTH_TOKEN`。默认
    `DATABASE_TYPE=sqlite`，无需配置 MySQL。
3.  **启动服务**:
    在 `docker-compose.yml` 和 `.env` 文件所在的目录下，运行以下命令：
    ```bash
    docker-compose up -d
    ```
    该命令会以后台模式启动 `gemini-balance`，SQLite 数据保存在命名卷中。

    可选启用 PostgreSQL：
    ```bash
    docker compose -f docker-compose.yml -f docker-compose.postgres.yml up -d
    ```
    使用前在 `.env` 中设置 `PGSQL_USER`、`PGSQL_PASSWORD` 和
    `PGSQL_DATABASE`。PostgreSQL 数据保存在独立命名卷中。

### 在 WebUI 中切换数据库

默认使用 SQLite，不需要 MySQL 或 PostgreSQL 服务即可启动。进入管理后台的
“数据库连接与迁移”面板后，可以测试连接、保存启动配置，或把当前数据库的
表数据复制到空目标库。

迁移现有数据时，请按以下顺序操作：

1. 先备份当前数据库和 `/app/data`。
2. 保持当前应用和现有 MySQL 运行，先启动一个空的 PostgreSQL 服务。
3. 在管理后台填写 PostgreSQL 地址、端口、用户、密码和数据库名，先点击
   “测试连接”。
4. 点击“迁移现有数据并切换”。目标库必须是空库，接口不会覆盖已有表。
5. 看到迁移成功后重启 `gemini-balance` 容器；启动配置保存在
   `data/database.json`，WebUI 保存的选择优先于 `.env`。
6. 验证设置、模型、日志和文件记录都正常后，再停止 MySQL。

容器必须持久化 `/app/data`，例如：

```yaml
volumes:
  - /mnt/user/Docker/gemini-balance/data:/app/data
```

如果没有挂载 `/app/data`，SQLite 文件和 `data/database.json` 会在容器重建时
丢失。恢复环境变量配置时，可在同一个面板点击“恢复环境配置”，然后重启容器。
`data/database.json` 包含数据库密码，文件权限为 `0600`，不要提交到 Git。

容器内应用以 UID `10001` 运行。使用宿主机目录挂载 `/app/data` 时，需要确保
该目录对 UID `10001` 可写。Unraid 等环境可执行：

```bash
mkdir -p /mnt/user/Docker/gemini-balance/data
chown -R 10001:10001 /mnt/user/Docker/gemini-balance/data
chmod 700 /mnt/user/Docker/gemini-balance/data
```

### 方式二：使用 Docker 命令

1.  **拉取镜像**:
    ```bash
    docker pull ghcr.io/glowssama/gemini-balance:latest
    ```
    如果需要不修改标签直接拉取 `main` 的最新开发镜像，请使用 `:dev`：
    ```bash
    docker pull ghcr.io/glowssama/gemini-balance:dev
    ```
    推送 `main` 只更新 `:dev`；版本标签发布对应版本镜像，`:latest`
    仅在手动运行工作流并明确选择更新时才会变化。
2.  **准备 `.env` 文件**:
    从 `.env.example` 复制一份并重命名为 `.env`，然后根据需求修改配置。
3.  **运行容器**:
    ```bash
    docker run -d -p 8000:8000 --name gemini-balance \
    -v gemini-balance-data:/app/data \
    --env-file .env \
    ghcr.io/glowssama/gemini-balance:latest
    ```
    *   `-d`: 后台运行。
    *   `-p 8000:8000`: 将容器的 8000 端口映射到主机。
    *   `-v gemini-balance-data:/app/data`: 使用命名卷持久化 SQLite 数据。
    *   `--env-file .env`: 加载环境变量配置文件。

### 方式三：本地运行 (适用于开发)

1.  **克隆仓库并安装依赖**:
    ```bash
    git clone https://github.com/GlowsSama/gemini-balance.git
    cd gemini-balance
    pip install -r requirements.txt
    ```
2.  **配置环境变量**:
    从 `.env.example` 复制一份并重命名为 `.env`，然后根据需求修改配置。
3.  **启动应用**:
    ```bash
    uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
    ```
    应用启动后，访问 `http://localhost:8000`。

---

## ⚙️ API 端点

### Gemini API 格式 (`/gemini/v1beta`)

此端点将请求直接转发到官方 Gemini API 格式的端点，不包含高级功能。

*   `GET /models`: 列出可用的 Gemini 模型。
*   `POST /models/{model_name}:generateContent`: 生成内容。
*   `POST /models/{model_name}:streamGenerateContent`: 流式生成内容。

### OpenAI API 格式

#### 高级 OpenAI 兼容格式（HF 风格）

这些路由使用完整兼容适配层，支持工具调用、流式适配、模型可见性和假流式输出。

*   `GET /hf/v1/models`: 列出模型。
*   `POST /hf/v1/chat/completions`: 聊天补全。
*   `POST /hf/v1/embeddings`: 创建文本嵌入。
*   `POST /hf/v1/images/generations`: 生成图像。

#### 标准 OpenAI 兼容格式

`/v1/chat/completions` 使用完整 OpenAI Chat 适配，支持工具、流式、模型别名和
模型可见性过滤。

*   `POST /v1/chat/completions`: OpenAI Chat 聊天补全适配接口。

`/openai` 路由执行直接兼容转发，不额外经过高级 Chat 适配层。

*   `GET /openai/v1/models`: 列出模型。
*   `POST /openai/v1/chat/completions`: 直接 OpenAI 兼容转发。
*   `POST /openai/v1/embeddings`: 创建文本嵌入。
*   `POST /openai/v1/images/generations`: 生成图像。
*   `POST /responses`: 部分 Codex 兼容客户端使用的 Responses API 短路径。
*   `POST /v1/responses`: OpenAI Responses API 兼容适配。
*   `POST /openai/v1/responses`: 带前缀路由的 Responses API 适配。

Responses API 当前是无状态实现。`previous_response_id` 会返回 HTTP 400；
请在 `input` 中发送完整对话历史。

---

<details>
<summary>📋 查看完整配置项列表</summary>

| 配置项 | 说明 | 默认值 |
| :--- | :--- | :--- |
| **数据库配置** | | |
| `DATABASE_TYPE` | 数据库类型: `sqlite`、`mysql` 或 `postgresql` | `sqlite` |
| `SQLITE_DATABASE` | 当使用 `sqlite` 时必填，`data/` 下的相对文件名 | `default_db` |
| `MYSQL_HOST` | 当使用 `mysql` 时必填，MySQL 数据库主机地址 | `localhost` |
| `MYSQL_SOCKET` | 可选，MySQL 数据库 socket 地址 | `/var/run/mysqld/mysqld.sock` |
| `MYSQL_PORT` | 当使用 `mysql` 时必填，MySQL 数据库端口 | `3306` |
| `MYSQL_USER` | 当使用 `mysql` 时必填，MySQL 数据库用户名 | `your_db_user` |
| `MYSQL_PASSWORD` | 当使用 `mysql` 时必填，MySQL 数据库密码 | `your_db_password` |
| `MYSQL_DATABASE` | 当使用 `mysql` 时必填，MySQL 数据库名称 | `defaultdb` |
| `PGSQL_HOST` | 当使用 `postgresql` 时必填，PostgreSQL 主机地址 | `localhost` |
| `PGSQL_PORT` | 当使用 `postgresql` 时必填，PostgreSQL 端口 | `5432` |
| `PGSQL_USER` | 当使用 `postgresql` 时必填，PostgreSQL 用户名 | `gemini_balance` |
| `PGSQL_PASSWORD` | 当使用 `postgresql` 时必填，PostgreSQL 密码 | `change_me` |
| `PGSQL_DATABASE` | 当使用 `postgresql` 时必填，PostgreSQL 数据库名 | `gemini_balance` |
| `PGSQL_SSL_MODE` | PostgreSQL SSL 模式 | 空或 `disable` |
| **API 相关配置** | | |
| `API_KEYS` | **必填**, Gemini API 密钥列表，用于负载均衡 | `[]` |
| `ALLOWED_TOKENS` | **必填**, 允许访问的 Token 列表 | `[]` |
| `AUTH_TOKEN` | 超级管理员 Token，不填则使用 `ALLOWED_TOKENS` 的第一个 | `sk-123456` |
| `ADMIN_SESSION_EXPIRE` | 管理后台 Cookie 有效期（秒），范围 5 分钟到 24 小时 | `3600` |
| `ADMIN_COOKIE_SECURE` | 强制管理 Cookie 使用 `Secure`；默认根据请求协议判断 | 自动 |
| `CORS_ALLOW_ORIGINS` | 允许跨域访问 API 的精确来源列表 | `[]` |
| `TEST_MODEL` | 用于测试密钥可用性的模型 | `gemini-2.5-flash-lite` |
| `IMAGE_MODELS` | 支持绘图功能的模型列表 | `["gemini-2.0-flash-exp", "gemini-2.5-flash-image-preview"]` |
| `SEARCH_MODELS` | 支持搜索功能的模型列表 | `["gemini-2.5-flash","gemini-2.5-pro"]` |
| `FILTERED_MODELS` | 被禁用的模型列表 | `[]` |
| `HIDDEN_MODELS` | 从模型列表和请求中隐藏的模型，可在管理后台维护 | `[]` |
| `FREE_TIER_MODEL_FILTER_ENABLED` | 旧版免费层白名单开关，示例配置中已注释 | `false` |
| `FREE_TIER_MODELS` | 旧版免费层白名单，示例配置中已注释 | 兼容保留 |
| `TOOLS_CODE_EXECUTION_ENABLED` | 是否启用代码执行工具 | `false` |
| `SHOW_SEARCH_LINK` | 是否在响应中显示搜索结果链接 | `true` |
| `SHOW_THINKING_PROCESS` | 是否显示模型思考过程 | `true` |
| `THINKING_MODELS` | 支持思考功能的模型列表 | `[]` |
| `THINKING_BUDGET_MAP` | 思考功能预算映射 (模型名:预算值) | `{}` |
| `MODEL_ALIASES` | 模型别名映射，例如 `{"fast":"gemini-2.5-flash"}` | `{}` |
| `URL_NORMALIZATION_ENABLED` | 是否启用智能路由映射功能 | `false` |
| `URL_CONTEXT_ENABLED` | 是否启用URL上下文理解功能 | `false` |
| `URL_CONTEXT_MODELS` | 支持URL上下文理解功能的模型列表 | `[]` |
| `BASE_URL` | Gemini API 基础 URL | `https://generativelanguage.googleapis.com/v1beta` |
| `MAX_FAILURES` | 单个 Key 允许的最大失败次数 | `3` |
| `MAX_RETRIES` | API 请求失败时的最大重试次数 | `3` |
| `KEY_COOLDOWN_SECONDS` | 触发限流后的 Key 冷却时间（秒） | `60` |
| `KEY_SERVER_ERROR_COOLDOWN_SECONDS` | 网络错误或上游 `5xx` 后的短冷却时间（秒） | `5` |
| `KEY_ROUTING_STRATEGY` | Key 路由策略：`load_balance`、`weighted`、`single_key_exhausted` | `load_balance` |
| `API_KEY_WEIGHTS` | 加权平均策略的 Key 权重映射，未配置的 Key 默认权重为 `1` | `{}` |
| `CHECK_INTERVAL_HOURS` | 禁用 Key 恢复检查间隔 (小时) | `1` |
| `TIMEZONE` | 应用程序使用的时区 | `Asia/Shanghai` |
| `TIME_OUT` | 请求超时时间 (秒) | `300` |
| `PROXIES` | 代理服务器列表 (例如 `http://user:pass@host:port`) | `[]` |
| **日志与安全** | | |
| `LOG_LEVEL` | 日志级别: `DEBUG`, `INFO`, `WARNING`, `ERROR` | `INFO` |
| `ERROR_LOG_RECORD_REQUEST_BODY` | 是否记录错误日志的请求体（可能包含敏感信息） | `false` |
| `AUTO_DELETE_ERROR_LOGS_ENABLED` | 是否自动删除错误日志 | `true` |
| `AUTO_DELETE_ERROR_LOGS_DAYS` | 错误日志保留天数 | `7` |
| `AUTO_DELETE_REQUEST_LOGS_ENABLED`| 是否自动删除请求日志 | `false` |
| `AUTO_DELETE_REQUEST_LOGS_DAYS` | 请求日志保留天数 | `30` |
| `SAFETY_SETTINGS` | 内容安全阈值 (JSON 字符串) | `[{"category": "HARM_CATEGORY_HARASSMENT", "threshold": "OFF"}, ...]` |
| **Files API** | | |
| `FILES_CLEANUP_ENABLED` | 是否启用过期文件自动清理 | `true` |
| `FILES_CLEANUP_INTERVAL_HOURS` | 文件清理间隔（小时），范围 `1-168` | `1` |
| `FILES_USER_ISOLATION_ENABLED` | 是否按调用方 Token 隔离文件 | `true` |
| **TTS 相关** | | |
| `TTS_MODEL` | TTS 模型名称 | `gemini-2.5-flash-preview-tts` |
| `TTS_VOICE_NAME` | TTS 语音名称 | `Zephyr` |
| `TTS_SPEED` | TTS 语速 | `normal` |
| **图像生成相关** | | |
| `PAID_KEY` | 付费版API Key，用于图片生成等高级功能 | `your-paid-api-key` |
| `CREATE_IMAGE_MODEL` | 图片生成模型 | `imagen-3.0-generate-002` |
| `UPLOAD_PROVIDER` | 图片上传提供商: `smms`, `picgo`, `cloudflare_imgbed`, `aliyun_oss` | `smms` |
| `OSS_ENDPOINT` | 阿里云 OSS 公网 Endpoint | `oss-cn-shanghai.aliyuncs.com` |
| `OSS_ACCESS_KEY` | 阿里云 AccessKey ID | `LTAI5txxxxxxxxxxxxxxxx` |
| `OSS_ACCESS_KEY_SECRET` | 阿里云 AccessKey Secret | `yXxxxxxxxxxxxxxxxxxxxxx` |
| `OSS_BUCKET_NAME` | 阿里云 OSS Bucket 名称 | `your-bucket-name` |
| `OSS_REGION` | 阿里云 OSS 区域 Region | `cn-shanghai` |
| `SMMS_SECRET_TOKEN` | SM.MS图床的API Token | `your-smms-token` |
| `PICGO_API_KEY` | [PicoGo](https://www.picgo.net/)图床的API Key | `your-picogo-apikey` |
| `PICGO_API_URL` | [PicoGo](https://www.picgo.net/)图床的API服务器地址 | `https://www.picgo.net/api/1/upload` |
| `CLOUDFLARE_IMGBED_URL` | [CloudFlare](https://github.com/MarSeventh/CloudFlare-ImgBed) 图床上传地址 | `https://xxxxxxx.pages.dev/upload` |
| `CLOUDFLARE_IMGBED_AUTH_CODE`| CloudFlare图床的鉴权key | `your-cloudflare-imgber-auth-code` |
| `CLOUDFLARE_IMGBED_UPLOAD_FOLDER`| CloudFlare图床的上传文件夹路径 | `""` |
| **流式优化器相关** | | |
| `STREAM_OPTIMIZER_ENABLED` | 是否启用流式输出优化 | `false` |
| `STREAM_MIN_DELAY` | 流式输出最小延迟 | `0.016` |
| `STREAM_MAX_DELAY` | 流式输出最大延迟 | `0.024` |
| `STREAM_SHORT_TEXT_THRESHOLD`| 短文本阈值 | `10` |
| `STREAM_LONG_TEXT_THRESHOLD` | 长文本阈值 | `50` |
| `STREAM_CHUNK_SIZE` | 流式输出块大小 | `5` |
| **伪流式 (Fake Stream) 相关** | | |
| `FAKE_STREAM_ENABLED` | 是否启用伪流式传输 | `false` |
| `FAKE_STREAM_EMPTY_DATA_INTERVAL_SECONDS` | 伪流式传输时发送心跳空数据的间隔秒数 | `5` |

</details>

`single_key_exhausted` 无法预知 Gemini 账户的真实剩余额度，因为模型列表接口不返回配额信息。该模式只会在上游返回限流/额度耗尽、Key 进入冷却、认证失败或连续请求失败后切换。

---

## 🤝 贡献

欢迎通过提交 Pull Request 或 Issue 来为项目做出贡献。

[![Contributors](https://contrib.rocks/image?repo=GlowsSama/gemini-balance)](https://github.com/GlowsSama/gemini-balance/graphs/contributors)

## ⭐ Star History

[![Star History Chart](https://api.star-history.com/svg?repos=GlowsSama/gemini-balance&type=Date)](https://star-history.com/#GlowsSama/gemini-balance&Date)

## 🎉 特别鸣谢

*   [PicGo](https://www.picgo.net/)
*   [SM.MS](https://smms.app/)
*   [CloudFlare-ImgBed](https://github.com/MarSeventh/CloudFlare-ImgBed)

## 💖 友情项目

*   **[OneLine](https://github.com/chengtx809/OneLine)** by [chengtx809](https://github.com/chengtx809) - AI 驱动的热点事件时间轴生成工具。

## 🎁 项目支持

该赞助链接属于原作者。本维护分支不收取赞助，也不会代表原作者接受商业授权：
[爱发电](https://afdian.com/a/snaily)。

## 许可证

本项目采用 [CC BY-NC 4.0](LICENSE)（署名-非商业性使用）协议。


## 赞助商

特别感谢 [DigitalOcean](https://m.do.co/c/b249dd7f3b4c) 为本项目提供稳定可靠的云基础设施支持。

<a href="https://m.do.co/c/b249dd7f3b4c">
  <img src="files/dataocean.svg" alt="DigitalOcean Logo" width="200"/>
</a>

本项目的 CDN 加速和安全防护由 [Tencent EdgeOne](https://edgeone.ai/?from=github) 赞助。

<a href="https://edgeone.ai/?from=github">
  <img src="https://edgeone.ai/media/34fe3a45-492d-4ea4-ae5d-ea1087ca7b4b.png" alt="EdgeOne Logo" width="200"/>
</a>
