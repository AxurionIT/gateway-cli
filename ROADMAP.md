# Gateway CLI roadmap

## M2 — Session & Configuration Management

**Entregue na beta `v1.2.0-beta.8`**, com as limitações nativas documentadas.

- [x] Comandos de modelo e effort persistentes sem novo setup ou solicitação de chave, com atualização do perfil Codex gerenciado existente e testes locais.
- [x] Retomada por `continue`, `resume` e ID delegada aos harnesses; limitações e precedência nativa documentadas.
- [x] Validar retomada real sem inferência: OpenCode exibiu o título da sessão existente e o seletor; Codex 0.172.0 exibiu histórico de uma sessão sintética isolada. Isso não valida inferência nem afinidade.
- [x] Limitações nativas de Pi e Claude e compatibilidade não validada documentadas.
- [x] Validar instalação, atualização e rollback: testes com fixtures isolados em CI multiplataforma; no macOS, após atualização do pacote publicado, o launcher preserva Python dedicado e `doctor` confirma cofre e chave disponíveis. O acesso real ao cofre Windows não foi exercitado.
- [x] Suíte local de 92 testes e CI em Linux, macOS e Windows aprovados; beta publicada, checksum conferido e pacote instalado validado.

O roadmap de roteamento do gateway é separado, em `docs/roadmap.md`; nenhuma alteração no serviço de produção é necessária para este marco.

## M9 — Orchestrator Kit experimental

**Em desenvolvimento; não entregue em release.**

- [x] Publicar o artefato experimental no fork, fixar URL e SHA-256 e validar download, extração e carregamento no Axurion v2.4.2 em macOS.
- [x] Implementar no código a integração process-local inline em modo standalone para `axurion-opencode` e o opt-out por execução `--no-orchestrator`; o fallback para `opencode` original não injeta o plugin automaticamente. A sincronização legada compartilha somente o provider, não o plugin.
- [x] Configurar os tiers `router` e `fast` para `axurion/axurion-flash`; `reasoning`, `code` e `review` para `axurion/axurion-coding`. A disponibilidade real dos modelos ainda deve ser validada.
- [x] Implementar scanner conservador de configurações, incluindo todos os overlays pessoais de projetos: um conflito em outro projeto pode impedir a injeção. Opções ou diretórios ambíguos e subcomandos nativos também podem fazê-lo.
- [ ] Validar precedência de seleção explícita e o comportamento com tier indisponível: agente primário pode usar fallback, enquanto subagente pode falhar com modelo indisponível. Retomadas e seleção explícita de agente não recebem um novo agente padrão automático.
- [ ] Validar warnings em falhas de instalação ou integração e continuidade normal do OpenCode. O carregamento assíncrono de plugins pode iniciar a sessão em Build antes de o orchestrator estar disponível.
- [ ] Validar o fluxo completo com o artefato publicado, OpenCode e gateway reais antes de declarar o marco entregue. `axurion --no-orchestrator` ou `axurion opencode --no-orchestrator` reverte a injeção automática naquela execução, sem remover plugin configurado pelo usuário ou arquivos em cache.
