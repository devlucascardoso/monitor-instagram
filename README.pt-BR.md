# monitor-instagram (stories-only)

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

> 🇺🇸 [Read in English](README.md)

Automacao focada em **nao perder stories** de perfis selecionados, com dedupe, retry, lock de execucao, relatorios e agendamento no Windows.

## Escopo atual

- Missao ativa: `stories` apenas.
- Fluxos de `posts/reels/highlights` estao isolados e fora do caminho principal.
- Politica de retencao: **append-only** (`downloads` + `seen`).
  - Nao apaga stories locais automaticamente.
  - Nao sincroniza exclusao com Instagram.

## Como funciona (resumo)

1. Extrai stories com providers configurados (`instasaved`, `anonyig`).
2. Dedupe por fingerprint estavel + estado persistido em `state/*_stories_seen.json`.
3. Baixa apenas midias novas.
4. Gera log (`runs/logs/stories_run_*.log`) e relatorio JSON (`runs/logs/stories_run_*.json`).
5. Wrapper (`run_stories_job.ps1`) aplica retry/backoff, alertas e heartbeat opcional.

## Requisitos

- Windows + PowerShell
- Python 3.12+ (recomendado)
- Dependencias em `requirements.txt`

Instalacao:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
playwright install chromium
```

## Setup local

1. Config de runtime:

```powershell
Copy-Item .\config.example.json .\config.json
```

Edite `config.json` com os perfis monitorados.

Campos uteis para alertas:

- `alerts.language`: `pt-BR` (default) ou `en-US`
- `alerts.include_debug`: adiciona `reason/severity` na mensagem quando `true`
- `alerts.quiet_hours`: silencia severidades nao-criticas em janela configurada
- `alerts.channels.telegram.min_severity`: severidade minima do Telegram (default `warning`)
- `alerts.channels.smtp.min_severity`: severidade minima do SMTP (default `critical`)
- `alerts.events.new_stories.enabled`: quando `true`, envia alerta `info` por run que baixar novos stories (lista perfis se `include_profiles=true`; limiar via `min_downloaded`)
- `observability.daily_digest.catchup_days`: reenvia digests diários perdidos por ate N dias anteriores se o host estava offline na hora agendada (default `2`)

Campos uteis de observabilidade:

- `observability.daily_digest`: resumo diario
- `observability.weekly_digest`: resumo semanal (tendencia + uso de disco)

2. Variaveis opcionais (`.env`):

```powershell
Copy-Item .\.env.example .\.env
```

Preencha apenas o que usar:

- Heartbeat: `HEARTBEAT_URL` (+ `HEARTBEAT_SEND_START` opcional)
- Telegram: `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`
- SMTP: `SMTP_HOST`, `SMTP_FROM`, `SMTP_TO`, etc.

## Execucao manual

Direto no runtime Python:

```powershell
python instagram_downloader.py
```

Via wrapper (recomendado para operacao):

```powershell
powershell -ExecutionPolicy Bypass -File .\run_stories_job.ps1
```

Executar em 2º plano sem mostrar janela de console (processo em background; logs continuam em `runs/job_logs`):

```powershell
wscript .\run_stories_job_silent.vbs
```

Loop continuo (modo “ghosting”, executa repetidamente):

```powershell
powershell -ExecutionPolicy Bypass -File .\run_stories_job_loop.ps1 -IntervalSeconds 1800 -WrapperArgs @("-EnvFile",".env")
```

Status rapido (sem abrir logs manualmente):

```powershell
python -m instagram_downloader status
python -m instagram_downloader status --json
```

### Parametros principais (`run_stories_job.ps1`)

| Parametro | Default | Descricao |
|-----------|---------|-----------|
| `-MaxAttempts` | `3` | Tentativas de retry do Python |
| `-BackoffSeconds` | `30,90` | Backoff entre tentativas |
| `-ZeroExtractedConsecutiveAlertThreshold` | `3` | Alerta apos N runs seguidas com `extracted=0` |
| `-MinFreeBytes` | `2GB` | Guard rail: aborta cedo com alerta `DISCO_QUASE_CHEIO` se o espaco livre ficar abaixo disso |

## Agendamento (Task Scheduler)

As tasks registradas pelo wrapper usam `-WindowStyle Hidden`, entao as execucoes nao exibem janela de console quando disparadas.

Registrar task 2x/dia (default: 10:00 e 22:00) + logon:

```powershell
powershell -ExecutionPolicy Bypass -File .\register_stories_task.ps1 -Force
```

Registrar task horaria (ex.: a cada 1h) + logon:

```powershell
powershell -ExecutionPolicy Bypass -File .\register_stories_task.ps1 -Schedule Hourly -HourlyIntervalHours 1 -Force
```

Registrar sem trigger de logon:

```powershell
powershell -ExecutionPolicy Bypass -File .\register_stories_task.ps1 -AddLogonTrigger:$false -Force
```

### Parametros principais (`register_stories_task.ps1`)

- `-TaskName` (default `MonitorInstagramStories`)
- `-WrapperPath` (default `.\run_stories_job.ps1`)
- `-Schedule` (`TwiceDaily|Hourly`)
- `-AtTimes` (ex.: `10:00,22:00`, usado em `TwiceDaily`)
- `-HourlyIntervalHours` (1..23, usado em `Hourly`)
- `-AddLogonTrigger` (`$true/$false`)
- `-WakeToRun` (switch)
- `-Force` (sobrescreve task existente)

## Observabilidade e status

### Relatorio por run

Arquivo: `runs/logs/stories_run_YYYYMMDD_HHMMSS.json`

Inclui:

- Totais (`extracted`, `downloaded`, `skipped_seen`, `failed_downloads`)
- `profile_status_counts`
- Por perfil:
  - `profile_status`
  - `provider_statuses`
  - `extractor_errors`

### Status por provider

- `ok`
- `no_stories`
- `not_found`
- `timeout`
- `blocked`
- `provider_error`
- `unknown`

### Status final por perfil

- `ok`
- `no_stories`
- `not_found_confirmed`
- `provider_issue`
- `inconclusive`
- `unknown`

## Alertas operacionais (wrapper)

`run_stories_job.ps1` agrega alertas por execucao e envia uma mensagem unica (Telegram/SMTP).
As chaves internas continuam em ingles (`reason`, `profile_status`), mas a mensagem final respeita `alerts.language`.

Eventos monitorados:

- Falha de execucao (`exit code != 0`) -> `FALHA_EXECUCAO`
- Relatorio ausente/invalido -> `RELATORIO_AUSENTE` / `RELATORIO_INVALIDO`
- `failed_downloads > 0` -> `DOWNLOADS_COM_FALHA`
- Status critico por perfil (`not_found_confirmed` ou `provider_issue`) -> `PROFILE_STATUS_CRITICO`
- Streak de `extracted=0` atingiu limite -> `ZERO_EXTRACTED_CONSECUTIVO`

Template de alerta:

- Titulo com severidade
- `Impacto`
- `Proxima acao`
- `Detalhe`

Politicas de entrega:

- `quiet_hours` para suprimir severidade configurada durante a janela
- filtro por canal via `alerts.channels.<canal>.min_severity`

Digests:

- `daily_digest`: resumo diario
- `weekly_digest`: resumo semanal com tendencia de novos/falhas e uso de disco

## Troubleshooting rapido

### 1) Muitos `502` em download

- O runtime ja faz retry/backoff no download.
- O wrapper tambem faz retry da execucao completa.
- Verifique no job log:
  - `runs/job_logs/stories_job_YYYYMMDD.log`
- Se recorrente, mantenha provider fallback ativo em `provider_preference`.

### 2) `extraidos=0` com stories visiveis

- Verifique `profile_status` e `provider_statuses` no JSON da run.
- Interpretacao rapida:
  - `no_stories`: providers nao viram stories
  - `provider_issue`: falha tecnica em todos providers
  - `not_found_confirmed`: username possivelmente incorreto/inexistente
  - `inconclusive`: resultados mistos

### 3) Lock orfao

- O wrapper tenta limpar lock orfao automaticamente antes da execucao.
- Arquivo de lock default: `state/.stories_downloader.lock`
- Mensagens no log:
  - `Lock orfao removido`
  - `Lock ativo detectado`

### 4) Retries do job

- Defaults do wrapper:
  - `MaxAttempts=3`
  - `BackoffSeconds=30,90`
- Exemplo custom:

```powershell
powershell -ExecutionPolicy Bypass -File .\run_stories_job.ps1 -MaxAttempts 4 -BackoffSeconds 20,60,120
```

## Estrutura relevante

- `main.py`: orquestracao do runtime stories
- `extractors/`: providers + normalizacao
- `download.py`: download/retry/validacao de midia
- `state_store.py`: estado seen + lock
- `reporting.py`: logs e relatorios
- `scripts/windows/run_stories_job.ps1`: implementacao operacional (retry/alerta/heartbeat)
- `scripts/windows/register_stories_task.ps1`: implementacao de provisionamento do Task Scheduler
- `scripts/windows/observability.ps1`: resumo diario/semanal
- `run_stories_job.ps1`, `register_stories_task.ps1`, `observability.ps1`: wrappers de compatibilidade na raiz

## Desenvolvimento

Executar testes:

```powershell
python -m pytest -q
```

Smoke tests de provider sao opt-in:

- `RUN_SMOKE=1` (anonyig)
- `RUN_SMOKE_INSTASAVED=1` (instasaved)

## Seguranca de versionamento

Arquivos locais/sensiveis nao devem ir para o git:

- `config.json`
- `.env`
- `downloads/`, `runs/`, `state/`

Use:

- `config.example.json`
- `.env.example`
