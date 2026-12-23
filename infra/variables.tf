variable "project_id" {
  type        = string
  description = "projeto GCP com billing ativo (onde o credito Google vai ser queimado)"
}

variable "region" {
  type        = string
  default     = "us-central1"
  description = "regiao do Cloud Run, do Artifact Registry e do Vertex AI"
}

variable "cron" {
  type        = string
  default     = "0 8-23 * * *"
  description = "de hora em hora, das 8h as 23h (horario de Sao Paulo)"
}

variable "github_repo" {
  type        = string
  description = "vault do Obsidian no GitHub, no formato owner/repo"
}

variable "github_pat" {
  type        = string
  sensitive   = true
  description = "PAT fine-grained com Contents: read/write SO nesse repo"
}

variable "slack_bot_token" {
  type        = string
  sensitive   = true
  description = "Bot User OAuth Token do Slack app (xoxb-...)"
}

variable "slack_signing_secret" {
  type        = string
  sensitive   = true
  description = "Signing Secret do Slack app (Event Subscriptions); usado pelo servico de eventos"
}

variable "canal_inbox" {
  type        = string
  default     = "notas_gerais"
  description = "canal onde o modelo decide o projeto; os outros canais viram pasta direto"
}

variable "canal_toefl" {
  type        = string
  default     = "toefl"
  description = "canal de estudo TOEFL; nao vira nota, tem correcao em tempo real"
}

variable "canal_diario" {
  type        = string
  default     = "diario"
  description = "canal de registro diario; audio vira append em atividades/YYYY-MM.md"
}

variable "canal_alerta" {
  type        = string
  default     = "notas_gerais"
  description = "canal do Slack onde chega o aviso unico de teto de custo atingido"
}

variable "gemini_model" {
  type        = string
  default     = "gemini-2.5-flash-lite"
  description = "modelo Gemini via Vertex AI para transcricao"
}

variable "gcp_location" {
  type        = string
  default     = "global"
  description = "location do Vertex AI (global funciona para 2.5 e 3.5 Flash-Lite)"
}

variable "teto_custo_brl" {
  type        = number
  default     = 20.0
  description = "teto mensal estimado em reais; ao atingir, o job trava e avisa no Slack uma vez"
}

variable "usd_brl" {
  type        = number
  default     = 5.5
  description = "cambio USD->BRL usado so na estimativa de custo"
}

variable "janela_dias" {
  type        = number
  default     = 7
  description = "ate quantos dias pra tras varrer o historico dos canais"
}
