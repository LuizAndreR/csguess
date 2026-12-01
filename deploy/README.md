# Render gratuito + Neon

O Django serve páginas, API e arquivos estáticos no mesmo Web Service. O Neon guarda os dados. O `render.yaml` usa o runtime Python e o plano Free; não cria banco no Render.

## 1. Criar o banco

No [Neon](https://console.neon.tech/), crie um projeto PostgreSQL 17. Escolha uma região próxima à do serviço Render. Em **Connect**, copie duas conexões do mesmo banco/branch: pooled (Connection pooling ligado) e direta (desligado). Preserve `sslmode=require` e os demais parâmetros fornecidos.

## 2. Levar os dados locais para o Neon

O banco novo começa vazio. Migrations criam tabelas, mas não cadastram jogadores. Os dados tratados estão em `data/`, separados por tabela, incluindo as fotos dos jogadores. Para atualizar o snapshot a partir do PostgreSQL local, com Docker Desktop ligado e sem `DATABASE_URL` exportada no terminal:

```bash
.venv/bin/python manage.py export_game_data --output data
```

Em um subshell, informe a conexão **direta** sem colocá-la no histórico do terminal. O processo cria as tabelas e só importa se as três tabelas do jogo estiverem vazias. Não use este procedimento para atualizar um banco já em uso.

```bash
(
  read -r -s -p 'URL direta do Neon: ' DATABASE_URL
  printf '\n'
  [ -n "$DATABASE_URL" ] || exit 1
  export DATABASE_URL
  .venv/bin/python manage.py migrate --noinput || exit 1
  .venv/bin/python manage.py shell <<'PY'
from django.core.management import call_command
from django.db import connection, transaction
from game.models import Team, Player, PlayerTeamHistory
if not connection.settings_dict['HOST'].endswith('.neon.tech'):
    raise RuntimeError('Destino não é Neon; importação interrompida.')
with transaction.atomic():
    if any(model.objects.exists() for model in (Team, Player, PlayerTeamHistory)):
        raise RuntimeError('Banco já contém dados; importação interrompida.')
    call_command('loaddata', 'data/teams/data.json', 'data/player_photos/data.json', 'data/players/data.json', 'data/player_team_history/data.json')
print('Dados importados:', Team.objects.count(), Player.objects.count(), PlayerTeamHistory.objects.count())
PY
  [ "$?" -eq 0 ] || exit 1
  .venv/bin/python manage.py createsuperuser
)
```

Isso preserva IDs, relacionamentos, URLs e flags do snapshot. Não transfere desafios de teste, sessões ou usuários do Admin. Os JSONs de `data/` podem ser versionados; credenciais e backups completos ficam fora do Git. Para importar futuramente em banco preenchido, faça backup e planeje a atualização separadamente.

O jogador guarda `photo_id`, uma referência única à tabela de fotos, onde ficam a imagem e sua URL de origem; o Django entrega os bytes pelo site com cache HTTP. A exportação inclui as imagens em Base64. Não dependem do disco temporário do Render nem de downloads na inicialização. As logos dos times continuam no mecanismo anterior. Se já aplicou migrations no Neon, aplique novamente a nova migrations `0017_playerphoto` e `0018_player_photo_reference` antes de importar as quatro fixtures.

## 3. Criar o serviço no Render

Depois que os arquivos de deploy estiverem no seu repositório remoto, abra **New → Blueprint** no [Render](https://dashboard.render.com/) e selecione o repositório. Configure:

| Variável | Valor |
| --- | --- |
| `DATABASE_URL` | Conexão pooled do Neon |
| `DATABASE_URL_DIRECT` | Conexão direta do mesmo banco, para migrations |
| `SECRET_KEY` | Gerada pelo Blueprint; mantenha-a estável entre deploys |
| `DEBUG` | `False` |

As credenciais ficam nas variáveis do Render. Não envie `.env` nem URLs com senha ao Git. O hostname `onrender.com` é autorizado automaticamente. Para domínio próprio, configure também `ALLOWED_HOSTS` (nome sem esquema) e `CSRF_TRUSTED_ORIGINS` (URL com `https://`).

Se criar manualmente um **Web Service**, selecione **Python 3**, plano **Free**, Build Command `sh deploy/render-build.sh` e Start Command `sh deploy/render-start.sh`. Configure as mesmas variáveis e Health Check Path `/health/`. O `.python-version` fixa a família Python 3.12. Gere uma `SECRET_KEY` própria nesse fluxo.

O build instala dependências e executa `collectstatic`. A inicialização aplica migrations, baixa os PNGs das logos, prepara os desafios e inicia o Gunicorn na porta `$PORT`. Não há restauração/importação automática do banco em cada deploy.

Após importar novos times ou trocar URLs posteriormente, faça um novo deploy para reconstruir o cache de PNGs. Os comandos locais de preenchimento de URLs, restritos ao banco local, não devem ser usados contra o Neon.

## 4. Conferir o deploy

Abra `/health/` (deve responder `{"status":"ok"}`), `/classic/`, `/logo/`, `/history/` e `/admin/`. Faça uma tentativa em cada modo. Os logs devem mostrar migrations concluídas, download das logos e inicialização do Gunicorn. Um banco vazio mantém os modos indisponíveis, mesmo com o health check funcionando.

O Clássico e o Logo criam o desafio no primeiro acesso do dia quando `GENERATE_CHALLENGES_ON_DEMAND=True`, padrão no Render. O Histórico já funciona sob demanda. Os sorteios mantêm os locks e regras de repetição. Em Docker local, o comportamento com cron continua sendo o padrão.

## Limites do plano gratuito

O Render suspende o serviço após 15 minutos sem tráfego. O primeiro acesso demora para reativá-lo. O disco é efêmero e não há shell remoto nem disco persistente no Free; os PNGs protegidos são baixados novamente na inicialização. Falha no provedor de imagens pode deixar o modo Logo indisponível até recuperar o cache. O Neon também pode suspender o compute ocioso; as conexões usam SSL, verificação de saúde e cursores compatíveis com pooling.

Não há garantia de disponibilidade contínua nesses planos. Acompanhe os limites nos painéis. As atualizações do banco são feitas do seu computador com a conexão direta, pois não há shell no Render Free. Nunca rode os testes contra o banco de produção.

Fontes: [Render Free](https://render.com/docs/free), [Django no Render](https://render.com/docs/deploy-django), [Django no Neon](https://neon.com/docs/guides/django), [pooling do Neon](https://neon.com/docs/connect/connection-pooling).
