# Render gratuito + Neon

O Django serve páginas, API e arquivos estáticos no mesmo Web Service. O Neon guarda os dados. O `render.yaml` usa o runtime Python e o plano Free; não cria banco no Render.

## 1. Criar o banco

No [Neon](https://console.neon.tech/), crie um projeto PostgreSQL 17. Escolha uma região próxima à do serviço Render. Em **Connect**, copie duas conexões do mesmo banco/branch: pooled (Connection pooling ligado) e direta (desligado). Preserve `sslmode=require` e os demais parâmetros fornecidos.

## 2. Levar os dados locais para o Neon

Os JSONs revisados de `data/` são a carga inicial (fixtures). Use os arquivos já versionados; não é necessário exportar novamente o banco local para publicar essas correções.

No terminal, na raiz do projeto, confira a importação sem gravar:

```bash
.venv/bin/python deploy/seed_neon.py --dry-run
```

Quando solicitado, cole somente a URL PostgreSQL **direta** do Neon (Connection pooling desligado) e pressione Enter. O texto fica invisível. O script confere o destino, os hashes/contagens das fixtures, se as tabelas estão vazias e se há migrations pendentes. O dry-run não aplica migrations nem importa dados.

Se o dry-run concluir sem erros, aplique:

```bash
.venv/bin/python deploy/seed_neon.py --apply
```

O script pede a conexão novamente, aplica migrations pendentes (incluindo as das fotos), carrega as quatro fixtures em uma transação e confere contagens e integridade das imagens. Se a carga falhar, os registros dessa carga são revertidos; migrations já concluídas permanecem aplicadas. IDs, fotos e relacionamentos são preservados. Se qualquer tabela de cadastro já tiver dados, o script interrompe a operação e não sobrescreve registros. Não há opção de limpar o banco automaticamente.

A URL vale somente durante esse processo; não é escrita no `.env` nem em arquivos do repositório. O PostgreSQL local não é usado como destino desse comando. Não rode a carga inicial automaticamente em cada deploy. Usuários do Admin e desafios diários não fazem parte das fixtures; o usuário Admin será criado separadamente, e o site gera os desafios.

O jogador guarda `photo_id`, uma referência única à tabela de fotos, onde ficam a imagem e sua URL de origem; o Django entrega os bytes pelo site com cache HTTP. A exportação inclui as imagens em Base64. Não dependem do disco temporário do Render nem de downloads na inicialização. As logos dos times continuam no mecanismo anterior. O comando `seed_neon.py --apply` aplica automaticamente as migrations `0017_playerphoto` e `0018_player_photo_reference`, quando ainda estiverem pendentes.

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
