# NOTES

## Missao Atual (Stories-Only)
- Objetivo operacional: nao perder stories de perfis monitorados em execucoes recorrentes.
- Escopo ativo no runtime: somente `stories`.
- Fluxos legados de `posts/reels/highlights` foram isolados em `legacy_non_story.py` e estao desativados.

## Estado Atual de Desenvolvimento
- `instagram_downloader.py` foi reestruturado para missao principal stories:
  - Extracao multi-provider: `instasaved` + `anonyig`.
  - Dedupe por fingerprint estavel + estado persistido em `state/*_stories_seen.json`.
  - Download robusto com retry/backoff para status transientes (429/5xx) e validacao de URL.
  - Lock de execucao para evitar concorrencia entre runs.
  - Logging estruturado em arquivo e console.
  - Relatorio JSON por execucao em `runs/logs/stories_run_*.json`.
- Config atualizado com parametros operacionais (`extract_retries`, `operational.lock_*`).

## Validacao Mais Recente
- Compilacao: `python -m py_compile instagram_downloader.py` -> OK.
- Testes: `python -m pytest -q` -> `4 passed, 1 skipped`.
- Execucao real (2026-02-22): download efetivo de stories em ambos perfis configurados.
  - Resultado observado: `extraidos=40`, `novos=40`, `falhas=0`.

## Riscos Residuais
- Dependencia de provedores nao oficiais (mudancas de HTML/API podem quebrar extracao).
- Smoke test de provider externo depende de rede e pode oscilar.
- Ainda faltam testes automatizados de resiliencia (timeout/retry/lock/state corrupto) em profundidade.

## Proximos Passos Naturais
1. Hardening de operacao diaria:
   - Executar via wrapper `run_stories_job.ps1` com retry/backoff (3 tentativas: 30s/90s).
   - Agendar no Windows com `register_stories_task.ps1` (2 horarios fixos ou modo horario).
   - Alertas operacionais: falha de execucao (exit code != 0), `failed_downloads > 0`, e streak de `extracted = 0`.
2. Observabilidade:
   - Consolidar metricas por dia/perfil/provedor.
   - Dash simples ou sumario diario em arquivo/telegram/email.
3. Testabilidade:
   - Incluir testes de integracao com fixtures de payload HTML/JSON.
   - Cobrir lock stale, corrupcao de state e dedupe cross-provider.
4. Higiene de codebase:
   - Extrair modulos (`extractors.py`, `download.py`, `state.py`, `report.py`).
   - Manter `legacy_non_story.py` fora do caminho principal ate nova fase.

## Critério de Pronto da Missao Atual
- Considerar a missao validada quando houver 7 dias corridos sem falha silenciosa e sem duplicacao de stories ja vistos, respeitando o agendamento ativo no Task Scheduler.

## Operacao (Windows)
- Setup de config local:
  - `Copy-Item .\config.example.json .\config.json` (edite os perfis localmente)
- Setup opcional de variaveis via `.env` (recomendado):
  - `Copy-Item .\.env.example .\.env`
  - Edite `.env` com heartbeat/alertas.
- Execucao manual do wrapper:
  - `powershell -ExecutionPolicy Bypass -File .\run_stories_job.ps1`
- Registro da task (modo horario, 1h):
  - `powershell -ExecutionPolicy Bypass -File .\register_stories_task.ps1 -Schedule Hourly -HourlyIntervalHours 1 -Force`
- Registro da task (2x ao dia, exemplo):
  - `powershell -ExecutionPolicy Bypass -File .\register_stories_task.ps1 -Force`
- Trigger imediato ao ligar/logar:
  - O script de registro adiciona `At logon` por padrao (`AddLogonTrigger=true`).
  - Para desativar: `powershell -ExecutionPolicy Bypass -File .\register_stories_task.ps1 -AddLogonTrigger:$false -Force`
- Variaveis de alerta (opcional):
  - Telegram: `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`
  - SMTP: `SMTP_HOST`, `SMTP_PORT`, `SMTP_FROM`, `SMTP_TO`, `SMTP_USER`, `SMTP_PASS`, `SMTP_USE_SSL`
- Heartbeat externo (opcional, recomendado):
  - Base URL: `HEARTBEAT_URL` (ou `HEALTHCHECKS_PING_URL`)
  - O valor de `HEARTBEAT_URL` para Healthchecks e a URL completa com UUID: `https://hc-ping.com/<seu-uuid>`
  - URLs customizadas (opcional): `HEARTBEAT_START_URL`, `HEARTBEAT_SUCCESS_URL`, `HEARTBEAT_FAIL_URL`
  - `start` opcional: `HEARTBEAT_SEND_START=true`
- Observability (opcional via `config.json`):
  - `observability.daily_summary.enabled`: gera consolidado diario em `runs/daily`.
  - `observability.daily_summary.backfill_on_start`: preenche dias anteriores sem resumo.
  - `observability.daily_digest.enabled`: envia resumo diario por Telegram/SMTP.
  - `observability.daily_digest.send_at_hour`: hora local para envio unico do digest (ex.: `22`).

## Hardening Implementado (2026-02-22)
- Script `run_stories_job.ps1` criado com:
  - Retry/backoff (3 tentativas por padrao, 30s/90s).
  - Log proprio em `runs/job_logs/stories_job_YYYYMMDD.log`.
  - Leitura do relatorio `stories_run_*.json` para regras de alerta.
  - Estado de streak em `state/stories_job_state.json`.
  - Heartbeat externo minimo: `success` no fim, `fail` em erro, `start` opcional.

## Observabilidade Implementada (A+B)
- Consolidado diario local:
  - Arquivos em `runs/daily/stories_daily_YYYY-MM-DD.json` e `.csv`.
  - Agregacao por total, perfil, provedor e perfil+provedor.
- Backfill automatico:
  - No inicio do job, reconstroi resumos de dias anteriores (janela configuravel) quando faltarem arquivos diarios.
- Digest diario:
  - Envio 1x/dia (hora configuravel) via canais configurados (`telegram`/`smtp`).
  - Evita duplicidade de envio no mesmo dia via estado em `state/stories_daily_digest_state.json`.
- Refactor:
  - Funcoes de observabilidade movidas para `observability.ps1`; `run_stories_job.ps1` ficou focado em orquestracao.
- Script `register_stories_task.ps1` criado para agendar:
  - Task `MonitorInstagramStories` com suporte a triggers diarios fixos ou modo horario.
  - Configuracao para ignorar instancia concorrente e opcao de wake.
- Reforco de dedupe no runtime `stories`:
  - Fingerprint prioriza `pk` da story (quando disponivel) e URL canonica.
  - Compatibilidade com fingerprint legado para nao quebrar `seen` existente.
  - Dedupe cross-provider (`instasaved` + `anonyig`) reduz duplicacao no mesmo run.

## Modularizacao (2026-02-23)
- Runtime dividido em modulos para manutencao mais segura:
  - `config_runtime.py` (config e validacao)
  - `state_store.py` (estado `seen` + lock)
  - `download.py` (download e extensao de arquivo)
  - `reporting.py` (logger, stats, relatorio)
  - `extractors/common.py` (normalizacao/fingerprint/dedupe)
  - `extractors/instasaved.py` e `extractors/anonyig.py` (provedores)
  - `main.py` (orquestracao da execucao)
- `instagram_downloader.py` mantido como facade de compatibilidade (`main()` + wrappers legados).
