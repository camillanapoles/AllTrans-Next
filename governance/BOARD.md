# Kanban — AllTrans-Next

> Arquivo gerado por `python3 governance/kanban_ctl.py render`. Não edite manualmente; use eventos e `revalidate`.

- **Governança:** [KANBAN_GOVERNANCE.md](KANBAN_GOVERNANCE.md)
- **Instruções para agentes:** [AGENTS.md](AGENTS.md)
- **Validação:** híbrida (Pydantic quando disponível + camada determinística sempre ativa)
- **Snapshot SHA-256:** `clean` (tree `0ba64bcb325b3d75`)
- **Gate atual:** `RETRY` `K17` — Tarefa com teste falsiavel falhou; corrigir e reenviar para teste.
- **Próximo comando:** `python3 governance/kanban_ctl.py event --task K17 --event retry --reason '<correcao>'`

## Agrupamento por estado (Kanban)

| Estado | Qtd | Tarefas |
|---|---:|---|
| `[TO DO]` | 3 | K12, K14, K16 |
| `[DOING]` | 0 | — |
| `[DO-TEST]` | 0 | — |
| `[TEST-DONE]` | 2 | K09, K11 |
| `[TEST-ERROR]` | 1 | K17 |
| `[DONE]` | 16 | K01, K02, K03, K04, K05, K06, K07, K08, K10, K13, K18, K20, K22, K15, K21, K19 |

Resumo: [TO DO]=3, [DOING]=0, [DO-TEST]=0, [TEST-DONE]=2, [TEST-ERROR]=1, [DONE]=16

## Ordem topológica sequencial (dependências + impacto)

| Ordem | ID | Funcionalidade | Estado | Impacto | Depende de | Teste falsiável |
|---:|---|---|---|---|---|---|
| 1 | K01 | Fork camillanapoles/AllTrans-Next, Actions e secrets de assinatura | `[DONE]` | critical | — | `command` |
| 2 | K02 | Regiao Azure configuravel + header Ocp-Apim-Subscription-Region (default westus3) | `[DONE]` | high | K01 | `command` |
| 3 | K03 | Erros HTTP visiveis no log + dica especifica para 401 Azure | `[DONE]` | high | K02 | `command` |
| 4 | K04 | Redigir SubscriptionKey em logs de debug | `[DONE]` | high | K01 | `command` |
| 5 | K05 | Backup/restore JSON versionado via SAF (global + por app, aviso de chave plaintext) | `[DONE]` | high | K01 | `manual` (requer `K13`) |
| 6 | K09 | Corrigir falha de compilacao do backup (SharedPreferences.Editor.putAll inexistente no Android) | `[TEST-DONE]` | critical | K05(DO-TEST) | `command` |
| 7 | K06 | Doctor in-app agrupado (sistema/root, modulo, provedor, app alvo, backup) + remediacao copiavel | `[DONE]` | high | K02, K03, K04, K05(DO-TEST) | `manual` (requer `K13`) |
| 8 | K07 | Teste de app alvo via Doctor (instalado/habilitado/prefs/escopo + abrir app + logs/CLI) | `[DONE]` | high | K06(DO-TEST), K05(DO-TEST) | `manual` (requer `K13`) |
| 9 | K08 | UX Azure: resumos, botao Test Azure Translator Connection e pt-BR | `[DONE]` | high | K02, K03 | `manual` (requer `K13`) |
| 10 | K10 | Build CI + publicar release 1.9.11 com changelog | `[DONE]` | critical | K02, K03, K04, K05(DO-TEST), K06(DO-TEST), K07(DO-TEST), K08(DO-TEST), K09 | `command` |
| 11 | K11 | Verificar APK: versao, assinatura, SHA-256, alinhamento 16 KB | `[TEST-DONE]` | high | K10 | `command` |
| 12 | K13 | Instalar 1.9.11 no aparelho e executar gate runtime (backup prefs, desinstalar 1.9.8 oficial, instalar, testar Azure/Doctor/app alvo/backup-restore) | `[DONE]` | critical | K10, K11 | `manual` |
| 13 | K18 | Hardening publico: allowBackup, feedback legado, README/privacidade, publicar so APK release, GPLv3 | `[DONE]` | high | K10, K13 | `manual` |
| 14 | K20 | Definir identidade publica: novo app ID + keystore + authorities OU consentimento/merge upstream | `[DONE]` | high | K13 | `manual` |
| 15 | K22 | Pipeline automático GitHub Actions -> retorno local -> merge/retry -> próximo gate | `[DONE]` | high | K01(DONE), K10(DONE) | `command` |
| 16 | K15 | Ajustar default de AzureRegion para branco/Global e textos para lancamento publico | `[DONE]` | medium | K02, K13 | `manual` |
| 17 | K21 | Build CI + verificacao do candidato publico (novo versionCode/assinatura) + reteste runtime | `[DONE]` | high | K15, K18, K20, K13, K11 | `manual` |
| 18 | K17 | Criar repo Xposed-Modules-Repo/<applicationId> e abrir issue [submission] <applicationId> | `[TEST-ERROR]` | high | K20, K21, K18 | `manual` |
| 19 | K12 | Limpar rascunho antigo v1.9.10 | `[TO DO]` | low | K10 | `command` |
| 20 | K19 | Registrar handoff/estado no AGENTS.md do workspace e do repo | `[DONE]` | low | K10, K11 | `command` |
| 21 | K14 | Rotacionar a chave Azure exposta no chat | `[TO DO]` | optional | K13(DONE) | `manual` |
| 22 | K16 | Migrar para libxposed API 102 (opcional; recomendacao: nao executar) | `[TO DO]` | optional | K01, K13 | `manual` |
