# ✨Nunca mais perca Stories do Instagram!

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/downloads/)
[![Cross-platform Runtime](https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS-green.svg)](https://github.com/devlucascardoso/monitor-instagram)

> 🇺🇸 [Read in English](README.md)

**Nunca perca outro story do seu influencer favorito.** Automatize downloads anonimos e seguros direto para o seu computador — com deduplicacao, retries, relatorios e alertas opcionais via Telegram/SMTP.

⚠️ **Aviso importante:** Esta ferramenta usa servicos de terceiros (anonyig, storynavigation, sssinstagram, instasaved) que nao sao APIs oficiais do Instagram. Use por sua conta e risco. Isso pode violar os Termos de Uso do Instagram. Nao nos responsabilizamos por banimentos ou problemas. Use com cuidado!

✅ **Privacidade & local-first:** Nao precisa de login no Instagram (download anonimo via providers de terceiros). Nao armazenamos credenciais nem dados pessoais. Tudo roda localmente e as midias baixadas ficam no seu computador. **Apenas perfis publicos** (por enquanto).

![Monitor Instagram Local Web UI](docs/assets/ui-home.png)

## Quick Start 🚀

### 1. Instalar

Voce precisa de Python 3.11+ e PowerShell (Windows) ou cron (Linux/macOS).

```bash
# Create virtual environment
git clone https://github.com/devlucascardoso/monitor-instagram.git
cd monitor-instagram
python -m venv .venv
source .venv/bin/activate  # On Windows: .\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
playwright install chromium
```

### 2. Configurar

Copie e edite o arquivo de configuracao:

```bash
cp examples/config.example.json config.json
# Edit config.json: add your favorite profiles in "profiles": ["username1", "username2"]
```

Exemplo de perfis:

```json
{
  "profiles": ["cristiano", "leomessi", "neymarjr", "k.mbappe"],
  "categories": ["stories"]
}
```

MVP opcional de posts recentes:

```json
{
  "profiles": ["fallback_profile"],
  "categories": ["stories", "posts"],
  "category_profiles": {
    "stories": ["cristiano", "leomessi"],
    "posts": "all"
  },
  "posts": {
    "enabled": true,
    "lookback_days": 3,
    "max_pages": 1,
    "max_items_per_profile": 30
  }
}
```

Formato recomendado (config v2):

```json
{
  "version": 2,
  "profiles": [
    {"username": "cristiano", "stories": true, "posts": true},
    {"username": "leomessi", "stories": true, "posts": false}
  ],
  "posts": {
    "lookback_days": 3,
    "max_items_per_profile": 30
  }
}
```

Migre uma configuracao existente com:

```bash
monitor-instagram config migrate --input config.json --output config.v2.json
```

Opcional: configure alertas (Telegram, email) no arquivo `.env`:

```bash
cp examples/.env.example .env
# Fill in your tokens/emails
```

### 3. Executar

Executar uma vez:

```bash
python -m monitor_instagram.cli run --config config.json
```

Ou agendar automaticamente:

```bash
# Windows PowerShell
powershell -ExecutionPolicy Bypass -File .\run_stories_job.ps1

# Linux/macOS: Use cron or run directly
python -m monitor_instagram.cli run --config config.json
```

## Features ✨

- **Stories, Posts, Reels e Destaques**: fallback multi-provider (`storynavigation`, `sssinstagram`, `anonyig`, `instasaved`) com estado isolado por categoria e metadados em JSON.
- **Painel Web Local**: interface de 3 abas (`scripts/curar_midia.py`) com **Biblioteca** (curadoria Split-View), **Diagnóstico** (disponibilidade dos providers e erros recentes) e **Perfis / Config v2**.
- **Saúde e Status dos Providers**: `monitor-instagram status` exibe os totais de `stories`, `posts`, `reels` e `highlights` e o percentual de disponibilidade de cada provider.
- 📥 **Downloads automaticos**: baixa novos stories automaticamente.
- 🔄 **Deduplicacao**: sem duplicatas.
- 📊 **Relatorios & logs**: resumos detalhados por execucao.
- 🔔 **Notificacoes**: alertas via Telegram/SMTP.
- 🛡️ **Retries & locks**: lida com falhas de forma resiliente.
- 📅 **Agendamento**: configure e esquece.
- 🌐 **Cross-platform**: funciona em Windows, Linux, macOS.

## Configuracoes populares (exemplos) ⚡

### 1) Loop "always on" (baixar o mais rapido possivel)

Roda para sempre e checa a cada 60 segundos (use um intervalo maior se quiser ser mais conservador):

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\windows\run_stories_job_loop.ps1 -IntervalSeconds 60 -WrapperArgs @("-EnvFile",".env")
```

### 2) Rodar a cada 1 hora (simples e confiavel)

Use o Task Scheduler do Windows (recomendado) ou rode manualmente:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\windows\register_stories_task.ps1 -Schedule Hourly -HourlyIntervalHours 1 -Force
```

### 3) Alertas no Telegram

Copie o `.env` e preencha as variaveis do Telegram. Voce tambem pode habilitar **alertas individuais para cada novo story baixado com sucesso** (recomendado se voce roda em loop / quase em tempo real).

```bash
cp examples/.env.example .env
```

### 4) Painel Web Local (Biblioteca, Diagnóstico e Perfis)

Abra o painel web local amigável (Home com bolinhas de perfis, página do perfil, Triagem Split-View, editor de Perfis/Config v2 e Diagnóstico):

```bash
# Windows (1 clique, prepara .venv na primeira execução):
.\start.bat

# Linux / macOS:
./start.sh

# Ou direto pela CLI:
monitor-instagram ui
# Opcional: --port 8765 --no-browser
```

## Documentacao avancada 📖

Para setup detalhado, troubleshooting e todas as opcoes de configuracao, veja [docs/DOCS.md](docs/DOCS.md).

## Contribuindo 🤝

Veja [docs/CONTRIBUTING.md](docs/CONTRIBUTING.md) para setup de desenvolvimento e guidelines.

## Licenca 📄

[MIT](LICENSE)
