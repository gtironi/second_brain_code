terraform {
  required_version = ">= 1.5"
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 6.0"
    }
  }
}

provider "google" {
  project = var.project_id
  region  = var.region
}

data "google_project" "this" {}

locals {
  nome   = "segundo-cerebro"
  imagem = "${var.region}-docker.pkg.dev/${var.project_id}/segundo-cerebro/app:latest"
}

resource "google_project_service" "apis" {
  for_each = toset([
    "run.googleapis.com",
    "cloudscheduler.googleapis.com",
    "secretmanager.googleapis.com",
    "aiplatform.googleapis.com",
    "artifactregistry.googleapis.com",
    "cloudbuild.googleapis.com",
    "iamcredentials.googleapis.com",
  ])
  service            = each.key
  disable_on_destroy = false
}

# ---------------------------------------------------------------------------
# Identidade: uma SA so, que roda o job e tambem e usada pelo Scheduler pra
# dispara-lo. Projeto pessoal — nao vale a pena separar.
# ---------------------------------------------------------------------------

resource "google_service_account" "job" {
  account_id   = local.nome
  display_name = "Segundo Cerebro (Cloud Run Job)"
  depends_on   = [google_project_service.apis]
}

resource "google_project_iam_member" "vertex" {
  project = var.project_id
  role    = "roles/aiplatform.user"
  member  = "serviceAccount:${google_service_account.job.email}"
}

# ---------------------------------------------------------------------------
# Segredos: os dois unicos do sistema. O Gemini nao precisa de chave — a SA
# autentica no Vertex por IAM.
# ---------------------------------------------------------------------------

resource "google_secret_manager_secret" "slack" {
  secret_id = "${local.nome}-slack-token"
  replication {
    auto {}
  }
  depends_on = [google_project_service.apis]
}

resource "google_secret_manager_secret_version" "slack" {
  secret      = google_secret_manager_secret.slack.id
  secret_data = var.slack_bot_token
}

resource "google_secret_manager_secret" "github" {
  secret_id = "${local.nome}-github-pat"
  replication {
    auto {}
  }
  depends_on = [google_project_service.apis]
}

resource "google_secret_manager_secret_version" "github" {
  secret      = google_secret_manager_secret.github.id
  secret_data = var.github_pat
}

resource "google_secret_manager_secret_iam_member" "slack" {
  secret_id = google_secret_manager_secret.slack.id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.job.email}"
}

resource "google_secret_manager_secret_iam_member" "github" {
  secret_id = google_secret_manager_secret.github.id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.job.email}"
}

# ---------------------------------------------------------------------------
# Imagem e job
# ---------------------------------------------------------------------------

resource "google_artifact_registry_repository" "repo" {
  location      = var.region
  repository_id = "segundo-cerebro"
  format        = "DOCKER"
  description   = "imagem do processador de audio"
  depends_on    = [google_project_service.apis]
}

resource "google_cloud_run_v2_job" "job" {
  name                = local.nome
  location            = var.region
  deletion_protection = false

  template {
    template {
      service_account = google_service_account.job.email
      timeout         = "1800s"
      max_retries     = 1

      containers {
        image = local.imagem

        resources {
          limits = {
            cpu    = "1"
            memory = "1Gi"
          }
        }

        # sem isso o container roda em UTC e a nota das 22h vira nota do dia seguinte
        env {
          name  = "TZ"
          value = "America/Sao_Paulo"
        }
        env {
          name  = "GCP_PROJECT"
          value = var.project_id
        }
        env {
          name  = "GCP_LOCATION"
          value = var.region
        }
        env {
          name  = "GEMINI_MODEL"
          value = var.gemini_model
        }
        env {
          name  = "GITHUB_REPO"
          value = var.github_repo
        }
        env {
          name  = "CANAL_INBOX"
          value = var.canal_inbox
        }
        env {
          name  = "JANELA_DIAS"
          value = tostring(var.janela_dias)
        }
        env {
          name = "SLACK_BOT_TOKEN"
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.slack.secret_id
              version = "latest"
            }
          }
        }
        env {
          name = "GITHUB_PAT"
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.github.secret_id
              version = "latest"
            }
          }
        }
      }
    }
  }

  depends_on = [
    google_secret_manager_secret_iam_member.slack,
    google_secret_manager_secret_iam_member.github,
  ]
}

# ---------------------------------------------------------------------------
# Agendamento
# ---------------------------------------------------------------------------

resource "google_cloud_run_v2_job_iam_member" "invocar" {
  name     = google_cloud_run_v2_job.job.name
  location = google_cloud_run_v2_job.job.location
  role     = "roles/run.invoker"
  member   = "serviceAccount:${google_service_account.job.email}"
}

# sem isso o Scheduler nao consegue emitir token como a SA acima
resource "google_service_account_iam_member" "scheduler_token" {
  service_account_id = google_service_account.job.name
  role               = "roles/iam.serviceAccountTokenCreator"
  member             = "serviceAccount:service-${data.google_project.this.number}@gcp-sa-cloudscheduler.iam.gserviceaccount.com"
}

resource "google_cloud_scheduler_job" "cron" {
  name             = local.nome
  region           = var.region
  schedule         = var.cron
  time_zone        = "America/Sao_Paulo"
  attempt_deadline = "320s"

  http_target {
    http_method = "POST"
    uri         = "https://${var.region}-run.googleapis.com/apis/run.googleapis.com/v1/namespaces/${var.project_id}/jobs/${google_cloud_run_v2_job.job.name}:run"

    oauth_token {
      service_account_email = google_service_account.job.email
    }
  }

  depends_on = [
    google_project_service.apis,
    google_cloud_run_v2_job_iam_member.invocar,
    google_service_account_iam_member.scheduler_token,
  ]
}
