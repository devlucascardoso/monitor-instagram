#!/bin/bash

# Caminho absoluto para o script Python
SCRIPT_PATH="/home/ubuntu/instagram_downloader.py"
LOG_PATH="/home/ubuntu/instagram_downloader.log"

# Comando cron para rodar todo dia às 20:00 (Brasília)
# Considerando que o servidor pode estar em UTC (Brasília é UTC-3)
# 20:00 Brasília = 23:00 UTC
# Ajuste conforme o fuso horário do sistema

CRON_JOB="0 23 * * * /usr/bin/python3 $SCRIPT_PATH >> $LOG_PATH 2>&1"

# Adicionar ao crontab se não existir
(crontab -l 2>/dev/null | grep -F "$SCRIPT_PATH") || (crontab -l 2>/dev/null; echo "$CRON_JOB") | crontab -

echo "Agendamento configurado: Todo dia às 23:00 UTC (20:00 Brasília)."
