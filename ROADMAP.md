# Gateway CLI roadmap

## M2 — Session & Configuration Management

**Em andamento; não pronto para release.**

- [x] Comandos de modelo e effort persistentes sem novo setup ou solicitação de chave, com atualização do perfil Codex gerenciado existente e testes locais.
- [x] Retomada por `continue`, `resume` e ID delegada aos harnesses; limitações e precedência nativa documentadas.
- [x] Validar retomada real sem inferência: OpenCode exibiu o título da sessão existente e o seletor; Codex 0.172.0 exibiu histórico de uma sessão sintética isolada. Isso não valida inferência nem afinidade.
- [x] Limitações nativas de Pi e Claude e compatibilidade não validada documentadas.
- [ ] Validar instalação, atualização e rollback preservando interpretador e keyring, incluindo Windows em CI. No macOS, o Python dedicado detecta o cofre existente; testes de launcher e rollback usam fixtures isolados.
- [ ] Rodar suíte completa e CI multiplataforma; publicar e validar beta instalada.

O roadmap de roteamento do gateway é separado, em `docs/roadmap.md`; nenhuma alteração no serviço de produção é necessária para este marco.
