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
- **Status só muda por evento e teste falsificável:** use `event --event start|submit_test|retry|accept|reopen` e `run-test`. É proibido alterar `state` manualmente.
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
python3 -m unittest discover -s governance/tests -v
```
