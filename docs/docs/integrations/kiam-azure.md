---
title: KIAM Azure Integration & Cloud Installation
sidebar_label: KIAM (Azure / Multi-Cloud)
---

# KIAM Azure Integration & Cloud Installation

This page references the authoritative service dependency map, cloud installation guide (starting with Microsoft Azure AKS, plus AWS/GCP mappings), and seed data runbook for **KIAM (Kendra Identity & Access Management)**, synced from the KIAM repository (`deploy/spec/kiam-deployment-spec.yaml`, `v1.0.0`).

- **Full Runbook:** [`integrations/kiam/CLOUD_INSTALLATION_AND_DEPENDENCIES.md`](../../../integrations/kiam/CLOUD_INSTALLATION_AND_DEPENDENCIES.md)
- **Authoritative Deployment Spec:** [`integrations/kiam/kiam-deployment-spec.yaml`](../../../integrations/kiam/kiam-deployment-spec.yaml)

## Core Services & CAIPE Integration

```mermaid
flowchart LR
    subgraph CAIPE["CAIPE Platform"]
        UI["CAIPE UI / Agents"]
        ORCH["CAIPE Deployment Orchestrator"]
    end

    subgraph KIAM["KIAM on Azure AKS (Namespace: core)"]
        FE["kiam-frontend (:8080)"]
        BE["kiam-backend (:5190)"]
        PY["kiam-backend-python (:5191)"]
        KC["kiam-keycloak (:8080 private)"]
    end

    subgraph Infra["Core Dependencies"]
        PG[("Azure DB for PostgreSQL<br/>kiam_ums + openfga (sslmode=require)")]
        FGA["OpenFGA (:8080)"]
        BAO["OpenBao Vault (:8200)"]
        KV["Azure Key Vault (kendra-kendralabs-kv)"]
    end

    UI -->|"OIDC / JWKS / OBO"| BE
    ORCH -. "Reads deployment spec & validates" .-> KIAM
    FE --> BE
    FE --> PY
    BE --> PG
    BE --> KC
    BE --> FGA
    BE --> BAO
    PY --> PG
    PY --> FGA
    PY --> BAO
    KC --> PG
    FGA --> PG
    KV -. "CSI Driver + Workload Identity" .-> KIAM
```

## Quick Reference

1. **Cold-Start Boot Order:** PostgreSQL (`kiam_ums` + `openfga`) → OpenFGA (`migrate` then `run`) & OpenBao (unsealed) → `kiam-keycloak` (`:9000/health/ready`) → Prisma migrate & `seed-live-environment.js --non-interactive` → `kiam-backend`, `kiam-backend-python`, `kiam-frontend` → `provision:app --all-canonical`.
2. **Azure Key Vault Secrets (`kendra-kendralabs-kv`):** `database-user`, `database-password`, `keycloak-admin-password`, `keycloak-client-secret`, `jwt-secret`, `jwk-private-key`, `openfga-preshared-key`.
3. **Critical Safety Rules:** Always set `DATABASE_SSL_MODE=require` on Azure PostgreSQL Flexible Server; never run `apps/backend/prisma/seed.ts` in cloud environments (it wipes tables).

See [`integrations/kiam/CLOUD_INSTALLATION_AND_DEPENDENCIES.md`](../../../integrations/kiam/CLOUD_INSTALLATION_AND_DEPENDENCIES.md) for the complete Azure AKS walkthrough, seed data runbook, and AWS/GCP adaptation matrix.
