#!/usr/bin/env bash
#
# Builda a imagem e aplica a infra (equivalente Linux/macOS do deploy.ps1).
#
# Primeira vez, use --bootstrap: existe um ovo-e-galinha (o Cloud Run Job/Service
# nao sobe sem imagem, e a imagem nao sobe sem o Artifact Registry). O --bootstrap
# cria so o registry, builda, e so entao aplica o resto.
#
# Depois disso, rode sem flag pra publicar uma versao nova.
#
# Exemplos:
#   ./deploy.sh --bootstrap   # primeira vez
#   ./deploy.sh               # deploys seguintes
set -euo pipefail

bootstrap=0
case "${1:-}" in
  --bootstrap|-b) bootstrap=1 ;;
esac

raiz="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
infra="$raiz/infra"

run() {
  echo ""
  echo "==> $1"
  shift
  "$@"
}

if [[ ! -f "$infra/terraform.tfvars" ]]; then
  echo "crie o infra/terraform.tfvars a partir do terraform.tfvars.example primeiro" >&2
  exit 1
fi

run "terraform init" terraform -chdir="$infra" init -input=false

if [[ "$bootstrap" == 1 ]]; then
  run "criando APIs e Artifact Registry" \
    terraform -chdir="$infra" apply -input=false -auto-approve \
      -target=google_project_service.apis \
      -target=google_artifact_registry_repository.repo
fi

# O apply com -target poda os outputs, entao lemos a tag direto da config.
imagem="$(echo 'local.imagem' | terraform -chdir="$infra" console 2>/dev/null | tr -d '"' | tr -d '\r')"
echo "imagem: $imagem"

run "build + push (Cloud Build)" gcloud builds submit "$raiz/app" --tag "$imagem"

run "terraform apply" terraform -chdir="$infra" apply -input=false -auto-approve

# O Cloud Run fixa o digest da imagem quando o recurso e criado/atualizado. Como o
# terraform apply nao muda nada quando so o conteudo da tag :latest mudou, forcamos
# o job e o servico a re-resolver — senao a execucao seguinte roda o codigo velho.
regiao="$(terraform -chdir="$infra" output -raw regiao)"
job="$(terraform -chdir="$infra" output -raw job)"
run "apontando o job pro digest novo" \
  gcloud run jobs update "$job" --image "$imagem" --region "$regiao"

servico="$(terraform -chdir="$infra" output -raw servico_eventos)"
run "apontando o servico de eventos pro digest novo" \
  gcloud run services update "$servico" --image "$imagem" --region "$regiao"

echo ""
echo "==> Pronto."
terraform -chdir="$infra" output