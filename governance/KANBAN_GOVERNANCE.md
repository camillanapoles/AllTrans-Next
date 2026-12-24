# Governança do Kanban e Fluxo GitOps — AllTrans-Next

Este documento é a regra de projeto para ler, executar, atualizar e integrar o Kanban do fork `camillanapoles/AllTrans-Next`.

Arquivos canônicos (versionados em `governance/`):

| Arquivo | Papel |
|---|---|
| `governance/KANBAN_GOVERNANCE.md` | Regras, fluxo de leitura/execução e metodologia |
| `governance/AGENTS.md` | Instruções curtas e obrigatórias para agentes |
| `governance/board.json` | Estado das tarefas, dependências, impacto e testes falsificáveis |
| `governance/config.json` | Escopo de arquivos monitorados por SHA-256 |
| `governance/snapshot.json` | Snapshot SHA-256 dos arquivos monitorados + hash do board |
| `governance/events.jsonl` | Log append-only de eventos (revalidação, transições, testes) |
| `governance/evidence/` | Evidências JSON imutáveis de testes manuais |
| `governance/BOARD.md` | Visão Kanban/ordem topológica gerada (nunca editar à mão) |
| `governance/kanban_ctl.py` | Controlador híbrido Pydantic + determinístico |
| `governance/pipeline_ctl.py` | Orquestrador determinístico GitHub Actions -> merge/retorno -> próximo gate |
| `governance/pipeline_config.json` | Workflows/eventos obrigatórios de CI, repo/base/remote, tentativas e timeout |
| `governance/pipeline_state.json` | Estado runtime do pipeline (ignorado por git/snapshot, sem segredos) |
| `governance/pipeline_events.jsonl` | Trilha runtime append-only do pipeline (ignorada, previews redigidos) |
| `governance/tests/test_kanban_ctl.py` | Testes automatizados do fluxo Kanban |
| `governance/tests/test_pipeline_ctl.py` | Testes end-to-end do loop CI/PR/merge/retry com fake gh + git real |
| `.github/workflows/kanban-governance.yml` | CI GitOps no GitHub Actions |

---

## 1. Metodologia Kanban

- Colunas/estados: `TO DO`, `DOING`, `DO-TEST`, `TEST-DONE`, `TEST-ERROR`, `DONE`.
- **WIP limit:** no máximo **1** tarefa em `DOING` por vez. `DO-TEST` pode acumular itens na fila de teste.
- **Ordem topológica:** calculada deterministicamente por Kahn a partir das dependências (`dependencies`), desempatando por impacto (`critical > high > medium > low > optional`) e depois pelo número da tarefa (`K01`, `K02`, ...).
- **Dependências** podem exigir um estado mínimo (`min_state`, padrão `TEST-DONE`). Exemplo: `K10` depende de `K05` com `min_state: DO-TEST` porque o build precisava da implementação submetida para teste; `K14` (rotação da chave exposta) é `optional` e depende de `K13` com `min_state: DONE`, pois primeiro produzimos/testamos e só depois rotacionamos, mantendo K14 no fim da fila.
- **Impacto** é campo obrigatório e entra na reavaliação de ordem/prioridade sempre que o snapshot SHA-256 muda.
- O estado real fica em `governance/board.json`; `governance/BOARD.md` é somente leitura gerada.

### Máquina de estados (event-driven)

| Evento | Transição permitida | Condição |
|---|---|---|
| `start` | `TO DO -> DOING` | Gate atual deve ser `START <task>`; dependências satisfeitas; nenhum `DOING` ativo |
| `submit_test` | `DOING -> DO-TEST` | Gate atual deve ser `SUBMIT_TEST <task>` |
| `run-test` (passou) | `DO-TEST -> TEST-DONE` | Teste falsificável executa/valida e retorna sucesso |
| `run-test` (falhou) | `DO-TEST -> TEST-ERROR` | Teste falsificável falha; não exige correção manual do JSON. Dependências já avançadas permanecem válidas transitoriamente enquanto o gate prioriza `RETRY`; tarefas em `TO DO` dependentes ficam bloqueadas até novo teste passar |
| `retry` | `TEST-ERROR -> DOING` | Gate atual deve ser `RETRY <task>` |
| `accept` | `TEST-DONE -> DONE` | Reexecuta o teste de comando ou revalida o hash/evidência do teste manual |
| `reopen` | `TEST-DONE/DONE -> DOING` | Exige `--reason`; bloqueado se já houver `DOING` (WIP=1) ou se algum dependente já saiu de `TO DO` |
| `ci_fail` | `DO-TEST/TEST-DONE/DONE -> TEST-ERROR` | Evento falsificável do pipeline (`--reason`, `--ci-run-id` ou `--ci-url`, workflow/conclusion/head SHA). Bloqueado por WIP/dependente avançado; grava `last_test.mode=github_actions` e faz o gate apontar `RETRY` |
| `revalidate` | sem mudança de estado | Atualiza snapshot SHA-256 e reavalia ordem/impacto/status |

Não existe transição direta de status sem passar pelo controlador. Editar `board.json` por fora para mudar estado é detectado pelo hash do board, marca o snapshot como `dirty` e bloqueia transições até `revalidate`.

---

## 2. Testes falsificáveis e mudança de status

**Regra:** status só muda por evento após teste falsificável aprovado (ou falho para `TEST-ERROR`).

### 2.1 Verificação automática (`mode: command`)

`run-test` executa o comando no diretório raiz do repositório, compara o código de saída com `expected_exit`, registra:
- `exit_code`, `expected_exit`, `timed_out`
- `output_sha256` do output bruto
- `output_preview` sanitizado (chaves/hex longos redigidos, truncado em 600 caracteres)
- `last_test` na tarefa e evento em `events.jsonl`

Saída 0 do teste => `TEST-DONE`. Saída diferente => `TEST-ERROR`. O próximo gate vira `RETRY`. Falhas em tarefas com dependentes já avançados não invalidam o board: o estado `TEST-ERROR` (e o retry `DOING`/`DO-TEST` com `last_test.result=fail`) é tratado como transitório; dependentes em `TO DO` continuam bloqueados por `deps_satisfied` até o reteste passar. Reabrir (`reopen`) uma tarefa com dependentes já avançados é rejeitado.

### 2.2 Verificação manual (`mode: manual`)

`run-test --evidence <arquivo.json>` valida a evidência contra os critérios da tarefa; se válida, copia para `governance/evidence/`, registra SHA-256 e aplica o evento `test_passed`/`test_failed`.

Template:

```bash
python3 governance/kanban_ctl.py template --task K14
```

Formato mínimo:

```json
{
  "task_id": "K14",
  "test_id": "K14-azure-key-rotation",
  "result": "pass",
  "tested_at": "2026-12-23T15:00:00Z",
  "tester": "agente-ou-humano",
  "checks": [
    {
      "criterion": "<texto exato de verification.criteria>",
      "expected": "<esperado>",
      "observed": "<observado, sem segredos>",
      "passed": true
    }
  ],
  "artifacts": [
    {"path": "caminho/relativo/no/repo", "sha256": "<64 hex>"}
  ]
}
```

Validações determinísticas:
- `task_id`, `test_id`, `result` (`pass`/`fail`), `tested_at` ISO-8601 e `tester`;
- todos os critérios da tarefa presentes, sem duplicatas, com `expected`/`observed` não vazios e `passed` booleano;
- `result=pass` exige todos os checks `passed=true`; `result=fail` exige ao menos um `passed=false`;
- artefatos (se houver) devem existir dentro do repo e ter SHA-256 conferido;
- `observed`, `expected`, `criterion`, `tester`, `notes` são verificados contra padrões de segredo (rótulos `token`/`secret`/`password`/`authorization`, `Bearer <token>`, hex/token longo) e rejeitados se parecerem conter segredo;
- **nunca incluir chaves de API, tokens ou segredos na evidência**.

`accept` é gate de aceitação: para `command`, reexecuta o comando; para `manual`, exige `last_test.result=pass`, arquivo de evidência existente e SHA-256 inalterado, critérios ainda válidos.

---

## 3. Gate driven — próximo a executar

O comando abaixo sempre devolve **uma única próxima ação** em JSON, sem ambiguidade:

```bash
python3 governance/kanban_ctl.py gate
```

Ordem de decisão:

1. `FIX_BOARD` — erros determinísticos/Pydantic (exit 3).
2. `REVALIDATE` — snapshot SHA-256 `dirty` ou ausente (exit 0 com ação; transições retornam exit 2).
3. `SUBMIT_TEST` — existe tarefa `DOING` (WIP=1); vem antes de `RETRY` para nunca criar segundo `DOING`.
4. `RETRY` — existe tarefa `TEST-ERROR`, na ordem topológica.
5. `RUN_TEST_AUTO` / `RUN_TEST_MANUAL` — primeira tarefa `DO-TEST` cujo `requires_task` já esteja `TEST-DONE`/`DONE`.
6. `START` — primeira tarefa `TO DO` na ordem topológica com dependências satisfeitas; retorna `ready_queue`.
7. `ACCEPT` — tarefa `TEST-DONE` aguardando aceitação.
8. `WAIT_BLOCKED` / `BLOCKED` — `DO-TEST` preso em `requires_task` ou dependências não satisfeitas.
9. `COMPLETE` — todas `DONE`.

`event start`, `event submit_test`, `event retry` e `run-test` rejeitam (exit 3) se a tarefa não for exatamente a ação recomendada pelo gate. `accept` e `reopen --reason` são permitidos sob as condições da máquina de estados.

---

## 4. SHA-256: alteração por edição ou criação => reavaliação obrigatória

O snapshot em `governance/snapshot.json` contém:

```json
{
  "schema_version": 1,
  "algorithm": "sha256",
  "files": {"caminho/relativo": "<sha256>"},
  "tree_sha256": "<sha256 canônico de files>",
  "board_sha256": "<sha256 de governance/board.json>"
}
```

Arquivos monitorados (`governance/config.json`):
- raiz do repositório (`roots: ["."]`), excluindo `.git`, `build`, `.gradle`, `.idea`, `__pycache__`, binários (`.apk`, `.aab`, `.jks`, `.keystore`, `.so`, `.dex`, `.class`, `.jar`, `.pyc`, `.log`), arquivos > 5 MB e `AGENTS.md` da raiz (handoff local não versionado); symlinks não são seguidos nem incluídos;
- são excluídos do snapshot os arquivos mutáveis/temporários da própria governança: `board.json` (monitorado separadamente por `board_sha256`), `snapshot.json`, `events.jsonl`, `BOARD.md`, `.lock`, `.tmp/`, `evidence/`, `__pycache__/`, `pipeline_state.json` e `pipeline_events.jsonl`;
- `governance/board.json` é monitorado pelo `board_sha256`: o controlador atualiza esse hash a cada mutação legítima; edição externa do board faz `board_modified=true`.

Regra operacional:
1. Qualquer **edição, criação ou remoção** em arquivo monitorado faz `compare_snapshot` detectar `added`/`modified`/`removed`/`board_modified` e marcar `dirty=true`.
2. `check` retorna exit **2**; `gate` retorna `REVALIDATE`; `event` e `run-test` são bloqueados com `REVALIDATE_REQUIRED` (exit 2).
3. O responsável revisa impacto/prioridade/status, ajusta `board.json` se necessário e executa:

```bash
python3 governance/kanban_ctl.py revalidate --reason "motivo objetivo da reavaliacao"
```

4. `revalidate` valida o board, recalcula a ordem topológica, grava novo snapshot SHA-256, registra `order_before`/`order_after` e `changes` em `events.jsonl`, regenera `BOARD.md` e libera o gate.
5. Depois de merge/rebase que altere qualquer arquivo monitorado, rodar `check`; se `dirty`, rodar `revalidate` antes de qualquer transição.

---

## 5. Validação híbrida: Pydantic + determinística

`governance/kanban_ctl.py` possui duas camadas que rodam juntas:

- **Pydantic (quando disponível):** valida tipos/estrutura de `BoardModel`, `TaskModel`, `DependencyModel`, `VerificationModel` (também usado no CI com `pydantic>=2,<3`).
- **Determinística (sempre ativa, sem dependências externas):** valida versão do schema, IDs `KNN` únicos, estados/impactos válidos, dependências existentes/sem auto-dependência/sem duplicatas, DAG sem ciclos, consistência estado x `min_state`, WIP `DOING <= 1`, campos de verificação, critérios, evidências, hashes SHA-256 e transições/gate.

Sem Pydantic instalado (ex.: Termux sem wheel), o script opera em `deterministic-fallback(pydantic unavailable)` com as mesmas invariantes determinísticas. No CI, `check --ci --require-pydantic` falha se Pydantic não estiver disponível, garantindo o modo híbrido completo na integração.

---

## 6. Fluxo de leitura (agente/humano)

Ordem obrigatória antes de agir:

```bash
cd <repo-root>
cat governance/KANBAN_GOVERNANCE.md
cat governance/AGENTS.md
python3 governance/kanban_ctl.py check        # exit 0 limpo; 2 exige revalidate; 3 inválido
python3 governance/kanban_ctl.py gate         # próxima ação única
```

Leitura visual: abra `governance/BOARD.md` (gerado) ou rode `python3 governance/kanban_ctl.py order`.

Nunca iniciar trabalho antes de `check` + `gate`. Se `gate` retornar `REVALIDATE`, a única ação permitida é `revalidate`.

---

## 7. Fluxo de execução (Kanban + falsifiable + event-driven + gate-driven)

1. `gate` => `START Kxx`:
   ```bash
   python3 governance/kanban_ctl.py event --task Kxx --event start
   ```
2. Executar a tarefa em worktree isolado (seção 8). Nada de alterar status à mão.
3. Terminar implementação e declarar pronta para teste:
   ```bash
   python3 governance/kanban_ctl.py event --task Kxx --event submit_test
   ```
4. `gate` => `RUN_TEST_AUTO` ou `RUN_TEST_MANUAL Kxx`.
   - Automático:
     ```bash
     python3 governance/kanban_ctl.py run-test --task Kxx
     ```
   - Manual: preencher evidência e rodar:
     ```bash
     python3 governance/kanban_ctl.py run-test --task Kxx --evidence governance/evidence/minha-evidencia.json
     ```
   O evento muda o status para `TEST-DONE` (passou) ou `TEST-ERROR` (falhou).
5. Se falhou (`TEST-ERROR`), `gate` => `RETRY Kxx`:
   ```bash
   python3 governance/kanban_ctl.py event --task Kxx --event retry
   ```
   Corrigir, `submit_test`, `run-test` novamente.
6. Quando `gate` => `ACCEPT Kxx` (ou aceitação explícita de um `TEST-DONE`):
   ```bash
   python3 governance/kanban_ctl.py event --task Kxx --event accept
   ```
   Para comando, o teste é reexecutado; para manual, a evidência/hash é revalidada.
7. Repetir a partir de `gate`.

Após qualquer edição/criação de arquivo monitorado, o fluxo recomeça em `check`/`revalidate`.

---

## 8. GitOps: worktree -> CI -> GitHub Actions -> PR/merge contínuo

O snapshot monitora o repositório inteiro (`roots: ["."]`), por isso o workflow roda em **todo** `push`/`pull_request` (sem filtro de `paths`). Qualquer branch que altere arquivo monitorado precisa incluir o `revalidate` correspondente (snapshot/BOARD) para o CI de governança ficar verde.

Regra de integração (sem commitar direto na branch de integração quando houver mudança de governança/código):

1. **Criar worktree isolado por tarefa/agente** a partir da branch de integração (`feat/azure-region`):
   ```bash
   cd AllTrans-Next
   git fetch fork
   git worktree add ../AllTrans-Next-<tarefa> -b chore/<tarefa> fork/feat/azure-region
   cd ../AllTrans-Next-<tarefa>
   ```
2. Editar somente no worktree; nunca no worktree de outro agente.
3. Rodar localmente:
   ```bash
   python3 -m unittest discover -s governance/tests -v
   python3 governance/kanban_ctl.py check
   python3 governance/kanban_ctl.py gate
   python3 governance/kanban_ctl.py render --check
   ```
   Se `check` retornar 2, rodar `revalidate --reason "..."`; se `render --check` falhar, rodar `render`.
4. Commit e push da branch para o fork (incluindo `board.json`, `snapshot.json`, `BOARD.md`, `events.jsonl` e `governance/evidence/` gerados; `.lock`, `.tmp/`, `__pycache__/` e `*.pyc` ficam fora via `.gitignore`):
   ```bash
   git add <arquivos de codigo> governance/
   git commit -m "<tipo>: <descricao>"
   git push fork chore/<tarefa>
   ```
5. **CI GitHub Actions:** o workflow `.github/workflows/kanban-governance.yml` roda em todo `push`/`pull_request` e no `workflow_dispatch`:
   - instala `pydantic>=2,<3`;
   - executa `python3 -m unittest discover -s governance/tests -v`;
   - executa `check --ci --require-pydantic` (exige Pydantic híbrido e snapshot limpo);
   - executa `gate` e `render --check`.
6. **Merge contínuo:** abrir PR para `feat/azure-region` no fork somente após CI verde; aguardar o workflow do PR ficar verde e só então fazer merge. Nunca fazer merge com CI vermelho ou snapshot `dirty`.
7. Depois do merge, atualizar o worktree principal (`git pull --ff-only fork feat/azure-region`), rodar `check`/`gate` e remover o worktree temporário (`git worktree remove ../AllTrans-Next-<tarefa>`).
8. Se o merge/rebase gerar qualquer alteração de conteúdo monitorado, `check` acusará `dirty`; rodar `revalidate` antes de qualquer transição de status.

Não commitar secrets, chaves de API, keystores ou arquivos de evidência com segredos. O workflow de governança usa apenas `permissions: contents: read`.

---

### 8.1 Fechamento automático do ciclo: CI GitHub Actions -> retorno local -> próxima ação

A validação de governança no GitHub Actions é obrigatória, mas não fecha sozinha o ciclo: `governance/pipeline_ctl.py` recebe o resultado e dirige a continuidade de forma determinística.

Fluxo:

```text
check (snapshot clean) + gate
  -> submit: git push fork <branch> + gh pr create/list (PR exato)
  -> wait: gh run list --branch <branch> filtra headSha EXATO + required_workflows/required_events
  -> SUCCESS (todos os runs obrigatórios completed/success no head SHA):
        merge somente se phase=CI_PASSED e HEAD inalterado:
          gh pr merge -> git fetch/merge --ff-only no worktree base
          -> check/gate no worktree base
          -> auto_start_next (padrao ligado): se gate=START Kxx, cria worktree/branch
             ../AllTrans-Next-kxx / chore/kxx, revalida gate, executa event --event start
             (TO DO -> DOING), commita a transicao no novo worktree e grava state NEXT_STARTED
          -> retorno {"status":"success","direction":{"action":"NEXT_TASK_STARTED", "worktree": ..., "next_gate": {"action":"SUBMIT_TEST", ...}}}
          -> (se gate nao for START ou --no-auto-start-next: DISPATCH_NEXT com next_gate)
          -> falha no auto-start: phase=MERGED_NEXT_START_FAILED, direction=NEXT_START_MANUAL_REQUIRED, worktree base preservado
  -> FAILURE/TIMEOUT:
        mantém worktree/branch (nada é mesclado)
        registra evento falsificável `ci_fail` -> task TEST-ERROR -> gate RETRY
        commita transição de governança (board/snapshot/BOARD/events) no branch
        preview de log sanitizado (sem segredos)
        retorno {"status":"error","worktree_kept":true,"direction":{"action":"RECTIFY_IN_KEPT_WORKTREE",...}}
        loop: executa --rectify-command no worktree -> revalidate/commit -> novo push/PR head -> novo CI
        repete enquanto attempts < max_attempts; ao esgotar, phase=MAX_ATTEMPTS, worktree mantido
```

Contrato de retorno persistido em `governance/pipeline_state.json` e eventos em `governance/pipeline_events.jsonl` (ambos ignorados por git/snapshot):

- `status`: `pending` (CI aguardando), `success` (CI verde + merge + base sincronizada), `error` (falha de CI/merge/retry; worktree mantido).
- `direction.action`: `WAIT_CI`, `MERGE_APPROVED_CI`, `RECTIFY_IN_KEPT_WORKTREE`, `SYNC_BASE_WORKTREE`, `DISPATCH_NEXT`, `REVALIDATE_BEFORE_NEXT`, `REVALIDATE`.
- Para sucesso com `auto_start_next=true` (padrão): `direction.action = NEXT_TASK_STARTED`, `start_executed=true`, `next_gate` já aponta para `SUBMIT_TEST` da tarefa iniciada (estado `DOING`) no novo worktree/branch; o novo worktree contém o commit `chore(governance): start Kxx` e o state `NEXT_STARTED`. A sessão seguinte roda `pipeline_ctl.py next`/`gate` dentro do novo worktree e continua a implementação. Com `--no-auto-start-next` ou gate diferente de `START`, retorna `DISPATCH_NEXT` + `suggested_worktree`/`suggested_branch`.
- Em falha de CI/merge, o loop com `--rectify-command` executa a retificação e reenvia até sucesso; em sucesso o auto-start já inicializa `START` da próxima tarefa, ou seja o fluxo continua sem comando manual de `event start`. `cleanup_worktree_command` da tarefa anterior é retornado e a limpeza continua opt-in.
- Para erro: `worktree_kept=true`, `failure_preview` sanitizado, `next_gate` (normalmente `RETRY Kxx`) e comandos de retificação/reenvio.
- Uma nova sessão/subagente deve executar `pipeline_ctl.py next` no worktree atual/base e seguir somente `direction` + `gate`.

Comandos:

```bash
python3 governance/pipeline_ctl.py audit
python3 governance/pipeline_ctl.py status
python3 governance/pipeline_ctl.py next
python3 governance/pipeline_ctl.py submit --task KNN
python3 governance/pipeline_ctl.py wait --task KNN
python3 governance/pipeline_ctl.py merge --task KNN
python3 governance/pipeline_ctl.py loop --task KNN
python3 governance/pipeline_ctl.py loop --task KNN --rectify-command "<comando deterministico de correcao>"
python3 governance/pipeline_ctl.py loop --task KNN --no-auto-start-next   # desliga o START automatico
python3 governance/pipeline_ctl.py continuous --handler-command "<comando do agente>"
```

### 8.2 Submissão contínua até completude (`continuous`) — retorno é trigger de ação

`pipeline_ctl.py continuous` encadeia os gates sem parar manualmente. Cada retorno é um **trigger estruturado** que dispara a próxima ação:

```json
{
  "type": "next | rectify | blocked | complete",
  "gate_action": "START | SUBMIT_TEST | RUN_TEST_AUTO | RUN_TEST_MANUAL | RETRY | ACCEPT | COMPLETE | ...",
  "gate_number": "KNN",
  "task_id": "KNN",
  "worktree": "...",
  "branch": "chore/knn",
  "attempt": 1,
  "action_executed": "start | handler | submit_test | run-test | accept | ci | merge_auto_start",
  "next_gate": {"number": "KNN", "action": "..."},
  "reason": "..."
}
```

Ciclo contínuo (`auto_start_next=true`, `continuous_max_cycles`, `handler_timeout_seconds`, `max_attempts`):

- `next`: em sucesso, executa a próxima ação do gate automaticamente — `START` cria worktree/branch e aplica `event start`; `SUBMIT_TEST` chama `--handler-command` para implementar, revalida/commita e aplica `event submit_test`; `RUN_TEST_AUTO` roda `run-test`; `RUN_TEST_MANUAL` chama `--handler-command` que deve escrever o JSON em `PIPELINE_EVIDENCE_FILE` e aplica `run-test --evidence`; `ACCEPT` aceita e commita; após teste passa + `accept`, faz commit, `submit` (push/PR), aguarda CI, faz merge e o auto-START do próximo gate `START`, seguindo sem intervenção.
- `rectify`: em falha de teste/CI ou handler com erro, o gate vira `RETRY`; o loop executa `event retry`, chama o handler de novo para retificar, faz `submit_test`, retesta e reenvia o CI, repetindo até sucesso ou `max_attempts`; o worktree/branch é mantido.
- `blocked`: falta handler **e** `--agent-command` (SUBMIT_TEST/RUN_TEST_MANUAL), `WAIT_BLOCKED`/`BLOCKED`/`FIX_BOARD`, `max_cycles` ou `max_attempts` esgotado, ou o handler/agente saiu com código **78** — retorna trigger `blocked` com `required_handler`/`command`/`next_step` para a sessão seguinte sem alterar o status da tarefa.
- **Próximo passo gerado e iniciado automaticamente:** nos gates `SUBMIT_TEST` e `RUN_TEST_MANUAL`, o pipeline gera `governance/NEXT_STEP.md` (ignorado por git/snapshot) com tarefa, critérios, regras e trigger atual, e inicia o worker:
  - `--handler-command` executa primeiro (implementação/evidência);
  - se não houver handler, ou o handler sair com **78**, o pipeline usa `--agent-command`/`pipeline_config.agent_command` (padrão do fork: `opencode run --auto --title "AllTrans $PIPELINE_TASK $PIPELINE_ACTION" "$PIPELINE_AGENT_PROMPT"`) para iniciar automaticamente uma nova sessão/agente no worktree da tarefa;
  - o agente recebe `PIPELINE_AGENT_PROMPT`, `PIPELINE_NEXT_STEP_FILE`, `PIPELINE_NEXT_STEP_JSON` e o trigger JSON (`PIPELINE_TRIGGER`); o trigger de retorno registra `next_step_file`, `next_step`, `agent_dispatched` e o evento `pipeline_agent_dispatched`;
  - se o agente sair 78 (ou não houver agente), o retorno `blocked` já traz o próximo passo gerado (`NEXT_STEP.md`) para a próxima sessão iniciar sem ficar em idle.
- `complete`: gate `COMPLETE` (todas as tarefas `DONE`), retorno final com todos os triggers da execução.

Contrato do `--handler-command`:
- Executa com `cwd` no worktree da tarefa, recebe o trigger JSON via **stdin** e `PIPELINE_TRIGGER` (JSON), além de `PIPELINE_ACTION`, `PIPELINE_TASK`, `PIPELINE_WORKTREE` e, em `RUN_TEST_MANUAL`, `PIPELINE_EVIDENCE_FILE`.
- Deve apenas implementar a tarefa/editar arquivos ou escrever a evidência no caminho informado; **não** deve chamar transições de status (o pipeline executa `revalidate`/`check`/commit/`submit_test`/`run-test`/`accept`/`submit`/`merge`/auto-START). Saída é sanitizada em `last_handler_preview`; nunca imprimir chaves/segredos. Exit code **78** significa "bloqueio manual": o loop para com trigger `blocked`, mantém o worktree e não faz retry automático.
- Sem handler e sem agente, o loop para em `blocked` com trigger da ação requerida e `NEXT_STEP.md` gerado. Com `agent_command` configurado (padrão `opencode run`), o agente é iniciado automaticamente e o loop continua ao retorno.

Códigos de saída do pipeline: `0` sucesso/CI aprovado/merge; `1` CI/merge/retry falhou (worktree mantido); `2` snapshot dirty exige `revalidate` antes do submit; `3` estado/configuração/comando inválido.

Garantias determinísticas:
- CI só aprova runs do `headSha` exato e dos workflows/eventos obrigatórios (`Kanban Governance` em `push` e `pull_request`), nunca de SHA antigo.
- `merge` recusa se `phase != CI_PASSED` ou se o HEAD local mudou depois da aprovação.
- Toda falha mantém worktree/branch e retorna instrução + próximo gate; nenhum merge ocorre com CI vermelho.
- Retry tem limite (`max_attempts`), evitando loop infinito; `--rectify-command` deve ser não interativo.
- Logs/previews são sanitizados (tokens/hex longos/Bearer redigidos); evidências/estado/eventos não devem conter segredos.

Auditoria de lacunas operacionais (não resolvidas só pelo repositório):
- Proteção de branch/ruleset no GitHub exigindo o check `Kanban Governance` é configuração externa; sem ela o merge via API pode ser acionado fora do pipeline.
- `gh` autenticado, rede e disponibilidade dos workflows são pré-requisitos do ambiente; offline retorna erro estruturado e mantém worktree.
- Conflitos de merge/divergência do worktree base são detectados e retornados como erro (`SYNC_BASE_WORKTREE`) para resolução humana/agente; não há resolução automática de conflitos.
- O `--rectify-command` é fornecido pelo agente/humano; sem ele o loop para em `RECTIFY_IN_KEPT_WORKTREE` com instruções.
- Limpeza de worktree/branch pós-merge é opt-in para não remover worktree em uso pela sessão.

---

## 9. Orquestração multiagente / subagentes paralelos

- Cada agente/subagente trabalha em **seu próprio git worktree/branch**; nunca dois agentes editam o mesmo worktree.
- Dividir tarefas por arquivos disjuntos. Revisões/auditorias paralelas são somente leitura.
- **Single-writer de status:** o worktree/branch de integração (coordenador) é o único que aplica transições de estado (`event`, `run-test`, `accept`, `reopen`), evidências e revalidações canônicas. Worktrees de tarefa editam código e podem rodar `revalidate` localmente para manter o snapshot/BOARD da própria branch consistentes com o CI; ao integrar, o coordenador resolve conflitos de `board.json`/`snapshot.json`/`events.jsonl`/`BOARD.md`, roda `revalidate` e só então aplica a transição de status. O `flock` em `.lock` serializa escritores dentro do mesmo worktree; entre worktrees a serialização é pelo coordenador + CI/merge.
- Subagente que implementa uma tarefa não pode alterar status sem passar por `run-test`/`accept`; evidências devem ser geradas por quem executa o teste verificável e commitadas junto com o evento.
- Integração sempre pelo fluxo GitOps: branches isoladas -> push -> CI -> PR -> merge verde.
- Orquestração recomendada: 1 agente escritor por worktree + revisores paralelos (governança/segurança/CI). Conflitos de merge são resolvidos no worktree de integração e seguidos de `check`/`revalidate`.

---

## 10. Referência rápida de comandos

Executar a partir da raiz do repositório:

```bash
# validação/SHA-256/gate
python3 governance/kanban_ctl.py check
python3 governance/kanban_ctl.py check --ci --require-pydantic
python3 governance/kanban_ctl.py gate
python3 governance/kanban_ctl.py order --format json
python3 governance/kanban_ctl.py render
python3 governance/kanban_ctl.py render --check

# reavaliação após qualquer mudança de arquivo/board
python3 governance/kanban_ctl.py revalidate --reason "editei X; impacto/ordem reavaliados"

# eventos
python3 governance/kanban_ctl.py event --task K14 --event start
python3 governance/kanban_ctl.py event --task K14 --event submit_test
python3 governance/kanban_ctl.py template --task K14
python3 governance/kanban_ctl.py run-test --task K14 --evidence governance/evidence/K14.json
python3 governance/kanban_ctl.py event --task K14 --event accept
python3 governance/kanban_ctl.py event --task K14 --event ci_fail --reason "CI run 123 failed" --ci-run-id 123 --ci-url https://example/run/123 --ci-workflow "Kanban Governance" --ci-conclusion failure --ci-head-sha <sha>
python3 governance/kanban_ctl.py event --task K14 --event reopen --reason "correcao necessaria"

# pipeline GitHub Actions -> retorno -> next gate
python3 governance/pipeline_ctl.py audit
python3 governance/pipeline_ctl.py next
python3 governance/pipeline_ctl.py loop --task KNN
python3 governance/pipeline_ctl.py loop --task KNN --rectify-command "<correcao>"

# testes
python3 -m unittest discover -s governance/tests -v
```

Códigos de saída:
- `check`: `0` válido+limpo; `2` válido mas snapshot dirty (revalidate obrigatório); `3` inválido/Pydantic exigido ausente.
- `gate`: `0` quando o board é válido (mesmo com ação `REVALIDATE`); `3` board inválido (`FIX_BOARD`).
- `event`: `0` aplicado; `2` snapshot dirty; `3` condição/gate/validação falhou.
- `check`/`gate`/`order`/`template`: leitura com lock compartilhado (`flock`); `revalidate`/`event`/`run-test`/`render` usam lock exclusivo.
- `run-test`: `0` passou; `1` teste falhou (estado vira `TEST-ERROR`); `2` snapshot dirty (rodar `revalidate` antes); `3` pré-condição/evidência inválida.
- `revalidate`/`render`: `0` sucesso; `3` erro; `render --check`: `3` se `BOARD.md` estiver desatualizado.

---

## 11. Como adicionar ou alterar tarefas

1. Editar `governance/board.json`: `id` único `KNN`, `title`, `state: "TO DO"` (nova tarefa), `impact`, `dependencies` com `{id, min_state}`, `notes` e `verification` (`mode`, `test_id`, `criteria`, comando/expected_exit ou requires_task).
2. Rodar `revalidate --reason "adicionar/alterar tarefa KNN"`: valida DAG/estado, recalcula ordem topológica e snapshot.
3. Commitar `board.json`, `snapshot.json`, `BOARD.md` e o que mudou; seguir fluxo GitOps (CI/PR/merge).
4. Mudanças de estado continuam proibidas fora de `event`/`run-test`.

## 12. Segurança e bloqueio determinístico de dispositivo/tela

- **Obrigatório (deny-by-default):** nenhum worker/agente pode executar acesso ao dispositivo ou à tela (adb, input, uiautomator, screencap, pm, am, cmd, settings, content, su) sem autorização explícita do usuário em `~/.config/alltrans-next-device/authorization.json` (ou `ALLTRANS_DEVICE_AUTH_FILE`), com `authorized=true`, `granted_by`, `reason`, `scopes`, `expires_at` futuro e `task_id` compatível. Ver `governance/DEVICE_ACCESS_POLICY.md`.
- **Enforcement determinístico:** `pipeline_ctl` prepende `governance/device_shims` no PATH de handlers/agentes; shims (`adb`, `su`, `input`, `uiautomator`, `screencap`, `pm`, `am`, `cmd`, `settings`, `content`) chamam `governance/device_guard.py` e retornam exit 4/`DEVICE_AUTHORIZATION_REQUIRED` sem executar nada quando não autorizado. Handlers/agentes não podem criar/renovar o arquivo de autorização autonomamente; sem autorização devem parar/retornar blocked pedindo autorização clara ao usuário. Tentar burlar via caminho absoluto/alias é violação da governança.
- `NEXT_STEP.md` inclui a regra; testes em `governance/tests/test_device_guard.py`; log externo sem argumentos/segredos em `~/.config/alltrans-next-device/device_guard.log`.

## 12.1 Segurança de segredos

- Comandos de verificação que usam `gh`, `git ls-remote` ou rede (K01/K10/K11/K12) exigem `gh` autenticado, remotes e conectividade no ambiente onde `run-test`/`accept` é executado; o CI de governança apenas valida schema/snapshot/gate, não executa esses testes remotos.
- Nunca colocar `SubscriptionKey`, tokens, keystore ou segredos em `board.json`, `snapshot.json`, `events.jsonl`, evidências, commits, issues ou logs.
- `output_preview` é sanitizado (rótulos de chave/token/secret/password, `Bearer`, hex e tokens longos redigidos) e truncado em 600 caracteres; ainda assim, comandos de teste não devem imprimir segredos e evidências com padrões de segredo são rejeitadas.
- `pipeline_ctl.py` sanitiza logs de falha do GitHub Actions antes de gravar `pipeline_state.json`/`pipeline_events.jsonl`/retorno; identificadores estruturados (run id/url/head SHA) são preservados sem tokens.
- Evidências de K14/K13 devem registrar apenas estados/HTTP/booleanos, nunca o valor da chave.
- O keystore de release permanece apenas em secrets do GitHub Actions/fora do repo; `*.jks` e `*.keystore` são excluídos do snapshot.
