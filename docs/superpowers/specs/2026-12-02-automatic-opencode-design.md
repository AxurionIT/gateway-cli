# Instalação automática do Axurion OpenCode

## Objetivo
A instalação padrão do Gateway CLI deve instalar o Axurion OpenCode e iniciar o fork, inclusive quando o OpenCode oficial já está instalado.

## Abordagem
Reutilizar o instalador de releases existente, com verificação de SHA-256, em vez de instalar o pacote oficial via npm. Preservar o executável oficial e permitir seu uso apenas após confirmação explícita, nunca como fallback silencioso. Manter as melhorias de PATH posteriores à beta.12.

## Requisitos
- Evitar download quando um fork já estiver disponível; localizar também o executável instalado no diretório gerenciado, mesmo sem PATH atualizado.
- Instalar automaticamente no fluxo padrão, reportar falhas e como repetir com `axurion install-opencode`, sem anunciar sucesso completo.
- Offline não deve baixar nem tentar instalar Python via winget; explicar a ausência do fork e como instalá-lo depois.
- Não substituir executáveis existentes não gerenciados nem o OpenCode oficial.
- Não modificar aliases, plugins ou configuração do gateway nem executar inferências reais.
- Cobrir setup, execução, falhas, offline e diferenças de plataforma com testes; atualizar documentação.
- Não publicar sem validação e autorização apropriadas.
