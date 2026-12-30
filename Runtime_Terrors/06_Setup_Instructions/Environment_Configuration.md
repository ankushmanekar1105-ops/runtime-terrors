# Environment Configuration

**Sanitized template:** `06_Setup_Instructions/.env.example` (never commit real secrets).

| Variable | Purpose | Required? | Safe Example | Service |
|---|---|---|---|---|
| `DATABASE_URL` | Primary Postgres/SQLite connection string | Yes | `postgresql+psycopg://USER:PASS@HOST/neondb?sslmode=require` | Neon Postgres / SQLite |
| `DATA_DIR` | Directory containing CSV seed files | Yes | `../Database/seeds` (submission) or `../data` (repo root) | Seeding |
| `JWT_SECRET_KEY` | Signing secret for Bearer JWT tokens | Yes | `<48-byte random string>` | Auth |
| `AUTH_PEPPER` | Server-side bcrypt pepper | Yes | `<random string>` | Auth |
| `BCRYPT_ROUNDS` | bcrypt work factor | Optional | `12` | Auth |
| `GEMINI_API_KEY` | Google Gemini API key (drafting, voice, vision) | Optional (fallback built-in) | `PASTE_YOUR_KEY` | Google AI Studio |
| `GEMINI_MODEL` | Gemini model ID | Optional | `gemini-3.5-flash-lite` | Google AI Studio |
| `GROQ_API_KEY` | Backup speech-to-text API key | Optional | `your_groq_key` | Groq Cloud |
| `LANGFUSE_PUBLIC_KEY` / `SECRET_KEY` / `HOST` | LLM observability tracing | Optional | `https://cloud.langfuse.com` | Langfuse |
| `AWS_ENDPOINT_URL_S3` / `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` / `AWS_REGION` / `STORAGE_BUCKET` | Persistent S3-compatible object storage | Recommended (prod) | `https://<branch>.storage...` | Neon Object Storage |
| `CONFLICT_CONFIDENCE_THRESHOLD` | AI confidence cutoff routing to Global Supervisor | Optional | `0.60` | Routing |
| `EVIDENCE_ENABLE_AI` | Enable live Gemini Vision in E4 verification | Optional | `true` (`false` for offline benchmark) | E4 Verifier |
| `HF_DEMO_RESET` | Allow Policy Admin isolated reset to V1 | Optional | `0` (set `1` only for demo) | E1 Policy |
| `CORS_ORIGINS` | Allowed frontend origins | Optional | `*` | FastAPI CORS |
