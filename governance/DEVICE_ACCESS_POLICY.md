# Política de bloqueio determinístico de acesso ao dispositivo/tela

**Regra obrigatória:** é proibido executar qualquer acesso ao dispositivo ou à tela do aparelho
sem **autorização explícita e clara do usuário**. O padrão é **negar** (deny-by-default).

## O que é bloqueado sem autorização

| Ferramenta | Escopo exigido |
|---|---|
| `adb` (incluindo `adb shell`, instalar/desinstalar, `input`, `screencap`) | `device` |
| `input`, `uiautomator`, `screencap` | `screen` (aceito por `device` ou `all`) |
| `pm`, `am`, `cmd`, `settings`, `content` | `device` |
| `su` (root/acesso privilegiado ao dispositivo) | `root` |

Os workers acionados pelo pipeline (`handler-command`, `--agent-command`, retificações) recebem
`governance/device_shims` no início do `PATH`. Os shims (`adb`, `su`, `input`, `uiautomator`,
`screencap`, `pm`, `am`, `cmd`, `settings`, `content`) chamam `governance/device_guard.py` antes
de qualquer execução real. Sem autorização válida, o guard retorna **exit 4**, imprime JSON com
`"blocked": true` e `"error": "DEVICE_AUTHORIZATION_REQUIRED"` e **não executa o comando**.

Burlar os shims usando caminho absoluto, alias, cópia de binário, shell root ou outro nome é
violação da política de governança. CI não tem aparelho e não deve tentar acesso ao dispositivo.

## Autorização explícita do usuário

Arquivo padrão (fora do repositório, modo `600`):

```text
~/.config/alltrans-next-device/authorization.json
```

Pode ser sobrescrito por `ALLTRANS_DEVICE_AUTH_FILE` (o mesmo caminho deve ser visível ao worker).

Formato:

```json
{
  "schema_version": 1,
  "authorized": true,
  "granted_by": "user",
  "granted_at": "2026-12-24T00:00:00Z",
  "expires_at": "2026-12-24T00:15:00Z",
  "task_id": "K21",
  "scopes": ["screen", "device"],
  "reason": "Autorizo o teste runtime/instalacao do candidato publico nesta janela."
}
```

Regras determinísticas de validação:

- `authorized` deve ser exatamente `true` (booleano);
- `granted_by` e `reason` não vazios;
- `scopes` lista não vazia com `screen`, `device`, `root`, `install` ou `all`;
- `expires_at` ISO-8601 UTC futuro (expirado/ inválido = bloqueado);
- `task_id` igual ao `PIPELINE_TASK` do worker (ou `"*"` para qualquer tarefa);
- qualquer falha resulta em exit 4 e nenhuma execução.

O usuário pode criar o arquivo manualmente ou executar explicitamente:

```bash
python3 governance/device_guard.py authorize \
  --scope screen --scope device --task K21 --minutes 15 \
  --reason "teste runtime autorizado" \
  --confirm AUTORIZO_ACESSO_DISPOSITIVO
```

**Agentes/workers não podem criar, editar, renovar ou apagar esse arquivo autonomamente.**
Autorização só existe por ação explícita do usuário; deve ser curta (minutos) e revogada
apagando o arquivo. O guard registra apenas tool/scope/task/allowed/reason em
`~/.config/alltrans-next-device/device_guard.log` (sem argumentos/chaves).

## Sem autorização

Se um gate/tarefa exigir tela, instalação ou dispositivo e não houver autorização válida:

1. o worker deve parar e retornar `blocked`/pedido de autorização clara ao usuário;
2. não deve tentar contornar o guard;
3. o teste em tela pode ser dispensado pela regra de waiver quando não houve mudança funcional
   (build/assinatura/hash/16KB continuam obrigatórios).

## Verificação

```bash
python3 governance/device_guard.py check --scope screen
python3 -m unittest governance.tests.test_device_guard -v
```
