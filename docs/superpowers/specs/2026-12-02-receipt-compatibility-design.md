# Preservação de recibos do Axurion OpenCode

## Objetivo
Preservar instalações gerenciadas ao identificar destinos por caminhos equivalentes e ao atualizar recibos por links simbólicos, sem confundir diretórios distintos ou perder entradas de outros destinos.

## Abordagem e limites
Manter o recibo versionado por destino e a migração única do legado por hash, aprovada pelo usuário; hash não comprova propriedade. Reconhecer aliases existentes pela identidade real do diretório, recusando ambiguidades em vez de usar caixa baixa indiscriminadamente. Preservar symlinks e publicar no alvo, coordenando os escritores pelo mesmo alvo estável e evitando deadlocks com aquisição não bloqueante do par de locks e novas tentativas. Não destruir dados em erros ou links quebrados.

Alternativas consideradas: recusar todos os symlinks prejudica instalações existentes; normalizar caixa globalmente confunde diretórios em volumes case-sensitive; rollback transparente não é possível pois versões antigas sobrescrevem o mapa e ignoram os locks novos.

## Compatibilidade e segurança
Rollback para instaladores antigos após migração é não suportado, conforme decisão do usuário; execução simultânea com versões antigas também não é suportada. Documentar risco de perda de mapa, orientar a não executar instaladores antigos e preservar configurações. Locks são cooperativos; não prometer segurança contra escritores externos ou queda de energia. Windows nativo permanece bloqueador até testado.

## Verificação
Testes em diretórios temporários: aliases equivalentes e distintos em filesystem sensível a caixa, symlinks de recibo e homes diferentes apontando ao mesmo alvo, migração, falhas e concorrência. Executar regressões e suíte offline; revisão independente e validação nativa Windows antes de release.
