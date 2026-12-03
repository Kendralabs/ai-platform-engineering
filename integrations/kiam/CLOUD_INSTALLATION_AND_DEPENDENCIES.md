# KIAM Service Dependencies, Cloud Installation & Seed Data Guide

**Version:** 1.0.0 (KIAM `v0.1.0-rc.1`, aligned with `deploy/spec/kiam-deployment-spec.yaml`)  
**Audience:** Platform Engineers, DevOps/SREs, CAIPE Operators, and Cloud Architects  
**Primary Cloud:** Microsoft Azure (AKS) — with adaptation matrices for AWS (EKS) and GCP (GKE)

---

## 1. Service Dependency Architecture

KIAM (**Kendra Identity & Access Management**) consists of **4 application workloads**, **3 hard infrastructure dependencies**, and **4 optional/conditional platform integrations**.

```mermaid
flowchart TB
    subgraph Edge["Edge / Ingress Layer"]
        ING["Cloudflare Tunnel / App Gateway / ALB / GLB"]
        SHELL["KACP Shell (Optional parent iframe, VITE_SHELL_ORIGIN)"]
    end

    subgraph KIAM["KIAM Core Workloads (Namespace: core / dev / staging)"]
        FE["kiam-frontend<br/>React 19 / Vite / Nginx (:8080)"]
        BE["kiam-backend<br/>Node 20 / Express / Prisma (:5190)"]
        PY["kiam-backend-python<br/>Python / FastAPI Attestation (:5191)"]
        KC["kiam-keycloak<br/>Keycloak 22.0.5 + Kendra Theme (:8080, health :9000)"]
    end

    subgraph HardDeps["Hard Infrastructure Dependencies (Must Be Ready First)"]
        PG[("PostgreSQL 15/16 (:5432)<br/>DBs: kiam_ums (public + keycloak), openfga")]
        FGA["OpenFGA v1.5.0+ (:8080/:8081 HTTP, :8082 gRPC)<br/>ReBAC Store (Postgres-backed)"]
        BAO["OpenBao / Vault v2.x (:8200)<br/>KV v2, Transit, PKI"]
    end

    subgraph OptionalDeps["Optional / Conditional Services"]
        NEO[("Neo4j / AuraDB (:7687)<br/>Kendra Fabric Lineage & Audit")]
        SMTP["SMTP Relay / Mailpit (:587 / :1025)<br/>Invitations & MFA Emails"]
        SPIRE["SPIRE Server / Agent<br/>SPIFFE SVID Attestation"]
        OBS["OPA (:8181) & OTel Collector (:4318)"]
    end

    subgraph Ecosystem["Kendra Ecosystem Consumers"]
        ECO["KACP • KAR • kact • KCG • Kendra Fabric • ValueFlow • Kendra Wealth • CAIPE"]
    end

    ING --> FE
    SHELL -. "kiam:auth postMessage" .-> FE
    FE -->|"/api, /v1"| BE
    FE -->|"/api/agent"| PY
    FE -. "OIDC login redirect" .-> KC

    BE --> PG
    BE --> KC
    BE --> FGA
    BE --> BAO
    BE -.-> NEO
    BE -.-> SMTP
    BE -.-> SPIRE
    BE -.-> OBS

    PY --> PG
    PY --> FGA
    PY --> BAO

    KC --> PG
    FGA --> PG

    ECO -->|"OIDC / JWKS / OBO Exchange / ReBAC"| BE
    ECO -->|"OIDC Discovery & Tokens"| KC
```

---

## 2. Complete Service Dependency Matrix

### 2.1 KIAM Application Workloads

| Service | Image / Dockerfile | Port(s) | Health Probes | Exposure Policy | Hard Runtime Dependencies |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`kiam-keycloak`** | `kendrakendralabsacr.azurecr.io/kiam-keycloak`<br/>`keycloak/Dockerfile` (context: `keycloak/`) | `8080` (HTTP)<br/>`9000` (Mgmt) | Liveness: `:9000/health/live`<br/>Readiness: `:9000/health/ready` | **Private ClusterIP** (`login.kendralabs.com`; admin via `kubectl port-forward` or internal mesh) | PostgreSQL (`kiam_ums`, schema `keycloak`) |
| **`kiam-backend`** | `kendrakendralabsacr.azurecr.io/kiam-backend`<br/>`apps/backend/Dockerfile` (context: `.`) | `5190` | Liveness & Readiness: `:5190/health`<br/>Metrics: `:5190/metrics`<br/>JWKS: `:5190/api/auth/jwks` | ClusterIP behind `kiam-frontend` / Ingress | PostgreSQL (`kiam_ums`, schema `public`), `kiam-keycloak`, OpenFGA, OpenBao |
| **`kiam-backend-python`** | `kendrakendralabsacr.azurecr.io/kiam-backend-python`<br/>`apps/backend-python/Dockerfile` (context: `apps/backend-python`) | `5191` | Liveness & Readiness: `:5191/healthz` | ClusterIP behind `kiam-frontend` (`/api/agent`) | PostgreSQL (`kiam_ums`), OpenFGA, OpenBao |
| **`kiam-frontend`** | `kendrakendralabsacr.azurecr.io/kiam-frontend`<br/>`apps/frontend/Dockerfile` (context: `.`) | `8080` | Liveness & Readiness: `:8080/` | ClusterIP exposed via Ingress / Cloudflare Tunnel | `kiam-backend` (`/api`, `/v1`), `kiam-backend-python` (`/api/agent`) |

### 2.2 Infrastructure & Platform Dependencies

| Dependency | Version | Port(s) | Criticality | Notes / Failure Behaviour |
| :--- | :--- | :--- | :--- | :--- |
| **PostgreSQL** | 15+ / 16 (pgvector) | `5432` | **Hard** | Shared instance (`kendra-postgres` locally; Azure Flexible Server in cloud). Requires **two logical databases**: `kiam_ums` (schemas `public` & `keycloak`) and `openfga`. Cloud deployments MUST enforce `sslmode=require`. |
| **OpenFGA** | `v1.5.0+` | `8080`/`8081` (HTTP), `8082` (gRPC) | **Hard** | Must use `OPENFGA_DATASTORE_ENGINE=postgres` (never `memory` in cloud, or restarts wipe all authorization tuples). Run `openfga migrate` before `openfga run`. Backend **fails closed** on ownership/ReBAC checks if OpenFGA is unreachable. |
| **OpenBao (Vault)** | `v2.x` | `8200` | **Hard** | Stores service client credentials (`secret/data/services/*`), Transit encryption keyrings (`transit/`), and PKI (`spire-server` role). Must be initialized & unsealed before backend startup. |
| **Cloud Secret Store** | Azure Key Vault / AWS SM / GCP SM | Managed | **Hard (Cloud)** | Supplies the 7 bootstrap secrets via Kubernetes Secrets Store CSI Driver + Workload Identity (see §3.2). |
| **Neo4j / AuraDB** | 5.x / Aura | `7687` (`neo4j+s://`) | **Conditional** | Required for Kendra Fabric 7-layer hierarchy graph and immutable lineage audit (`NEO4J_URL`, `NEO4J_USER`, `NEO4J_PASSWORD`, `NEO4J_TENANT_ID`). |
| **SMTP Relay** | Any SMTP (Mailpit in dev) | `587` (`1025` dev) | **Optional** | Invitation emails, password resets, and email MFA codes. |
| **SPIRE / SPIFFE** | 1.x | Unix socket / `8081` | **Optional** | Cryptographic workload SVID attestation (`spiffe://kendralabs.com/...`). |
| **OPA & OTel Collector** | Latest | `8181`, `4318` | **Optional** | External policy evaluation (`OPA_URL`) and OpenTelemetry traces (`OTEL_EXPORTER_OTLP_ENDPOINT`). |

### 2.3 Cold-Start Boot & Provisioning Order

Always bring up components in this strict dependency order:

1. **Stage 0 — Cloud Primitives & Secrets:** Provision PostgreSQL, Container Registry, Kubernetes cluster, Workload Identity, and Key Vault / Secret Manager entries.
2. **Stage 1 — Database Initialization:** Create databases `kiam_ums` (with schemas `public` and `keycloak`) and `openfga` (with dedicated `openfga` role).
3. **Stage 2 — Core Infra Services:**
   - Run `openfga migrate` → start `openfga` (`run`).
   - Start `openbao` → initialize & unseal (`./scripts/openbao-init-unseal.sh` or KMS auto-unseal).
4. **Stage 3 — Identity Provider:** Start `kiam-keycloak` (wait until `:9000/health/ready` returns `200`).
5. **Stage 4 — Schema Migration & Root Seed:** Run `npx prisma migrate deploy` and `seed-live-environment` (idempotent Job `deploy/kubernetes/job-kiam-migrate-seed.yaml`).
6. **Stage 5 — KIAM Application Services:** Start `kiam-backend` (:5190), `kiam-backend-python` (:5191), and `kiam-frontend` (:8080), then run ecosystem component provisioning (`provision:app --all-canonical`).

---

## 3. Azure Installation Guide (AKS — Primary Cloud)

### 3.1 Environment Topology (`deploy/spec/kiam-deployment-spec.yaml`)

| Environment | AKS Cluster | Resource Group | Region | Namespace | Replicas | ArgoCD Application (`kendrainfra`) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **`dev`** | `kendra-dev-aks` | `kendra-dev-rg` | `eastus` | `dev` | 1 | `apps/kiam/kiam-dev.yaml` |
| **`staging`** | `kendra-kendralabs-aks` | `kendra-kendralabs-rg` | `swedencentral` | `staging` | 1 | `apps/kiam/kiam-staging.yaml` |
| **`prod`** | `kendra-kendralabs-aks` | `kendra-kendralabs-rg` | `swedencentral` | `core` | 2 (PDB `minAvailable: 1`) | `apps/services/azure/core-kiam.yaml` |

- **Container Registry (ACR):** `kendrakendralabsacr.azurecr.io`
- **Key Vault:** `kendra-kendralabs-kv`
- **Workload Identity SA:** `kendra-workload` (namespace `core`, client ID `88aeecff-fcf5-471c-89d7-1fb8774ee85e`)

### 3.2 Step 1 — Provision Azure Core Resources

```bash
# Variables (example: prod / kendralabs)
RG="kendra-kendralabs-rg"
LOCATION="swedencentral"
AKS_NAME="kendra-kendralabs-aks"
ACR_NAME="kendrakendralabsacr"
KV_NAME="kendra-kendralabs-kv"
PG_SERVER="kendra-kendralabs-pg"

# 1. Resource Group
az group create --name "$RG" --location "$LOCATION"

# 2. Azure Container Registry
az acr create --resource-group "$RG" --name "$ACR_NAME" --sku Standard

# 3. AKS Cluster with OIDC Issuer, Workload Identity, and Key Vault CSI Driver
az aks create \
  --resource-group "$RG" \
  --name "$AKS_NAME" \
  --enable-oidc-issuer \
  --enable-workload-identity \
  --enable-addons azure-keyvault-secrets-provider \
  --attach-acr "$ACR_NAME" \
  --node-count 3 \
  --node-vm-size Standard_D4s_v5

az aks get-credentials --resource-group "$RG" --name "$AKS_NAME" --overwrite-existing

# 4. Azure Database for PostgreSQL Flexible Server (v16, TLS required)
az postgres flexible-server create \
  --resource-group "$RG" \
  --name "$PG_SERVER" \
  --location "$LOCATION" \
  --version 16 \
  --sku-name Standard_D2ds_v4 \
  --storage-size 64 \
  --admin-user kiam_app \
  --admin-password "<STRONG_PG_PASSWORD>"

# Create required databases & schemas (via psql with sslmode=require)
psql "postgresql://kiam_app:<STRONG_PG_PASSWORD>@${PG_SERVER}.postgres.database.azure.com:5432/postgres?sslmode=require" <<'SQL'
CREATE DATABASE kiam_ums;
CREATE DATABASE openfga;
SQL

psql "postgresql://kiam_app:<STRONG_PG_PASSWORD>@${PG_SERVER}.postgres.database.azure.com:5432/kiam_ums?sslmode=require" <<'SQL'
CREATE SCHEMA IF NOT EXISTS keycloak;
SQL
```

### 3.3 Step 2 — Populate Azure Key Vault Secrets Contract

KIAM mounts secrets via the Azure Key Vault CSI Driver (`SecretProviderClass: kiam-key-vault-secrets`). Create all **7 mandatory secrets** (plus optional Neo4j / OpenBao tokens if used):

| Key Vault Secret Name | Env Var | Required | Description |
| :--- | :--- | :--- | :--- |
| `database-user` | `DATABASE_USER` | Yes | PostgreSQL username (e.g. `kiam_app`) |
| `database-password` | `DATABASE_PASSWORD` | Yes | PostgreSQL password |
| `keycloak-admin-password` | `KEYCLOAK_ADMIN_PASSWORD` | Yes | Keycloak master realm admin password |
| `keycloak-client-secret` | `KEYCLOAK_CLIENT_SECRET` | Yes | KIAM backend OIDC confidential client secret |
| `jwt-secret` | `JWT_SECRET` | Yes | HS256 / session token secret (32+ random bytes base64) |
| `jwk-private-key` | `JWK_PRIVATE_KEY` | Yes | RS256 PEM private key for AgentCard & token signing (`pnpm --filter @kiam/backend ops:jwk-keygen`) |
| `openfga-preshared-key` | `OPENFGA_API_TOKEN` | Yes | Bearer preshared key matching OpenFGA `OPENFGA_AUTHN_PRESHARED_KEYS` |
| `neo4j-password` *(optional)* | `NEO4J_PASSWORD` | If Fabric enabled | Neo4j AuraDB / self-hosted password |
| `openbao-token` *(optional)* | `VAULT_TOKEN` | If OpenBao enabled | Scoped OpenBao token for KV v2 + Transit + PKI |

```bash
az keyvault create --name "$KV_NAME" --resource-group "$RG" --location "$LOCATION" --enable-rbac-authorization true

# Generate an RS256 keypair if you do not have one yet
openssl genrsa -out /tmp/kiam-jwk-private.pem 2048

az keyvault secret set --vault-name "$KV_NAME" --name database-user           --value "kiam_app"
az keyvault secret set --vault-name "$KV_NAME" --name database-password       --value "<STRONG_PG_PASSWORD>"
az keyvault secret set --vault-name "$KV_NAME" --name keycloak-admin-password --value "<STRONG_KC_ADMIN_PASS>"
az keyvault secret set --vault-name "$KV_NAME" --name keycloak-client-secret  --value "$(openssl rand -hex 32)"
az keyvault secret set --vault-name "$KV_NAME" --name jwt-secret              --value "$(openssl rand -base64 32)"
az keyvault secret set --vault-name "$KV_NAME" --name jwk-private-key         --file /tmp/kiam-jwk-private.pem
az keyvault secret set --vault-name "$KV_NAME" --name openfga-preshared-key   --value "$(openssl rand -hex 32)"
rm -f /tmp/kiam-jwk-private.pem
```

### 3.4 Step 3 — Build & Push Container Images to ACR

All 4 images use `git-<short-sha>` tags (and are built in CI via `Jenkinsfile`):

```bash
az acr login --name "$ACR_NAME"
TAG="git-$(git rev-parse --short HEAD)"
REGISTRY="${ACR_NAME}.azurecr.io"

# 1. KIAM Backend (Node/Express)
docker build -f apps/backend/Dockerfile -t "${REGISTRY}/kiam-backend:${TAG}" .
docker push "${REGISTRY}/kiam-backend:${TAG}"

# 2. KIAM Backend Python (FastAPI)
docker build -f apps/backend-python/Dockerfile -t "${REGISTRY}/kiam-backend-python:${TAG}" apps/backend-python
docker push "${REGISTRY}/kiam-backend-python:${TAG}"

# 3. KIAM Keycloak (includes baked-in Kendra login theme at /opt/keycloak/themes/kendra)
docker build -f keycloak/Dockerfile -t "${REGISTRY}/kiam-keycloak:${TAG}" keycloak
docker push "${REGISTRY}/kiam-keycloak:${TAG}"

# 4. KIAM Frontend (React 19 / Vite / Nginx)
docker build -f apps/frontend/Dockerfile -t "${REGISTRY}/kiam-frontend:${TAG}" .
docker push "${REGISTRY}/kiam-frontend:${TAG}"
```

### 3.5 Step 4 — Deploy Infrastructure Dependencies (OpenFGA & OpenBao)

Ensure OpenFGA and OpenBao are running in the `core` namespace **before** deploying KIAM:

1. **OpenFGA:**
   - Run one-shot migration Job: `openfga migrate --datastore-engine=postgres --datastore-uri="postgres://kiam_app:<PASS>@${PG_SERVER}.postgres.database.azure.com:5432/openfga?sslmode=require"`
   - Deploy `openfga/openfga:v1.5.0` with `OPENFGA_DATASTORE_ENGINE=postgres`, `OPENFGA_AUTHN_METHOD=preshared`, and `OPENFGA_AUTHN_PRESHARED_KEYS` sourced from `openfga-preshared-key`.
2. **OpenBao:**
   - Deploy `quay.io/openbao/openbao:latest` in namespace `core` (service `openbao.core.svc.cluster.local:8200`), initialize/unseal, and enable `secret/` (KV v2) and `transit/` engines.

### 3.6 Step 5 — Deploy KIAM via Helm / ArgoCD (`kendrainfra`)

KIAM uses GitOps via `kendrainfra` (`charts/kiam`):

```bash
# Validate local deployment spec contract first
./scripts/verify-deployment-spec.sh

# Option A: GitOps via ArgoCD (recommended)
kubectl apply -f ../kendrainfra/apps/services/azure/core-kiam.yaml

# Option B: Direct Helm install/upgrade
helm upgrade --install core-kiam ../kendrainfra/charts/kiam \
  --namespace core --create-namespace \
  -f ../kendrainfra/charts/kiam/values-azure.yaml \
  -f ../kendrainfra/envs/prod/apps/kiam/values.yaml \
  --set images.tag="${TAG}"
```

**Mandatory Runtime Environment Variables in Azure (`kiam-backend`):**

| Variable | Value (Azure Prod) | Purpose |
| :--- | :--- | :--- |
| `NODE_ENV` | `production` | Enables production safety guards (`MOCK_AUTH=true` fails fast at boot) |
| `DATABASE_SSL_MODE` | `require` | Mandatory for Azure PostgreSQL Flexible Server TLS |
| `KEYCLOAK_URL` | `http://kiam-keycloak:8080` | Internal cluster Keycloak endpoint |
| `KEYCLOAK_REALM` | `kendra` | Shared Kendra operational realm |
| `CORS_ORIGIN` | `https://app.kendralabs.com` | Frontend origin allow-list |
| `OPENFGA_API_URL` | `http://openfga:8080` | Internal OpenFGA HTTP endpoint |
| `OPENBAO_ADDR` | `http://openbao.core.svc.cluster.local:8200` | Internal OpenBao endpoint |
| `KIAM_DELEGATION_REVOKE_CLIENTS` | `kacp-kiam` | Required so KACP freeze-cascade can revoke delegation grants (otherwise `403`) |
| `KIAM_OBO_REQUIRE_DPOP` | `false` *(transition)* → `true` *(Phase 2)* | Enforces RFC 9449 DPoP on all `/api/v2/obo/exchange` calls (bound `cnf.jkt` tokens always require DPoP) |

### 3.7 Step 6 — Operator Access & Verification

Because `kiam-keycloak` is deliberately kept private (no public ingress), operators can tunnel locally:

```bash
# Port-forward KIAM Frontend (includes /api proxy to backend & OIDC login flow)
kubectl port-forward --context kendra-kendralabs-aks -n core svc/kiam-frontend 8432:8080

# Verify pod health
kubectl get pods -n core -l app.kubernetes.io/part-of=kiam

# Smoke checks (via port-forward or in-cluster curl)
curl -sf http://localhost:8432/ | head -n 5
curl -sf http://localhost:8432/api/health
curl -sf http://localhost:8432/api/auth/jwks
```

---

## 4. Database Migrations & Seed Data Runbook

### 4.1 Automated Cloud Migration & Seed Hook

In Kubernetes/Helm deployments, [`deploy/kubernetes/job-kiam-migrate-seed.yaml`](../../deploy/kubernetes/job-kiam-migrate-seed.yaml) runs automatically as a `post-install,post-upgrade` Helm hook:

1. Constructs `DATABASE_URL` with `&sslmode=${DATABASE_SSL_MODE:-require}`.
2. Executes `npx prisma migrate deploy` (applies all pending Prisma migrations non-destructively).
3. Executes `node --import ./preload.js dist/scripts/seed-live-environment.js --non-interactive` (idempotent root bootstrap; secrets are automatically redacted from pod logs).

### 4.2 Manual / CLI Cloud Seeding Sequence (Idempotent)

If bootstrapping manually (or running Track 1 / Track 2 / Track 3 from a bastion or CI runner):

#### Step 1: Apply Prisma Schema Migrations
```bash
export DATABASE_URL="postgresql://${DATABASE_USER}:${DATABASE_PASSWORD}@${DATABASE_HOST}:5432/kiam_ums?schema=public&sslmode=require"
pnpm --filter @kiam/backend exec prisma migrate deploy
```

#### Step 2: Run Root Live Environment Seed (`seed:live`)
```bash
KEYCLOAK_URL="http://kiam-keycloak:8080" \
MASTER_REALM="master" \
TARGET_REALM="kendra" \
KEYCLOAK_ADMIN_USERNAME="admin" \
KEYCLOAK_ADMIN_PASSWORD="<KC_ADMIN_PASS>" \
PRIMARY_DOMAIN="kendralabs.com" \
INITIAL_ADMIN_EMAIL="admin@kendralabs.com" \
INITIAL_ADMIN_PASSWORD="<INITIAL_SUPERADMIN_PASS>" \
OPENFGA_API_URL="http://openfga:8080" \
OPENFGA_API_TOKEN="<OPENFGA_KEY>" \
pnpm seed:live -- --non-interactive
```

**What `seed-live-environment.ts` provisions (idempotently):**
1. **Keycloak `kendra` Realm:** Brute-force protection, TOTP & password policies, WebAuthn FIDO2 passkey settings, optional Google/Microsoft IdPs, and Gate 0.1 protocol mappers (`kendra_user_id`, `kendra_org_id`, `kendra_tenant_id`).
2. **PostgreSQL Multi-Tenant Root:** `Platform` (`default-platform`), Root `Organization` (`org_<ULID>`), Default `Workspace` (`tenant_<ULID>`), and `VerifiedDomain` (`kendralabs.com`).
3. **Interactive OIDC Client:** `kiam` client with PKCE `S256` and `kiam` audience mapper; client credentials stored in OpenBao at `secret/data/services/kiam`.
4. **Root SuperAdmin User:** Synced in both Keycloak and PostgreSQL (`ORG_ADMIN` membership).
5. **OpenFGA Root Store:** Creates `kendra-identity` store with initial `user` / `organization` authorization model (Create-Only guard) and grants `user:<adminUlid> owner organization:<orgId>`.

#### Step 3: Provision Canonical Ecosystem Components (`provision:app`)
```bash
pnpm provision:app -- --all-canonical \
  --keycloak-url="http://kiam-keycloak:8080" \
  --target-realm="kendra" \
  --fga-url="http://openfga:8080"
```
Creates Keycloak interactive clients, M2M service accounts (`<component>-service`), OpenBao secret paths, and dedicated OpenFGA stores (with Create-Only guard) for all canonical platform components (`fabric`, `kcg`, `kar`, `korchestrator`, `meridian`, `kact`, `kdp`, `valueflow`, `kacp`, etc.).

> **KAR Read Auth Reminder (`KACP-257`):** Ensure KACP's service client is mapped with `agent.read`, `agent.read.cross_tenant`, and `agent.extended_card.read` before enabling `KAR_AUTH_REQUIRED=true`.

#### Step 4: Optional Neo4j Kendra Fabric Tenant Seed
Only required when Kendra Fabric graph lineage is enabled:
```bash
NEO4J_URL="neo4j+s://<instance>.databases.neo4j.io" \
NEO4J_USER="neo4j" \
NEO4J_PASSWORD="<NEO4J_PASSWORD>" \
NEO4J_TENANT_ID="kiam" \
npx tsx scripts/seed-neo4j-tenant.ts
```

#### Step 5: Onboard SaaS Customer Tenants (Ongoing Operations)
```bash
pnpm onboard:customer -- \
  --org-name="ACME Corporation" \
  --domain="acmeworks.com" \
  --admin-email="security@acmeworks.com" \
  --components="fabric,kcg,kar,kendra-wealth"
```

### 4.3 Seed Data Safety Rules (CRITICAL)

| Script | Safe in Cloud / Prod? | Notes |
| :--- | :--- | :--- |
| `prisma migrate deploy` | **YES** | Non-destructive schema migration. Always run with `sslmode=require` on Azure/AWS/GCP. |
| `seed-live-environment.ts` | **YES (Idempotent)** | Safe to re-run; uses Create-Only guards and redacts secrets in `--non-interactive` mode. |
| `provision-ecosystem-app.ts` | **YES (Idempotent)** | Safe to re-run; preserves existing OpenFGA models. |
| `onboard-customer-tenant.ts` | **YES (Idempotent)** | Provisions new SaaS customer org/workspace/domain/admin/subscriptions. |
| `scripts/seed-neo4j-tenant.ts` | **YES (Idempotent)** | Uses Cypher `MERGE`; requires `NEO4J_URL` and `NEO4J_PASSWORD` from env. |
| **`apps/backend/prisma/seed.ts`** | **NEVER IN CLOUD** | **Destructive** — deletes all rows across tables before seeding local demo fixtures. Local dev only! |
| `seed-demo-hierarchy.ts` / `seed-7-layer-fleet.ts` / `seed-synthetic-data.ts` | **Demo / Sandbox only** | Populates synthetic agents, wallets, and demo orgs for demos/E2E tests. |

### 4.4 Service Directory & Invitation Routes (Meridian / O3), User-Admin Client & Local Entitlement Seeding

Downstream services such as **Meridian** call KIAM's dedicated service-to-service routes (distinct from the human-console `/v1/invitations` route, which only accepts `kiam`, `fabric`, and `valueflow` user tokens):

- **Directory Service Routes** (`apps/backend/src/directory/serviceRoutes.ts`):
  - `POST /v1/identity/directory/profiles` — `{ organisation_id, tenant_id, user_ids: string[<=100] }` → `200 { profiles: [{ user_id, display_name, email, status }] }`
  - `POST /v1/identity/directory/search` — `{ organisation_id, tenant_id, q, limit? }` → `200 { users: [{ id, displayName, email, status }], next? }`
- **Invitation Service Routes** (`apps/backend/src/routes/identityInvitations.routes.ts`):
  - `POST /v1/identity/invitations` — `{ organisation_id, tenant_id, email, invited_by_user_id }` (KIAM role `member` only; no `roles` field) → `201` on creation, `200` if same client already owns a pending invite, `409 INVITATION_EXISTS` if another client/console owns one.
  - `GET /v1/identity/invitations/:id?organisation_id=&tenant_id=` → `200 { id, status, user_id, accepted_at }` (scoped to calling client `azp`).
  - `POST /v1/identity/invitations/:id/revoke?organisation_id=&tenant_id=` → `200 { id, status: "revoked" }` (scoped to calling client `azp`).

#### 1. Calling Service Token & Allow-List Configuration
- Callers must present a **`kendra` realm client-credentials token** (RS256 verified against `KIAM_ENTITLEMENTS_ISSUER`, `aud: "kiam"`, no `kendra_user_id` / person claims).
- Allow-list the caller's `azp` on KIAM (`<client_id>=<component>`, comma-separated; unset allows nobody → `403 CLIENT_NOT_ALLOWED`):
  ```ini
  KIAM_DIRECTORY_CLIENTS=meridian-service=meridian
  KIAM_INVITATION_CLIENTS=meridian-service=meridian
  ```

#### 2. KIAM User-Admin Client (`kiam-identity-admin`)
KIAM's backend uses a dedicated service-account-only Keycloak client in realm `kendra` (`realm/README.md`, wired in `apps/backend/src/lifecycle/fromEnv.ts`):
- **Client ID:** `kiam-identity-admin` (`confidential`, `serviceAccountsEnabled: true`, standard/implicit/password/device flows off, `fullScopeAllowed: false`).
- **Service-account roles (`service-account-kiam-identity-admin`):** `realm-management` roles **`view-users`** and **`manage-users`** only (bringing `query-users` and `query-groups`).
- **Required backend env vars** (omitting any causes `/v1/identity/invitations` and `/v1/identity/directory/*` to answer `503 DEPENDENCY_UNAVAILABLE`):
  ```ini
  KIAM_ENTITLEMENTS_ISSUER=http://127.0.0.1:5184/realms/kendra
  KIAM_IDENTITY_ADMIN_CLIENT_ID=kiam-identity-admin
  KIAM_IDENTITY_ADMIN_CLIENT_SECRET=<client-secret-from-keycloak>
  KIAM_PUBLIC_URL=http://localhost:5185
  SMTP_HOST=127.0.0.1
  SMTP_PORT=1025
  ```
  - For full invite *acceptance* (`GET /invitations/accept`), also configure `KIAM_INVITATION_REDIRECT_URI`, `KIAM_INVITATION_CLIENT_SECRET` (`kiam` client secret), and `KIAM_IDENTITY_AUTHZ=kiam` (with OpenFGA store/model).
  - If inviting a brand-new email address, configure Keycloak's `kendra` realm SMTP to point at Mailpit (`host.containers.internal:1025` locally) or your SMTP relay so `accounts.sendSetupEmail(...)` succeeds; if email sending fails, KIAM rolls back the invitation and disables the newly created account.

#### 3. Seeding Local Organisations, Entitlements & Active Inviter
Before a real service invite can succeed, satisfy all 3 preconditions checked by `serviceInvitationOpsFrom`:

1. **Seed org, tenant, and canonical components** (`pnpm seed:live -- --non-interactive` and `pnpm provision:app -- --all-canonical`) so `org_<ULID>`, `tenant_<ULID>`, `user_<ULID>`, and the `ComponentCatalogue` entry (e.g. `meridian`) exist.
2. **Grant component entitlement** to the organisation & tenant via the operator CLI (`apps/backend/src/scripts/entitlements.ts`) — writes `EntitlementTenant`, `Subscription`, and `Deployment` (without this, routes return `403 COMPONENT_NOT_ENTITLED`):
   ```bash
   pnpm --filter @kiam/backend ops:entitlements -- grant \
     --org org_<ULID> \
     --component meridian \
     --tenant tenant_<ULID> \
     --operator user_<ULID> \
     --apply
   ```
3. **Seed an active inviter (`invited_by_user_id`):**
   - **PostgreSQL `ActorIdentity`**: row `("actorId" = 'user_<INVITER_ULID>', "status" = 'active')` (otherwise `403 INVITER_NOT_ACTIVE_MEMBER`).
   - **Keycloak realm `kendra` user attributes**: set `kendra_user_id = user_<INVITER_ULID>`, `kendra_org_id = org_<ULID>`, and `kendra_tenant_id = tenant_<ULID>`.

---

## 5. Multi-Cloud Adaptation Reference (AWS & GCP)

The KIAM containers, Helm chart structure, dependency boot order, and seeding runbook are cloud-agnostic. To deploy on **AWS** or **GCP**, map the managed services and adjust the **4 cloud-specific integration points** below.

### 5.1 Managed Service Mapping

| Logical Component | Azure (Primary) | AWS | GCP |
| :--- | :--- | :--- | :--- |
| **Kubernetes** | AKS (`Standard_D4s_v5`) | EKS (Managed Node Groups / Fargate) | GKE Standard or Autopilot |
| **Container Registry** | Azure Container Registry (ACR) | Amazon ECR | Artifact Registry |
| **PostgreSQL (15/16)** | Azure DB for PostgreSQL Flexible Server | Amazon RDS / Aurora PostgreSQL | Cloud SQL for PostgreSQL |
| **Secrets Store** | Azure Key Vault + CSI Driver | AWS Secrets Manager + CSI Driver | GCP Secret Manager + CSI Driver |
| **Pod Identity** | Azure Workload Identity (`azure.workload.identity/use`) | IRSA / EKS Pod Identity (`eks.amazonaws.com/role-arn`) | GKE Workload Identity (`iam.gke.io/gcp-service-account`) |
| **Ingress / WAF** | Azure App Gateway / Cloudflare Tunnel | AWS ALB Ingress Controller + WAF | Cloud Load Balancing + Cloud Armor |
| **OpenFGA** | AKS Deployment (Postgres-backed) | EKS Deployment (Aurora-backed) | GKE / Cloud Run (Cloud SQL-backed) |
| **OpenBao (Vault)** | AKS + Azure Key Vault Auto-Unseal | EKS + AWS KMS Auto-Unseal | GKE + Cloud KMS Auto-Unseal |
| **Graph (Optional)** | Neo4j AuraDB (Azure) / Azure VM | Neo4j AuraDB (AWS) / EC2 | Neo4j AuraDB (GCP) / GCE |

### 5.2 The 4 Deltas When Porting from Azure to AWS / GCP

1. **SecretProviderClass & Pod ServiceAccount Annotations:**
   - **Azure:** `provider: azure`, `azure.workload.identity/use: "true"`, `azure.workload.identity/client-id` on SA.
   - **AWS:** `provider: aws` (`secrets-store-csi-driver-provider-aws`), `eks.amazonaws.com/role-arn` on SA.
   - **GCP:** `provider: gcp` (`secrets-store-csi-driver-provider-gcp`), `iam.gke.io/gcp-service-account` on SA.
2. **PostgreSQL TLS & Connectivity:**
   - **Azure:** `sslmode=require` (Flexible Server default).
   - **AWS:** `sslmode=require` or `verify-full` with RDS CA bundle mounted if strict cert verification is enabled.
   - **GCP:** Either Cloud SQL Auth Proxy sidecar (`127.0.0.1:5432`) or Private IP with `sslmode=require`.
3. **Image Registry & Pull Auth:**
   - Replace `kendrakendralabsacr.azurecr.io` in Helm values with `<account>.dkr.ecr.<region>.amazonaws.com` (AWS) or `<region>-docker.pkg.dev/<project>/kendra` (GCP).
4. **Keycloak Theme & Hostname:**
   - Build `keycloak/Dockerfile` with `themes/kendra` baked in; set `KC_HOSTNAME_URL=https://login.<your-domain>` and keep `kiam-keycloak` behind private ClusterIP / internal mesh routing.

---

## 6. Post-Installation Verification Checklist

- [ ] `kiam-keycloak` responds `200 OK` on `:9000/health/ready` and `/realms/kendra/.well-known/openid-configuration`.
- [ ] `kiam-keycloak` login page renders the **Kendra Labs** branded theme (`/opt/keycloak/themes/kendra`).
- [ ] `kiam-backend` responds `200 OK` on `/health` and `/api/auth/jwks` (returns valid RS256 JWK).
- [ ] `kiam-backend-python` responds `200 OK` on `/healthz` with `MOCK_AUTH=False`.
- [ ] `kiam-frontend` serves the React console on `:8080/` and proxies `/api/health` to `kiam-backend`.
- [ ] `kiam-migrate-and-seed` Job completed (`status: Complete`, exit code `0`) with zero plaintext secrets in logs.
- [ ] OpenFGA `kendra-identity` store exists and returns `allowed: true` for root SuperAdmin `owner` check.
- [ ] OpenBao is unsealed (`"sealed": false`) and `secret/data/services/kiam` exists.
- [ ] `KIAM_DELEGATION_REVOKE_CLIENTS=kacp-kiam` is set and verified for KACP freeze-cascade interop.
