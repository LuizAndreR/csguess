# Dados tratados do CSGuess

Snapshot dos cadastros do PostgreSQL local, em JSON UTF-8 no formato de fixtures Django:

| Pasta | Tabela | Conteúdo |
| --- | --- | --- |
| `teams/` | `game_team` | Equipes, URLs de logos e participação no modo Logo |
| `players/` | `game_player` | Jogadores com referências à equipe atual e à foto |
| `player_team_history/` | `game_playerteamhistory` | Passagens com datas corrigidas e identidade na fonte |
| `player_photos/` | `game_playerphoto` | Fotos WebP dos jogadores armazenadas no PostgreSQL |

Cada pasta contém `data.json`. Os IDs locais e as chaves estrangeiras são preservados. A exportação não coleta, limpa, une nem deduplica registros. `manifest.json` registra data, contagens e SHA-256 dos arquivos. Não contém usuários do Admin, senhas, sessões ou desafios diários sorteados. As fotos dos jogadores são binários no PostgreSQL, representados em Base64 na fixture; a URL de origem fica somente em `PlayerPhoto.source_url`. O jogador tem apenas `photo_id`, uma referência única e opcional à foto; não possui mais coluna `photo_url`. Fotos sem bytes podem aguardar download nessa mesma tabela. As logos dos times continuam usando URLs e cache PNG.

Para atualizar, com o PostgreSQL local ligado e configurado:

```bash
.venv/bin/python manage.py export_game_data --output data
```

Para a carga inicial no **Neon**, use `.venv/bin/python deploy/seed_neon.py --dry-run` e depois `--apply`; o script pede a URL direta e impede sobrescrita de cadastros existentes.

Para restaurar manualmente em um **banco novo e vazio**, configurado no ambiente de destino:

```bash
.venv/bin/python manage.py migrate --noinput
.venv/bin/python manage.py loaddata data/teams/data.json data/player_photos/data.json data/players/data.json data/player_team_history/data.json
```

Carregue os quatro arquivos juntos, na ordem indicada. `loaddata` preserva IDs e pode sobrescrever registros de um banco preenchido; este snapshot é para a carga inicial. No Render, a inicialização baixa os PNGs e gera os desafios. O procedimento para Neon está em [deploy/README.md](../deploy/README.md).

Para preservar fotos novas, rode `.venv/bin/python manage.py fetch_player_photos --dry-run --report /tmp/photos-dry-run.json` e depois o mesmo comando com `--apply --report /tmp/photos-apply.json`. Somente URLs já cadastradas são baixadas; cópias existentes são preservadas e falhas ficam no relatório. O comando valida e converte para WebP com até 512 pixels, corrigindo orientação e removendo EXIF. A rota pública `/game/players/<id>/photo/` entrega a cópia do banco; fotos ausentes retornam 404 para o fallback da interface.

A migration `0018` preserva as fotos existentes e transfere a referência para `Player.photo`. Antes de aplicá-la, faça backup. A reversão automática com jogadores ou fotos existentes é bloqueada; a restauração exata depende do backup. Os IDs da foto são independentes dos IDs do jogador.
