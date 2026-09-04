output "service_account" {
  value       = google_service_account.job.email
  description = "identidade do job"
}

output "imagem" {
  value       = local.imagem
  description = "tag que o deploy.ps1 builda e envia"
}

output "regiao" {
  value       = var.region
  description = "usado pelo deploy.ps1"
}

output "job" {
  value       = local.nome
  description = "nome do Cloud Run Job"
}

output "rodar_agora" {
  value       = "gcloud run jobs execute ${google_cloud_run_v2_job.job.name} --region ${var.region} --project ${var.project_id}"
  description = "disparo manual, sem esperar o cron"
}

output "ver_log" {
  value       = "gcloud beta run jobs logs tail ${google_cloud_run_v2_job.job.name} --region ${var.region} --project ${var.project_id}"
  description = "log ao vivo da ultima execucao"
}
