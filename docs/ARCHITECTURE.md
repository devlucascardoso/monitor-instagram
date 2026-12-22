# Architecture Notes

## Current Mission & Scope
- Operational goal: avoid missing public content from monitored Instagram profiles in recurring local runs.
- Active categories in runtime:
  - `stories` (primary): multi-provider fallback (`anonyig` v2, `storynavigation`, `sssinstagram`, `instasaved`).
  - `posts`: recurring window via `lookback_days` (`posts.py`, `posts_runtime.py`), per-post JSON metadata, isolated `state/*_posts_seen.json`.
  - `reels`: recurring window via `lookback_days` (`reels.py`, `reels_runtime.py`), multi-provider fallback (`storynavigation`, `sssinstagram`, `anonyig`), per-reel JSON metadata, isolated `state/*_reels_seen.json`.
  - `highlights`: album-grouped downloads (`highlights.py`, `highlights_runtime.py`), multi-provider fallback (`storynavigation`, `sssinstagram`, `anonyig`), `highlight_metadata.json`, Windows-safe filenames, isolated `state/*_highlights_seen.json`.
- Config v2 (`config_v2.py`) provides a profile-centric format with `monitor-instagram config migrate`.
- Local web control panel (`scripts/curar_midia.py`, `curation_server.py`, `curation_store.py`, `curation_ui.html`) runs on `127.0.0.1` with Library, Diagnostics, and Profiles/Config v2 tabs, protected by same-origin CSRF checks and Instagram handle validation.

## Current Development State
- Runtime architecture:
  - Multi-provider stories extraction with `ProviderCircuitState` circuit breaker (`provider_circuit.py`) and redacted diagnostics (`extractors/diagnostics.py`).
  - Deduplication by stable fingerprint + persisted state in `state/*_stories_seen.json` and `state/*_posts_seen.json`.
  - Robust download with retry/backoff for transient status codes (429/5xx) and URL validation.
  - Exclusive lock file to prevent concurrent runs.
  - Structured logging to file and console, plus JSON reports in `runs/logs/stories_run_*.json`.
- `status.py` consolidates latest `stories` and `posts` metrics, storage usage, weekly trend, and per-provider availability across recent run reports.
- Config supports operational parameters (`extract_retries`, `operational.lock_*`, `operational.provider_circuit_failure_threshold`).

## Politica de Retencao de Stories
- Politica oficial: `append-only` em `downloads` + `seen`; o projeto nao apaga stories automaticamente.
- O projeto nao tenta sincronizar exclusao com Instagram: se o story sumir do perfil antes de 24h, o arquivo local permanece preservado.

## Validacao Mais Recente
- Compilacao: `python -m py_compile instagram_downloader.py` -> OK.
- Testes: `python -m pytest -q` -> `22 passed, 2 skipped`.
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

## Decisao UX OSS (Agendamento)
- Para publicacao open-source, o controle de `At logon` fica como parametro de CLI (`-AddLogonTrigger`) no `register_stories_task.ps1`.
- Motivos:
  - Fica explicito no momento certo (provisionamento da task).
  - Evita confusao de "mudei `config.json` e nada aconteceu".
  - Mantem separacao: `config.json` controla runtime; `register_stories_task.ps1` controla agendamento.
- Evolucao futura (quando houver necessidade de setup declarativo para time/CI/multiplas maquinas):
  - Suportar leitura de agendamento via config com precedencia clara: `CLI > config > default`.

## Parametros do Register Task
- Script: `register_stories_task.ps1`
- Objetivo: registrar/atualizar a task `MonitorInstagramStories` no Task Scheduler.
- Parametros disponiveis:
  - `-TaskName` (string, default `MonitorInstagramStories`): nome da task no Windows.
  - `-WrapperPath` (string, default `.\run_stories_job.ps1`): caminho do wrapper executado pela task.
  - `-Schedule` (`TwiceDaily|Hourly`, default `TwiceDaily`): modo de geracao dos triggers diarios.
  - `-AtTimes` (string[], default `10:00,22:00`): horarios `HH:mm` usados quando `-Schedule TwiceDaily`.
  - `-HourlyIntervalHours` (int, default `1`): intervalo em horas (1-23) quando `-Schedule Hourly`.
  - `-AddLogonTrigger` (bool, default `true`): adiciona trigger `At logon` para rodar ao logar/ligar.
  - `-WakeToRun` (switch, default desligado): permite wake do computador para executar a task.
  - `-Force` (switch, default desligado): substitui task existente com o mesmo nome.
- Comandos de referencia:
  - Horario 1h com logon (padrao): `powershell -ExecutionPolicy Bypass -File .\register_stories_task.ps1 -Schedule Hourly -HourlyIntervalHours 1 -Force`
  - Horario 1h sem logon: `powershell -ExecutionPolicy Bypass -File .\register_stories_task.ps1 -Schedule Hourly -HourlyIntervalHours 1 -AddLogonTrigger:$false -Force`
  - 2x ao dia (10:00 e 22:00): `powershell -ExecutionPolicy Bypass -File .\register_stories_task.ps1 -Schedule TwiceDaily -AtTimes 10:00,22:00 -Force`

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
  - **Catchup**: se o host estiver offline na hora marcada, a proxima execucao envia digests pendentes de ate `observability.daily_digest.catchup_days` dias (default 2).
- Refactor:
  - Funcoes de observabilidade movidas para `observability.ps1`; `run_stories_job.ps1` ficou focado em orquestracao.
- Script `register_stories_task.ps1` criado para agendar:
  - Task `MonitorInstagramStories` com suporte a triggers diarios fixos ou modo horario.
  - Configuracao para ignorar instancia concorrente e opcao de wake.
- Reforco de dedupe no runtime `stories`:
  - Fingerprint prioriza `pk` da story (quando disponivel) e URL canonica.
  - Compatibilidade com fingerprint legado para nao quebrar `seen` existente.
  - Dedupe cross-provider (`instasaved` + `anonyig`) reduz duplicacao no mesmo run.

## Testabilidade de Resiliencia (A+B + C complementar)
- A) Contrato por provider com fixtures:
  - `tests/test_provider_contracts.py`
  - Fixtures: `tests/fixtures/providers/*`
  - Valida parser/dedupe para `instasaved` e `anonyig` sem rede.
- B) Falha controlada:
  - `tests/test_resilience_failures.py`
  - Cobre retry de download, timeout controlado, lock stale e state corrompido.
- C) Smoke E2E complementar (opt-in):
  - `tests/test_smoke_anonyig.py` com `RUN_SMOKE=1`
  - `tests/test_smoke_instasaved.py` com `RUN_SMOKE_INSTASAVED=1`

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

## Organizacao de Scripts (2026-02-24)
- Scripts PowerShell de implementacao foram agrupados em `scripts/windows/`:
  - `scripts/windows/run_stories_job.ps1`
  - `scripts/windows/register_stories_task.ps1`
  - `scripts/windows/observability.ps1`
- Mantidos wrappers de compatibilidade na raiz para nao quebrar comandos antigos:
  - `run_stories_job.ps1`
  - `register_stories_task.ps1`
  - `observability.ps1`

## PR3 - CI/Testes Cross-Platform (2026-02-24)
- Workflow CI atualizado para matriz de sistema operacional:
  - `ubuntu-latest`
  - `windows-latest`
- `tests/test_observability_integration.py` ficou resiliente por ambiente:
  - detecta automaticamente `powershell` ou `pwsh`;
  - aplica `skip` quando PowerShell nao estiver disponivel.
- Stub de Python fake no teste agora e cross-platform:
  - `.cmd` no Windows;
  - `.sh` (executavel) em ambientes POSIX.

## Classificacao de Status (2026-02-24)
- Objetivo: remover ambiguidade de `extraidos=0` sem usar precheck externo.
- `main.py` agora classifica status por provider:
  - `ok`, `no_stories`, `not_found`, `timeout`, `blocked`, `provider_error`, `unknown`.
- `main.py` agora classifica status final por perfil:
  - `ok`, `no_stories`, `not_found_confirmed`, `provider_issue`, `inconclusive`, `unknown`.
- Regra atual:
  - `not_found_confirmed`: todos providers retornaram `not_found`.
  - `provider_issue`: todos providers falharam com status tecnico (`timeout/blocked/provider_error/unknown`).
  - `no_stories`: todos providers retornaram `no_stories`.
  - `ok`: houve extracao.
  - `inconclusive`: mistura de resultados sem consenso.
- Log por perfil ficou mais informativo:
  - `status=<profile_status>` e `provider_status=<mapa por provider>`.
- Relatorio `stories_run_*.json` recebeu novos campos por perfil:
  - `profile_status`
  - `provider_statuses`
- Totais do relatorio receberam:
  - `totals.profile_status_counts`

## Alertas Operacionais (2026-02-24)
- `run_stories_job.ps1` agora le `profile_status` do ultimo relatorio e aplica alerta adicional:
  - `PROFILE_STATUS_CRITICO` quando existir `not_found_confirmed` ou `provider_issue`.
- O job log registra resumo agregado:
  - `Resumo profile_status: <status>=<count>`.
- Estado do job (`state/stories_job_state.json`) passou a persistir:
  - `last_profile_status_counts`.

## P0 Alerting UX (2026-02-24)
- Wrapper migrou de alerta por evento para alerta agregado por run:
  - 1 mensagem por execucao com todos os eventos relevantes.
- Mensagem padronizada por severidade:
  - `critical` -> `❌`
  - `warning` -> `⚠️`
  - `info` -> `✅`
- Digest diario padronizado:
  - titulo com `📊`.
- Template orientado a acao por evento:
  - `Impacto`
  - `Acao`
  - `Detalhe`
- i18n simples aplicado:
  - `config.alerts.language = pt-BR | en-US` (default `pt-BR`)
  - `config.alerts.include_debug = true|false` (anexa `reason/severity` para debug).
- Padrao de linguagem:
  - chaves internas e status tecnicos continuam em ingles.
  - mensagem final para usuario respeita idioma configurado.

## P1 UX Operacional (2026-02-24)
- Quiet hours para alertas nao-criticos:
  - `alerts.quiet_hours.enabled`
  - `alerts.quiet_hours.start_hour`
  - `alerts.quiet_hours.end_hour`
  - `alerts.quiet_hours.silence_severities`
- Filtro de severidade por canal:
  - `alerts.channels.telegram.min_severity` (default `warning`)
  - `alerts.channels.smtp.min_severity` (default `critical`)
- Template de alerta reforcado com acao unica por linha:
  - `Proxima acao` (pt-BR)
  - `Next action` (en-US)
- Status rapido via CLI:
  - `python -m instagram_downloader status`
  - `python -m instagram_downloader status --json`
  - Exibe ultima run, streak de zero-extracted, uso de disco e tendencia semanal.
- Resumo semanal implementado:
  - `observability.weekly_digest.enabled`
  - `observability.weekly_digest.send_weekday` (0=domingo..6=sabado)
  - `observability.weekly_digest.send_at_hour`
  - `observability.weekly_digest.window_days`
  - `observability.weekly_digest.send_channels`
  - Conteudo: runs/novos/falhas da janela + top perfis + uso de disco em `downloads`.

## Cobertura de Testes Adicional (2026-02-24)
- `tests/test_profile_status_classification.py`:
  - valida mapeamento de erro -> status por provider;
  - valida resolucao de `profile_status`;
  - valida retorno de `provider_statuses` no `extract_story_items`.
- `tests/test_append_only_policy.py`:
  - valida contrato `append-only` (sem truncar `seen`);
  - valida que arquivo local preexistente nao e apagado quando story some do provider.

## Cobertura - Gate e Plano de Subida (2026-02-24)
- CI agora executa cobertura com gate minimo (`--cov-fail-under=60`) focado nos modulos de runtime:
  - `config_runtime`, `download`, `extractors`, `instagram_downloader`, `main`, `reporting`, `state_store`.
- Dependencia de coverage adicionada no ambiente de teste:
  - `pytest-cov`.

### Prioridade 1: `extractors/anonyig.py`
- Objetivo: aumentar cobertura das ramificacoes de diagnostico e fallback.
- Casos de teste recomendados:
  - payload com erro `not_found` no corpo;
  - payload com erro de bloqueio/captcha;
  - retorno por `api_items`;
  - fallback por links de DOM (`media.anonyig.com/get`);
  - caminho de excecao controlada retornando `provider_error`.
- Criterio de pronto (fase 1): elevar cobertura local do arquivo para ~55-60%.

### Prioridade 2: `download.py`
- Objetivo: cobrir fluxos de HTML fallback, descarte de arquivo pequeno e erros nao-retriaveis.
- Casos de teste recomendados:
  - resposta 200 com `text/html` + extração de `og:image`/`og:video`;
  - resposta binaria com arquivo < 1KB (deve descartar);
  - URL invalida/bloqueada;
  - erro 4xx nao-retriavel sem sucesso final;
  - excecao inesperada no fluxo de download.
- Criterio de pronto (fase 1): elevar cobertura local do arquivo para ~70%.

### Ajuste gradual do gate (apos fase 1)
- Manter gate 60 inicialmente.
- Subir para 65 quando `anonyig.py` e `download.py` atingirem os criterios da fase 1.
