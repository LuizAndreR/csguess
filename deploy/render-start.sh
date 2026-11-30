#!/bin/sh
set -eu

# O plano Free não oferece pre-deploy nem shell remoto.
# Use uma conexão direta do Neon para migrations, quando fornecida.
if [ -n "${DATABASE_URL_DIRECT:-}" ]; then
    DATABASE_URL="$DATABASE_URL_DIRECT" python manage.py migrate --noinput
else
    python manage.py migrate --noinput
fi

# O disco efêmero perde o cache ao suspender/reiniciar. Recria os PNGs protegidos.
if ! python manage.py fetch_team_logos --delay 0; then
    printf '%s\n' 'Algumas logos não foram baixadas; consulte os logs do downloader.' >&2
fi
if ! python manage.py ensure_daily_challenge; then
    printf '%s\n' 'Algum modo ainda não tem candidatos; carregue os dados no Neon.' >&2
fi
exec gunicorn config.wsgi:application --bind "0.0.0.0:${PORT:-10000}" \
    --workers 1 --threads 2 --access-logfile - --error-logfile - --timeout 60
