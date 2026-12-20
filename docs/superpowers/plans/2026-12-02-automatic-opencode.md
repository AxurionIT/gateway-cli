# Instalação automática do Axurion OpenCode — plano

> Execução: usar `executing-plans` ou `subagent-driven-development`; implementar cada ciclo com teste falhando antes da correção.

**Objetivo:** instalar e iniciar o fork automaticamente, sem substituir ou iniciar silenciosamente o OpenCode oficial.

**Arquitetura:** reutilizar `gateway_cli/opencode_install.py`; integrar instalação e descoberta ao bootstrap e ao fluxo do CLI; tratar offline explicitamente e não depender de atualização imediata do PATH.

**Tecnologia:** Python 3.11+, unittest, PowerShell e shell existentes.

**Especificação:** `docs/superpowers/specs/2026-12-02-automatic-opencode-design.md`.

## Restrições
- Preservar alterações já existentes na branch e a instalação oficial.
- Não executar inferências reais nem alterar aliases, plugins ou configuração do gateway.
- Verificar checksum e manter proteção contra sobrescrita de arquivos não gerenciados.
- Não executar rede no modo offline; relatar que o fork não está disponível e como instalá-lo depois.

## Casos prioritários de revisão
- Somente OpenCode oficial presente: instalar o fork, nunca iniciar oficial sem confirmação.
- Fork gerenciado fora do PATH: descobrir e iniciar pelo caminho absoluto.
- Download ou verificação falha: reportar erro e ação de recuperação sem sucesso falso.
- Instalação offline sem fork: não efetuar download nem invocar winget.
- Fork já instalado ou destino não gerenciado: evitar download desnecessário e não sobrescrever arquivo alheio.

### 1. Descoberta e execução
**Arquivos:** `gateway_cli/harnesses/adapters.py`, `gateway_cli/cli.py`, `tests/test_opencode_distribution.py` e testes de execução afetados.
- [ ] Acrescentar testes para descoberta do fork no PATH e diretório gerenciado, precedência sobre oficial, ausência de fallback silencioso e confirmação explícita do oficial; verificar falha inicial.
- [ ] Implementar descoberta e escolha explícita no ponto de lançamento, garantindo funcionamento não interativo sem fallback.
- [ ] Executar os testes relevantes e corrigir regressões relacionadas à descoberta.

### 2. Bootstrap e instalação
**Arquivos:** scripts de bootstrap e instalador identificados no repositório, `gateway_cli/cli.py`, testes de instalador e `tests/test_opencode_distribution.py`.
- [ ] Rastrear os caminhos padrão, `--setup`, `--no-setup` e offline em Windows, Linux e macOS.
- [ ] Adicionar testes para instalação automática mesmo com oficial presente, instalação já existente, falha/checksum, ausência de rede offline e PATH não atualizado; verificar que falham antes da implementação.
- [ ] Integrar `opencode_install.install(home, launcher_bin(home))` ao ponto correto, propagar offline, preservar o executável oficial e apresentar falhas e recuperação.
- [ ] Executar testes direcionados, incluindo os de bootstrap de cada plataforma disponíveis.

### 3. Documentação e validação
**Arquivos:** `README.md` e documentação pertinente.
- [ ] Documentar instalação padrão, offline, erro, recuperação e uso explícito do oficial.
- [ ] Executar suíte Python pertinente e verificar scripts, build e smoke tests disponíveis sem inferência real.
- [ ] Revisar diff e verificar que mudanças anteriores e arquivos do usuário foram preservados; relatar limitações por plataforma e não publicar sem autorização.
