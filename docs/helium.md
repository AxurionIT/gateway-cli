# Gemini Helium High como executor principal

O Astra Coding coordena a implementação no OpenCode. O [Slim](https://github.com/alvinunreal/oh-my-opencode-slim/blob/master/docs/acp-agents.md) disponibiliza o agente `@helium`, que chama o [Antigravity CLI por ACP](https://antigravity.google/docs/ide/extensions/acp/). O Fixer continua disponível com `axurion-coding`.

## Ativar

1. Instale o Antigravity CLI, faça login com sua conta e confira se `agy models` lista Gemini Helium. Use `agy acp --help` para verificar o suporte a ACP.
2. Confira se `axurion models` inclui `astra-coding` e `axurion-coding`. Caso tenha alterado as permissões da chave, execute `axurion sync opencode`.
3. Execute o comando abaixo. Ele ativa o preset global do Slim e adiciona a entrada `acpAgents.helium`. A CLI preserva os outros agentes e faz backup da configuração anterior.

```sh
axurion slim --helium --orchestrator astra-coding --fixer axurion-coding
```

Se o OpenCode já estiver aberto, use `/reload` e inicie uma nova sessão. O comando `axurion opencode -- debug agents` permite conferir o registro de `helium`, `orchestrator` e `fixer`.

## Como a execução funciona

- O Astra recebe instruções para delegar primeiro a implementação ao Helium e revisar o resultado. O modelo mostrado no OpenCode para `@helium` é o do agente que chama `acp_run`.
- O componente local inicia `agy acp` e confirma `model=gemini-helium` e `thought_level=high` antes de entregar a sessão. Se o Antigravity não confirmar ambos, a tarefa não é enviada.
- Em caso de indisponibilidade, cota esgotada ou falha, o Astra é orientado a verificar se o Helium parou, revisar as alterações parciais e delegar ao Fixer apenas o trabalho restante. Essa decisão depende do orquestrador. Em caso de cancelamento, recusa de permissão ou execução incerta, a instrução é parar e consultar o usuário.

O Antigravity usa sua conta e cota próprias. As tarefas e os arquivos consultados podem ser processados pelo serviço externo. A configuração mantém `permissionMode` em `ask`. Revise as solicitações antes de autorizar.

Para voltar ao fluxo sem Antigravity, remova somente a entrada `acpAgents.helium` do arquivo `oh-my-opencode-slim.json` ou `.jsonc` e recarregue o OpenCode. Os modelos do preset Axurion permanecem configurados.
