# Referência técnica

[Voltar ao README](../README.md)

## Banco e configuração

`Player.team` referencia `Team`: um jogador pode ter uma equipe ou nenhuma, e uma equipe pode ter vários jogadores. Sem vínculo, a interface mostra `No team`. Aposentados devem ficar sem equipe. Times referenciados por jogadores ou desafios têm exclusão protegida.

No Docker, o web conecta em `db:5432`. A porta do PostgreSQL publicada no host é definida por `POSTGRES_PORT` (padrão `5434`). Alterar credenciais no `.env` não modifica um banco já inicializado. Para outro domínio, ajuste `ALLOWED_HOSTS` e `CSRF_TRUSTED_ORIGINS` e recrie o web.

### Histórico de equipes

`PlayerTeamHistory` registra as passagens sem mudar `Player.team` ou `career_status`. Mantém as FKs protegidas para jogador e equipe, com consultas por `player.team_history` e `team.player_history`. O Admin apresenta o período como `MM/AAAA – MM/AAAA` ou `MM/AAAA – Present`.

- `start_year` e `start_month` são obrigatórios. Anos vão de 1 a 32767; meses de 1 a 12, sem armazenar ou inventar dias.
- Passagem atual (`is_current=True`) não tem fim. Passagem encerrada exige `end_year` e `end_month`, iguais ou posteriores ao início.
- `source + source_entry_id` identifica unicamente a passagem. O futuro coletor/importador deve fornecer um ID estável, independente de datas, nome da equipe e marcação, inclusive após correções.
- `condition_original` preserva a marcação da fonte, como `Inactive`, `inactive` ou `Loan`. Ausência vira `NULL`; outros valores não são apagados nem filtrados pelo jogo.
- Retornos ao mesmo time e períodos sobrepostos são permitidos. Não há unicidade por jogador/time nem sincronização automática com o time atual.

As regras essenciais também são constraints no PostgreSQL, protegendo `bulk_create`, `bulk_update` e `update`. Em importações em lote, normalize marcações vazias para `None` antes de gravar; o banco rejeita texto vazio nesse campo.

As migrations `0014` e `0015` adicionam os campos, convertem as datas antigas e só depois removem os dias e aplicam as restrições. Históricos encerrados sem fim interrompem a conversão para correção manual, sem preenchimento artificial. Registros antigos sem identidade recebem `source=legacy:csguess:player-team-history` e `source_entry_id=<PK preservado>`; isso **não é um ID da Liquipedia** e exigirá correspondência explícita na futura importação. Tabela vazia continua vazia.

Guarde um backup antes da migração: após descartar os dias, a reversão com históricos existentes é bloqueada; a restauração exata depende do backup. O importador recebe o arquivo exportado, sem acessar o banco do coletor ou fazer coleta.

### Importar o histórico exportado

O comando `import_team_history` lê `schema_version=1` com `exported_at` e `passages`, conforme `csdle/docs/history-export.md`. Na raiz do jogo:

```bash
.venv/bin/python manage.py import_team_history ../csdle/exports/player-team-history.json --dry-run --report /tmp/history-dry-run.json
# Após dry-run sem erros e backup PostgreSQL custom do banco local:
.venv/bin/python manage.py import_team_history ../csdle/exports/player-team-history.json --backup /caminho/backup.dump --report /tmp/history-import.json
```

Jogadores são associados somente por `player_source + player_source_id`; nick serve apenas para conferência. Times usam o nome revisado, sem aproximação ou aliases inferidos: nomes iguais sem distinção de caixa devem corresponder a uma única equipe. Times inexistentes são criados com `eligible_for_logo_mode=False`; equipes existentes, `Player.team`, status de carreira e desafios não são alterados. Identidades opcionais de times conflitantes bloqueiam a operação. Como `Team` não tem campos de identidade externa, esses campos e `game_version` são validados e registrados no relatório, sem tratá-los como IDs locais ou URLs de logos.

A passagem é criada/atualizada por `source + source_entry_id`, preservando seu PK. Repetições com IDs diferentes não são unidas e registros ausentes não são apagados. Histórico legado exige correspondência explícita antes da importação. O dry-run é uma transação somente leitura; a aplicação valida todo o arquivo antes de escrever e grava tudo em uma única transação. Erros ou ambiguidades bloqueiam todas as gravações e ficam no relatório. Para usar o comando dentro do container, reconstrua a imagem e copie o JSON e o backup para caminhos acessíveis nele.

## Desafios e progresso

- `ensure_daily_challenge` prepara os três modos para a data em `America/Fortaleza`. Não refaz desafios existentes nem preenche dias passados sem data explícita.
- No Clássico e no Logo, o sorteio impede repetição do jogador ou time entre D−6 e D+6. Locks do PostgreSQL serializam a criação; se faltarem candidatos, o comando registra erro.
- No Clássico, o desafio guarda uma cópia da resposta secreta. Busca e tentativas usam os cadastros atuais; faça manutenção dos perfis com o jogo parado para evitar mudanças de pistas durante partidas.
- As tentativas ficam apenas nos cookies assinados e HttpOnly de cada modo, sem sincronização entre dispositivos. A assinatura protege a integridade; não criptografa os IDs tentados.
- No Clássico, a nacionalidade é liberada após 10 erros e o time após 15. As dicas são opcionais e desbloqueadas pelo servidor.
- No Logo, o desfoque diminui a cada 10 tentativas; após 30, ou ao acertar, a imagem fica nítida. A imagem já é processada no servidor.

Para participar do Clássico, o perfil precisa de nick e nome, nacionalidade, função válida, status de carreira, classificação de Major e atividade comparável (`AAAA – AAAA` ou `AAAA – Present`, início a partir de 1900). Jogadores sem foto ou equipe podem participar. Perfis inválidos são ignorados com o motivo nos logs.

## Importação JSON v2

O documento deve conter `schema_version: 2`, `exported_at` em ISO 8601 com fuso e uma lista não vazia `players`. Cada jogador exige estes 13 campos:

| Campos | Formato |
| --- | --- |
| `nick`, `name`, `source`, `source_id` | Texto obrigatório |
| `nationalities` | Lista de códigos de duas letras, sem duplicatas |
| `career_status` | `active`, `inactive`, `retired` ou `unknown` |
| `current_team` | Nome da equipe; `null`, vazio ou espaços viram `No team` |
| `roles` | Lista com `rifle`, `awp` ou `igl`, sem duplicatas; cargos de staff não são aceitos |
| `years_active` | Texto do período informado |
| `photo_url`, `source_url` | URL ou string vazia |
| `is_major_winner` | Booleano JSON: `true` ou `false` |
| `source_collected_at` | Data com fuso ou `null` |

`current_team` é convertido em uma referência à equipe. A identidade de importação é `source + source_id`: reimportar atualiza os correspondentes, preserva IDs e não remove registros ausentes. A gravação é transacional; `--dry-run` só valida. Use `--report caminho.json` para gerar um relatório separado.

## Logos

`fetch_team_logos` usa `Team.photo_url`. Se o campo estiver vazio, procura o nome da equipe no [catálogo](../game/data/team_logos.json) e salva a URL após validar o download. URLs existentes são preservadas; equipes desconhecidas precisam de cadastro no Admin ou de uma entrada no catálogo.

Os PNGs ficam em `game/team_logos/`, nomeados pelo hash da URL e fora dos arquivos públicos. No Docker, essa pasta usa o volume `team_logos`. O modo Logo exige URL e arquivo local. Use `fetch_team_logos --force` para refazer os downloads.

No Clássico, o PNG aparece ao lado do nome da equipe após uma tentativa. A rota da imagem verifica o progresso assinado; se faltar imagem, o nome continua visível.

## Modo Histórico

`HistoryChallenge` guarda data única, UUID público, jogador secreto protegido e snapshot privado da resposta/dicas. Usa tabela e lock PostgreSQL próprios: exclui somente jogadores escolhidos no Histórico entre D−7 e D−1, inclusive. Não considera sorteios do Clássico, carreira, time atual ou elegibilidade de logos. Basta uma passagem válida. Sem candidatos, registra erro e responde 503; nunca flexibiliza o bloqueio.

A criação é idempotente e ocorre sob demanda nas rotas do modo. O cron/timer existente, que chama `ensure_daily_challenge`, também prepara o Histórico. Para preparar apenas este modo, sem gerar desafios dos demais:

```bash
.venv/bin/python manage.py ensure_history_challenge
# Testes do modo (incluem concorrência real em PostgreSQL):
.venv/bin/python manage.py test game.test_history_mode --noinput
```

O estado inclui `history`, ordenado por ano/mês inicial e PK para desempate, preservando cada passagem separada. Cada item tem `team` (`name`, `logo_url`, `abbreviation`), `start_year`, `start_month`, `end_year`, `end_month`, `is_current` e `condition`. Banco e Empréstimo são traduções de apresentação; nenhum cadastro é alterado. A sigla tem fallback determinístico centralizado, incluindo SK Gaming → SK e Luminosity → LG. Nomes e URLs dos times são pistas públicas; IDs, origem, nome, nick e foto do jogador secreto não são enviados antes do acerto.

O cookie `csguess_history_progress` usa assinatura e salt próprios. Guarda IDs tentados e quais dicas foram solicitadas, sem dados secretos. Nacionalidade desbloqueia após 5 erros válidos e time atual após 10. O estado só informa disponibilidade, revelação e `attempts_remaining`; não envia `value` até um POST explícito em `/game/history/hints/` com `{"challenge_date":"AAAA-MM-DD","hint":"nationalities"}` ou `hint="current_team"`. Depois de revelada, a dica persiste nas recargas do mesmo navegador; time ausente é `No team`.

Busca e tentativas aceitam todos os jogadores cadastrados, identificados por ID. O resultado traz foto armazenada, nick, dois primeiros componentes do nome, `number` e `correct`, sem mensagem para o card. Repetições e envios após vitória retornam 409 sem aumentar a contagem. Busca oculta jogadores já tentados. A tela fica em `/history/`, com template, CSS e JavaScript separados. O navegador usa o estado do servidor para tentativas e dicas; não calcula a resposta. Cards responsivos preservam cada passagem e usam um escudo SVG neutro para logos ausentes ou com erro, sem utilizar siglas. Bandeiras SVG locais de [flag-icons](https://github.com/lipis/flag-icons), licença MIT incluída nos assets, evitam emojis e chamadas externas para nacionalidades. Se faltar uma bandeira, o nome do país continua visível.

Como nos outros modos, os cookies não fornecem histórico centralizado ou proteção contra restauração deliberada de um cookie antigo. A concorrência do sorteio é protegida no PostgreSQL; o progresso segue o mecanismo local existente.

### Exemplo real de uso da API Histórico

Capturado no banco local em 25/11/2026, usando cookies isolados. IDs, UUIDs e a data abaixo pertencem a esse exemplo; consulte o estado e a busca para obter os valores do dia.

1. `GET /game/history/` inicializa os cookies e retorna o estado. Trecho da resposta 200:

```json
{
  "challenge_date": "2026-11-25",
  "challenge_id": "62c274f1-a88a-4438-982b-5c84f5fed72d",
  "next_rollover": "2026-11-26T00:00:00-03:00",
  "attempts": 0,
  "state": "in_progress"
}
```

2. `GET /game/history/players/search/?q=ropz` retorna o jogador `193`, nick `ropz`, nome `Robin Kool` e a URL de foto armazenada. Esse ID é usado no POST, sem depender da unicidade do nick.
3. `POST /game/history/guesses/`, com os cookies e `X-CSRFToken`, recebe:

```json
{
  "challenge_date": "2026-11-25",
  "player_id": 193
}
```

Trecho da resposta 201 (o objeto completo inclui data, UUID, próxima virada e disponibilidade das dicas):

```json
{
  "player": {
    "id": 193,
    "nick": "ropz",
    "name": "Robin Kool",
    "photo_url": "https://liquipedia.net/commons/images/f/f4/Ropz_at_BLAST_Open_Spring_2026.jpg"
  },
  "number": 1,
  "correct": false,
  "attempts": 1,
  "state": "in_progress"
}
```

4. `POST /game/history/hints/`, com `{"challenge_date":"2026-11-25","hint":"nationalities"}`, retorna 409 `hint_locked` nesse ponto. Após cinco erros válidos, o mesmo pedido retorna `hints.nationalities.value`; após dez, `hint="current_team"` revela o time. GETs nunca revelam uma dica apenas por atingir o limite.

## API

| Método e rota | Uso |
| --- | --- |
| `GET /game/history/` | Estado, pistas e inicialização do progresso do Histórico |
| `GET /game/history/players/search/?q=...` | Buscar jogadores sem filtros do Clássico |
| `POST /game/history/guesses/` | Enviar `challenge_date` e `player_id` |
| `POST /game/history/hints/` | Solicitar `nationalities` ou `current_team` após desbloqueio |
| `GET /health/` | Verificar aplicação e banco |
| `GET /game/classic/` | Estado e inicialização do progresso do Clássico |
| `GET /game/players/search/?q=...` | Buscar jogadores |
| `POST /game/classic/guesses/` | Enviar `challenge_date` e `player_id` |
| `GET /game/classic/players/<player_id>/team-logo/` | PNG da equipe de um jogador já tentado |
| `GET /game/logo/` | Estado e inicialização do progresso do Logo |
| `GET /game/teams/search/?q=...` | Buscar equipes |
| `POST /game/logo/guesses/` | Enviar `challenge_date` e `team_id` |
| `GET /game/logo/image/` | Imagem no nível de desfoque atual |

Carregue primeiro o estado do modo e preserve os cookies. POSTs exigem `Content-Type: application/json`, `X-CSRFToken` e data `AAAA-MM-DD`. IDs devem ser inteiros positivos. As buscas exigem pelo menos dois caracteres normalizados e retornam até dez sugestões.

Tentativas válidas retornam 201 com comparação, número e estado; o acerto inclui `victory`. Repetições e tentativas após vitória são rejeitadas. As comparações e o desbloqueio das dicas são calculados no servidor.

Erros usam `{"error":{"code":"...","message":"..."}}`. Os principais são 400 para entrada inválida, 403 para CSRF, 409 para progresso ausente, repetição ou troca de dia, e 503 para desafio indisponível ou falha de banco. Na troca de dia, recarregue o estado. `/health/` não garante a existência dos desafios.

## Verificações

```bash
docker compose exec -T web python manage.py check
docker compose exec -T web python manage.py makemigrations --check --dry-run
docker compose exec -T web python manage.py test --noinput
```

Os testes usam PostgreSQL e um banco separado, criado e removido pelo runner. O usuário do banco precisa de permissão para criar bancos.

Teste opcional da tela em Chrome com uma fixture copiada dos dados reais (somente em banco de testes): `game.test_history_browser`. Habilite `CSGUESS_HISTORY_BROWSER_TESTS=1`, forneça `CSGUESS_HISTORY_FIXTURE` (serialização Django de Team, Player e PlayerTeamHistory), `CSGUESS_HISTORY_LOGOS` (cópia dos PNGs locais) e Playwright no ambiente de desenvolvimento. O teste não faz parte das dependências da aplicação. Capturas são gravadas em `/tmp/csguess-history-desktop.png`, `/tmp/csguess-history-mobile.png` e `/tmp/csguess-history-victory.png`.
