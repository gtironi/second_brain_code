<#
.SYNOPSIS
    Builda a imagem e aplica a infra.

.DESCRIPTION
    Primeira vez, use -Bootstrap: existe um ovo-e-galinha (o Cloud Run Job nao
    pode ser criado sem uma imagem, e a imagem nao pode subir sem o Artifact
    Registry). O -Bootstrap cria so o registry, builda, e so entao aplica o resto.

    Depois disso, rode sem flag nenhuma pra publicar uma versao nova.

.EXAMPLE
    .\deploy.ps1 -Bootstrap    # primeira vez
    .\deploy.ps1               # deploys seguintes
#>
param([switch]$Bootstrap)

$ErrorActionPreference = "Stop"
$raiz = $PSScriptRoot
$infra = Join-Path $raiz "infra"

function Executar($descricao, [scriptblock]$bloco) {
    Write-Host "`n==> $descricao" -ForegroundColor Cyan
    & $bloco
    if ($LASTEXITCODE -ne 0) { throw "falhou: $descricao (exit $LASTEXITCODE)" }
}

if (-not (Test-Path (Join-Path $infra "terraform.tfvars"))) {
    throw "crie o infra\terraform.tfvars a partir do terraform.tfvars.example primeiro"
}

Executar "terraform init" { terraform -chdir="$infra" init -input=false }

if ($Bootstrap) {
    Executar "criando APIs e Artifact Registry" {
        terraform -chdir="$infra" apply -input=false -auto-approve `
            -target=google_project_service.apis `
            -target=google_artifact_registry_repository.repo
    }
}

# O apply com -target poda os outputs, entao lemos a tag direto da config.
$imagem = ("local.imagem" | terraform -chdir="$infra" console) -replace '"', ''
$imagem = $imagem.Trim()
if (-not $imagem) { throw "nao consegui ler local.imagem" }
Write-Host "imagem: $imagem"

Executar "build + push (Cloud Build)" {
    gcloud builds submit (Join-Path $raiz "app") --tag $imagem
}

Executar "terraform apply" {
    terraform -chdir="$infra" apply -input=false -auto-approve
}

# O Cloud Run fixa o digest da imagem quando o job e criado/atualizado. Como o
# terraform apply nao muda nada quando so o conteudo da tag :latest mudou, forcamos
# o job a re-resolver — senao a execucao seguinte roda o codigo velho.
$regiao = terraform -chdir="$infra" output -raw regiao
$job = terraform -chdir="$infra" output -raw job
Executar "apontando o job pro digest novo" {
    gcloud run jobs update $job --image $imagem --region $regiao
}

$servico = terraform -chdir="$infra" output -raw servico_eventos
Executar "apontando o servico de eventos pro digest novo" {
    gcloud run services update $servico --image $imagem --region $regiao
}

Write-Host "`nPronto." -ForegroundColor Green
terraform -chdir="$infra" output
