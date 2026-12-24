# AGENTS.md — Governança do Kanban (AllTrans-Next)

Estas regras são obrigatórias para qualquer agente/humano que leia ou altere este projeto.

## Leitura obrigatória antes de agir

1. Ler `governance/KANBAN_GOVERNANCE.md` e este arquivo.
2. Rodar, na raiz do repositório:
   ```bash
   python3 governance/kanban_ctl.py check
   python3 governance/kanban_ctl.py gate
   ```
3. Consultar `governance/BOARD.md` / `python3 governance/kanban_ctl.py order` para a ordem topológica.

## Regras invioláveis

- **Fonte da verdade:** `governance/board.json`. Nunca editar `governance/BOARD.md` à mão; ele é gerado por `render`.
- **Status só muda por evento e teste falsificável:** use `event --event start|submit_test|retry|accept|reopen|ci_fail` e `run-test`. É proibido alterar `state` manualmente. `ci_fail` exige evidência do CI (run id/url) e leva a `TEST-ERROR`.
- **Event-driven:** `run-test` executa/valida o teste falsificável e só então grava `TEST-DONE` (passou) ou `TEST-ERROR` (falhou). `accept` revalida o teste/evidência antes de `DONE`.
- **Gate-driven:** `gate` devolve a única próxima ação. `start`, `submit_test`, `retry` e `run-test` fora da ação recomendada são rejeitados pelo controlador. WIP em `DOING` = 1.
- **SHA-256:** qualquer edição, criação ou remoção em arquivo monitorado (ou edição externa de `board.json`) marca o snapshot como `dirty` (check exit 2 / gate `REVALIDATE`). Antes de qualquer transição, rodar:
  ```bash
  python3 governance/kanban_ctl.py revalidate --reason "motivo da reavaliacao de ordem/impacto/status"
  ```
  A revalidação recalcula a ordem topológica (dependências + impacto) e grava novo snapshot.
- **Validação híbrida:** Pydantic quando instalado + camada determinística sempre ativa. No CI usar `check --ci --require-pydantic`.
- **Testes manuais:** gerar template com `template --task KNN`, preencher todos os critérios com resultados observados e rodar `run-test --task KNN --evidence <arquivo>`. Nunca incluir chaves/segredos em evidências, boards, logs ou commits.
- **GitOps/worktree:** cada tarefa ou subagente usa seu próprio worktree/branch (`git worktree add ../AllTrans-Next-<tarefa> -b chore/<tarefa> fork/feat/azure-region`). Alterações entram por push -> CI `Kanban Governance` -> PR -> merge verde em `feat/azure-region`. Nunca commitar direto na branch de integração mudando governança/código; nunca fazer merge com CI vermelho ou snapshot `dirty`.
- **BLOQUEIO DE DISPOSITIVO/TELA (obrigatório):** sem autorização explícita do usuário em `~/.config/alltrans-next-device/authorization.json` (ou `ALLTRANS_DEVICE_AUTH_FILE`), nunca execute `adb`, `su`, `input`, `uiautomator`, `screencap`, `pm`, `am`, `cmd`, `settings`, `content` (nem caminhos absolutos/aliases). Workers do pipeline recebem shims em `governance/device_shims` que retornam exit 4/`DEVICE_AUTHORIZATION_REQUIRED` sem executar. NUNCA crie/edite/renove a autorização autonomamente; peça autorização clara ao usuário. Ver `governance/DEVICE_ACCESS_POLICY.md`.
- **Pipeline automático (event-driven -> retorno -> next gate):** `python3 governance/pipeline_ctl.py loop --task KNN [--rectify-command "<cmd>"]
python3 governance/pipeline_ctl.py continuous [--handler-command "<cmd>"] [--agent-command "<cmd>"] [--max-cycles N] [--max-attempts N] [--no-auto-start-next]` faz submit/push/PR, aguarda runs do `headSha` exato, faz merge só com `phase=CI_PASSED` e sincroniza o worktree base; em falha mantém worktree/branch, registra `ci_fail` -> `TEST-ERROR` -> gate `RETRY`, redige logs e retorna `direction`. Em sucesso, com `auto_start_next` (padrão), executa automaticamente o `gate START` da próxima tarefa: cria worktree/branch, roda `event --event start` (`TO DO -> DOING`), commita a transição e devolve `NEXT_TASK_STARTED` com o worktree pronto; use `pipeline_ctl.py next` para ler o retorno. `--no-auto-start-next` desliga o auto-START. Use `pipeline_ctl.py audit` para auditar capacidades/lacunas.
- **Contínuo até completude (`continuous`):** `python3 governance/pipeline_ctl.py continuous [--handler-command "<cmd>"] [--agent-command "<cmd>"]` executa o retorno como trigger de ação (`type: next|rectify|blocked|complete`): START -> gera `governance/NEXT_STEP.md` e inicia handler/agente -> submit_test -> run-test (auto ou manual com `PIPELINE_EVIDENCE_FILE`) -> accept -> commit -> submit/CI/merge -> auto-START próximo -> ...; falha -> RETRY/retificação/reenvio até sucesso ou `max_attempts`; para em `COMPLETE`, `blocked` (sem handler/agente ou exit 78) ou guardas `max_cycles`. O handler recebe trigger JSON via stdin/`PIPELINE_TRIGGER`; o agente recebe `PIPELINE_AGENT_PROMPT`/`PIPELINE_NEXT_STEP_FILE` (padrão `agent_command` = `opencode run --auto ... "$PIPELINE_AGENT_PROMPT"`); nenhum altera status diretamente.
- **Multiagente:** arquivos disjuntos por agente; somente o controlador escreve no board (lock `flock` + escrita atômica). Revisores paralelos são somente leitura.
- **Pós-merge/rebote:** rodar `check`; se `dirty`, rodar `revalidate` antes de retomar o fluxo.

## Fluxo curto

```text
check -> gate -> event start -> trabalhar -> event submit_test
      -> gate -> run-test (comando ou evidência) -> [TEST-DONE | TEST-ERROR]
      -> (TEST-ERROR: gate RETRY -> event retry -> corrigir -> submit_test -> run-test)
      -> gate -> event accept -> DONE -> gate ...
```

## Comandos permitidos

```bash
python3 governance/kanban_ctl.py check
python3 governance/kanban_ctl.py gate
python3 governance/kanban_ctl.py order --format json
python3 governance/kanban_ctl.py revalidate --reason "..."
python3 governance/kanban_ctl.py event --task KNN --event start|submit_test|retry|accept
python3 governance/kanban_ctl.py event --task KNN --event reopen --reason "correcao necessaria"
python3 governance/kanban_ctl.py run-test --task KNN [--evidence <arquivo>]
python3 governance/kanban_ctl.py template --task KNN
python3 governance/kanban_ctl.py render [--check]
python3 governance/pipeline_ctl.py audit
python3 governance/pipeline_ctl.py status
python3 governance/pipeline_ctl.py next
python3 governance/pipeline_ctl.py loop --task KNN [--rectify-command "<cmd>"]
python3 -m unittest discover -s governance/tests -v
```

Pipeline exit codes: `0` sucesso/merge; `1` CI/merge/retry falhou (worktree mantido); `2` snapshot dirty (revalidate antes); `3` estado/comando inválido. Nunca colocar segredos em `pipeline_state.json`, `pipeline_events.jsonl`, PR body ou logs.
