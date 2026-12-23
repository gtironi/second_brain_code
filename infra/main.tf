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

# ---------------------------------------------------------------------------
# Segredos: GitHub, Slack e DeepSeek. O modelo nao usa mais Vertex/Gemini:
# transcricao e texto vao para a API do DeepSeek com a chave abaixo.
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

# signing secret do Slack: usado so pelo servico de eventos pra validar o webhook
resource "google_secret_manager_secret" "signing" {
  secret_id = "${local.nome}-slack-signing"
  replication {
    auto {}
  }
  depends_on = [google_project_service.apis]
}

resource "google_secret_manager_secret_version" "signing" {
  secret      = google_secret_manager_secret.signing.id
  secret_data = var.slack_signing_secret
}

resource "google_secret_manager_secret_iam_member" "signing" {
  secret_id = google_secret_manager_secret.signing.id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.job.email}"
}

resource "google_secret_manager_secret" "deepseek" {
  secret_id = "${local.nome}-deepseek"
  replication {
    auto {}
  }
  depends_on = [google_project_service.apis]
}

resource "google_secret_manager_secret_version" "deepseek" {
  secret      = google_secret_manager_secret.deepseek.id
  secret_data = var.deepseek_api_key
}

resource "google_secret_manager_secret_iam_member" "deepseek" {
  secret_id = google_secret_manager_secret.deepseek.id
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
          name  = "DEEPSEEK_MODEL"
          value = var.deepseek_model
        }
        env {
          name  = "DEEPSEEK_REASONING_EFFORT"
          value = var.deepseek_reasoning_effort
        }
        env {
          name  = "TETO_TOKENS_MES"
          value = tostring(var.teto_tokens_mes)
        }
        env {
          name = "DEEPSEEK_API_KEY"
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.deepseek.secret_id
              version = "latest"
            }
          }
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
          name  = "CANAL_TOEFL"
          value = var.canal_toefl
        }
        env {
          name  = "CANAL_DIARIO"
          value = var.canal_diario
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
    google_secret_manager_secret_iam_member.deepseek,
  ]
}

# ---------------------------------------------------------------------------
# Servico de eventos: so a correcao do TOEFL em tempo real. Mesma imagem do job,
# entrypoint diferente. Publico (o Slack precisa alcancar) e protegido pela
# verificacao de assinatura no codigo. cpu_idle=false porque a correcao roda numa
# thread depois do ack — sem isso o Cloud Run corta a CPU apos a resposta.
# min_instance_count=0 mantem o scale-to-zero: nada rodando 24h.
# ---------------------------------------------------------------------------

resource "google_cloud_run_v2_service" "eventos" {
  name                = "${local.nome}-eventos"
  location            = var.region
  deletion_protection = false

  template {
    service_account = google_service_account.job.email

    scaling {
      min_instance_count = 0
      max_instance_count = 4
    }

    containers {
      image   = local.imagem
      command = ["python"]
      args    = ["eventos.py"]

      resources {
        limits = {
          cpu    = "1"
          memory = "512Mi"
        }
        cpu_idle          = false
        startup_cpu_boost = true
      }

      env {
        name  = "TZ"
        value = "America/Sao_Paulo"
      }
      env {
        name  = "DEEPSEEK_MODEL"
        value = var.deepseek_model
      }
      env {
        name  = "DEEPSEEK_REASONING_EFFORT"
        value = var.deepseek_reasoning_effort
      }
      env {
        name = "DEEPSEEK_API_KEY"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.deepseek.secret_id
            version = "latest"
          }
        }
      }
      env {
        name  = "CANAL_TOEFL"
        value = var.canal_toefl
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
        name = "SLACK_SIGNING_SECRET"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.signing.secret_id
            version = "latest"
          }
        }
      }
    }
  }

  depends_on = [
    google_secret_manager_secret_iam_member.slack,
    google_secret_manager_secret_iam_member.signing,
    google_secret_manager_secret_iam_member.deepseek,
  ]
}

# o Slack nao autentica por IAM; a assinatura no codigo e a protecao
resource "google_cloud_run_v2_service_iam_member" "eventos_publico" {
  name     = google_cloud_run_v2_service.eventos.name
  location = google_cloud_run_v2_service.eventos.location
  role     = "roles/run.invoker"
  member   = "allUsers"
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
