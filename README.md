# Boston Smart Accident Risk and Rerouting — AWS Deployment

Uses historical Boston crash data (MassDOT 2015–2024), live weather, and live Google Maps traffic to estimate accident risk on a driving route and recommend safer alternatives.

**Team:** Mohammed Mubashir Uddin Faraz, Sandhia Maheshwari, Himabindu Tummala, Kamal Dalal

> This repository is the **AWS deployment variant** of the project, submitted for CS4. The canonical GCP production deployment lives at [machackgo/boston-smart-accident-risk-rerouting](https://github.com/machackgo/boston-smart-accident-risk-rerouting).

---

## Live AWS Deployment

| Link | URL |
|---|---|
| **Public software app** | http://boston-smart-alb-384825684.us-east-1.elb.amazonaws.com/ |
| **API / Swagger docs** | http://boston-smart-alb-384825684.us-east-1.elb.amazonaws.com/docs |

Both URLs are served through an AWS Application Load Balancer with a permanent DNS name — they remain stable across container restarts and redeployments.

---

## What the Software Does

A user enters an origin and destination in Boston. The system:

1. Calls the Google Maps Routes API to fetch the default route and all available alternatives
2. Samples 12 evenly-spaced points along each route's polyline
3. Fetches current weather at the route midpoint from OpenWeather
4. Builds a 36-feature row per sample point (time-of-day, weather, spatial crash history, speed)
5. Runs a LightGBM v4 classifier to predict risk class (Low / Medium / High) at each point
6. Scores every route by a safety formula weighted on high-risk and medium-risk segments
7. Returns the recommended route, per-segment risk breakdown, hotspot locations with street names, and class probabilities

The frontend renders each route on a Google Map with color-coded risk segments (green / yellow / red) and lets the user switch between route alternatives.

---

## AWS Architecture

```
Internet
   │
   ▼
Application Load Balancer  (boston-smart-alb, us-east-1)
   │  HTTP :80 → Target Group (IP type, health check: GET /openapi.json)
   ▼
ECS Fargate Task  (boston-smart-app:3, 0.5 vCPU / 1 GB RAM)
   │  Port 8080 — FastAPI + Uvicorn
   │
   ├── ECR  (885446903862.dkr.ecr.us-east-1.amazonaws.com/boston-smart-app:latest)
   ├── CloudWatch Logs  (/ecs/boston-smart-app)
   └── IAM Execution Role  (ecsTaskExecutionRole-BostonApp)
```

### AWS Services Used

| Service | Role |
|---|---|
| **ECS Fargate** | Serverless container runtime — no EC2 instances to manage |
| **ECR** | Private Docker image registry |
| **Application Load Balancer** | Stable public DNS endpoint, health checks, zero-downtime rolling deploys |
| **CloudWatch Logs** | Container stdout/stderr streamed in real time |
| **IAM** | Task execution role with least-privilege ECR pull and CloudWatch write permissions |

### Security Group Layout

| Security Group | Inbound rule | Purpose |
|---|---|---|
| `boston-smart-alb-sg` | TCP 80 from 0.0.0.0/0 | Public HTTP to the ALB |
| `boston-smart-app-sg` | TCP 8080 from ALB SG only | Tasks reachable through ALB only, not directly |

---

## API Endpoints

| Method | Endpoint | Description |
|---|---|---|
| GET | `/` | Interactive frontend map |
| GET | `/docs` | Swagger UI — interactive API documentation |
| GET | `/openapi.json` | Machine-readable OpenAPI schema |
| POST | `/predict` | Single-point route risk prediction |
| POST | `/predict/segmented` | Per-segment risk across all available routes |
| GET | `/predict/example` | Hardcoded example response — no external API calls |
| GET | `/crashes` | All crashes paginated |
| GET | `/crashes/year/{year}` | Filter by year (2015–2024) |
| GET | `/crashes/city/{city}` | Filter by city/town name |
| GET | `/crashes/severity/{severity}` | Filter by severity class |
| GET | `/crashes/fatal` | Crashes with at least one fatality |
| GET | `/crashes/hotspots` | EMS-flagged crash hotspot locations |
| GET | `/crashes/filter` | Multi-field filter (year, city, severity, weather) |
| GET | `/stats/by-year` | Crash counts, fatalities, and injuries grouped by year |

### Example — POST /predict

```bash
curl -X POST http://boston-smart-alb-384825684.us-east-1.elb.amazonaws.com/predict \
  -H "Content-Type: application/json" \
  -d '{"origin": "Fenway Park, Boston MA", "destination": "Boston Logan Airport, MA"}'
```

```json
{
  "risk_class": "Low",
  "confidence": 0.8662,
  "class_probabilities": {"High": 0.0004, "Low": 0.8662, "Medium": 0.1333},
  "route": {"duration_minutes": 11.95, "distance_miles": 5.123, "num_alternatives": 2},
  "weather": {"condition": "Clouds", "temperature_f": 58.33, "is_precipitation": false},
  "context": {"inference_source": "local", "model_version": "v4"}
}
```

---

## What Works on AWS

| Feature | Status |
|---|---|
| Interactive frontend map (`GET /`) | Working |
| Route risk prediction (`POST /predict`) | Working |
| Per-segment multi-route prediction (`POST /predict/segmented`) | Working |
| Live routing — Google Maps Routes API | Working |
| Live weather — OpenWeather API | Working |
| Reverse geocoding for hotspot street names | Working |
| LightGBM v4 local inference (36 features + BallTree spatial index) | Working |
| Crash dataset endpoints (`/crashes/*`, `/stats/*`) | Working |
| Swagger UI and OpenAPI schema | Working |
| Vertex AI inference | Disabled — no endpoint configured; falls through to local LightGBM automatically |
| Gemini explanation layer | Disabled — `ENABLE_GEMINI_EXPLANATIONS` not set; responses include `"explanation": null` |
| Prediction logging to database | Silent no-op — no Cloud SQL on AWS; `log_prediction()` suppresses errors by design |

---

## Differences from the GCP Deployment

This repo shares the same application code as the GCP repo. Two source files were modified for AWS compatibility. All other files — `api.py`, the model pipeline, the frontend, and the Dockerfile — are identical.

### `src/secrets.py` — Environment variable override layer

On GCP (Cloud Run), all secrets are fetched from Google Cloud Secret Manager at request time using Application Default Credentials injected by the platform.

On AWS (ECS Fargate), there are no GCP credentials. `get_secret()` now checks a mapped environment variable first. If the variable is set and non-empty, it is returned immediately and Secret Manager is never contacted. If the variable is absent, the call falls through to Secret Manager unchanged — the GCP deployment is unaffected.

```
Secret name                  Environment variable
────────────────────────────────────────────────────
google-server-api-key     →  GOOGLE_SERVER_API_KEY
openweather-api-key       →  OPENWEATHER_API_KEY
google-maps-api-key       →  GOOGLE_MAPS_API_KEY
cloudsql-postgres-password → CLOUDSQL_POSTGRES_PASSWORD
export-admin-token        →  EXPORT_ADMIN_TOKEN
gemini-api-key            →  GEMINI_API_KEY
```

### `src/database.py` — SQLite fallback for crash data

On GCP, crash data is served from Cloud SQL (PostgreSQL) via the Cloud SQL Python Connector with IAM authentication — a GCP-only infrastructure path.

On AWS, `USE_SQLITE_FALLBACK=true` is set in the ECS task definition. At container startup, `data/crashes_cache.parquet` (47,689 rows, bundled in the Docker image) is loaded into an in-memory SQLite database and used for all crash-read queries. Prediction logging (`INSERT INTO route_predictions`) fails silently because the SQLite has no write tables — this matches the existing silent-fail behaviour in the original code.

A `DATABASE_URL` environment variable path is also available for connecting to any external PostgreSQL (AWS RDS, Supabase, Neon) if persistent prediction logging is needed in the future.

---

## ECS Task Definition — Environment Variables

Set in task definition revision 3. No secrets are stored in the image or in this repository.

| Variable | Purpose |
|---|---|
| `GOOGLE_MAPS_API_KEY` | Browser-side Maps JS API key (injected into the frontend HTML at request time) |
| `GOOGLE_SERVER_API_KEY` | Server-side Google Maps Routes API and Geocoding API |
| `OPENWEATHER_API_KEY` | OpenWeather current conditions API |
| `USE_SQLITE_FALLBACK` | `true` — loads crash data from bundled parquet instead of Cloud SQL |

---

## Deploying a New Version to AWS

```bash
# 1. Authenticate Docker to ECR
aws ecr get-login-password --region us-east-1 | \
  docker login --username AWS --password-stdin \
  885446903862.dkr.ecr.us-east-1.amazonaws.com

# 2. Build for linux/amd64 (required for Fargate) and push directly to ECR
cd boston-smart-accident-risk-rerouting-aws
docker buildx build --platform linux/amd64 \
  -t 885446903862.dkr.ecr.us-east-1.amazonaws.com/boston-smart-app:latest \
  --push .

# 3. Force ECS to pull the new image and do a rolling deploy
aws ecs update-service \
  --cluster boston-smart-cluster \
  --service boston-smart-service \
  --force-new-deployment \
  --region us-east-1

# 4. Watch the rollout
aws ecs describe-services \
  --cluster boston-smart-cluster \
  --services boston-smart-service \
  --region us-east-1 \
  --query "services[0].{running:runningCount,desired:desiredCount,status:status}"
```

The ALB performs a rolling deploy: the new task must pass the `/openapi.json` health check before the old task is drained. There is no downtime for normal code changes.

---

## Model Details

| Item | Value |
|---|---|
| Algorithm | LightGBM v4 gradient-boosted classifier |
| Features | 36 — time-of-day, weather conditions, speed limit, spatial crash counts within 500 m and 1 km |
| Spatial index | BallTree on 47,689 historical crash coordinates (built at container startup, ~2 s) |
| Training data | MassDOT Boston crashes 2015–2024 |
| Classes | Low / Medium / High |
| Thresholds | High: 0.15, Medium: 0.40, Low: 0.25 (asymmetric — tuned to surface high-risk routes) |
| Inference latency | ~10 ms per batch on Fargate (local model, no network call) |
