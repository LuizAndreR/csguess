# Dados tratados do CSGuess

Snapshot dos cadastros do PostgreSQL local, em JSON UTF-8 no formato de fixtures Django:

| Pasta | Tabela | Conteúdo |
| --- | --- | --- |
| `teams/` | `game_team` | Equipes, URLs de logos e participação no modo Logo |
| `players/` | `game_player` | Jogadores e referência à equipe atual |
| `player_team_history/` | `game_playerteamhistory` | Passagens com datas corrigidas e identidade na fonte |

Cada pasta contém `data.json`. Os IDs locais e as chaves estrangeiras são preservados. A exportação não coleta, limpa, une nem deduplica registros. `manifest.json` registra data, contagens e SHA-256 dos arquivos. Não contém usuários do Admin, senhas, sessões ou desafios diários sorteados. As imagens continuam referenciadas por URL; os PNGs são baixados pelo projeto.

Para atualizar, com o PostgreSQL local ligado e configurado:

```bash
.venv/bin/python manage.py export_game_data --output data
```

Para restaurar em um **banco novo e vazio**, configurado no ambiente de destino:

```bash
.venv/bin/python manage.py migrate --noinput
.venv/bin/python manage.py loaddata data/teams/data.json data/players/data.json data/player_team_history/data.json
```

Carregue os três arquivos juntos, na ordem indicada. `loaddata` preserva IDs e pode sobrescrever registros de um banco preenchido; este snapshot é para a carga inicial. No Render, a inicialização baixa os PNGs e gera os desafios. O procedimento para Neon está em [deploy/README.md](../deploy/README.md).
