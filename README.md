# Axurion Gateway CLI

Digite **`axurion`** na pasta do seu projeto para abrir o [OpenCode oficial](https://opencode.ai/) com o provedor Axurion selecionado. Seus outros provedores e assinaturas continuam disponíveis.

O instalador aproveita o OpenCode que você já tem. Se não encontrar o programa, oferece instalar a versão oficial. **Você não precisa instalar Python, Node.js ou WSL.**

## Instalação rápida

Tenha em mãos a URL do gateway e a chave de API. Copie o bloco do seu sistema para um terminal interativo.

> Os downloads abaixo dependem da publicação da **v1.3.0-beta.1** em [GitHub Releases](https://github.com/AxurionIT/gateway-cli/releases). Se essa versão ainda não aparecer, use o [pacote local](#instalação-local). A beta.14 usa o instalador antigo.

### Windows x64 · PowerShell

Abra o PowerShell e cole o bloco inteiro. Ele baixa o [install.ps1](install.ps1) em uma pasta temporária e o executa.

```powershell
$script = Join-Path $env:TEMP "axurion-$([guid]::NewGuid()).ps1"
Invoke-WebRequest -UseBasicParsing -Uri 'https://github.com/AxurionIT/gateway-cli/releases/download/v1.3.0-beta.1/install.ps1' -OutFile $script -ErrorAction Stop
& $script
```

Quando terminar, execute `axurion` no mesmo PowerShell.

### Linux e macOS · Terminal

O [install.sh](install.sh) detecta o sistema e o processador. Ele atende Linux com glibc em x64 e ARM64 e macOS em Intel e Apple Silicon. O comando usa `curl` e Bash.

```bash
curl -fsSL --proto '=https' --proto-redir '=https' https://github.com/AxurionIT/gateway-cli/releases/download/v1.3.0-beta.1/install.sh | bash
```

Abra um novo terminal e execute `axurion`. Para começar na janela atual, use `~/.local/bin/axurion`.

## Primeira configuração

1. **Base URL** — pressione Enter para usar `https://ai.axurion.com.br/v1` ou informe a URL do seu gateway compatível com OpenAI, incluindo `/v1`.
2. **OpenCode** — se aparecer a pergunta de instalação, pressione Enter para aceitar. Se preferir instalar depois, execute `axurion install opencode` quando quiser concluir a integração.
3. **API Key** — cole a chave e pressione Enter. Os caracteres ficam ocultos.
4. **Slim (opcional)** — no OpenCode 2.4.3 ou mais recente, responda `s` para instalar o plugin e ativar o preset global Axurion. Pressione Enter para manter sua configuração atual.

A CLI consulta `/models` sem enviar um prompt. Se a chave tiver acesso a `astra-coding`, esse será o modelo inicial em uma instalação nova. Se houver apenas outro modelo, a CLI usa esse modelo. Se houver vários e o padrão estiver indisponível, você escolhe um da lista.

Para começar, execute este comando na pasta do projeto.

```sh
axurion
```

O comando abre o `opencode` normal com o modelo Axurion selecionado para a nova sessão. Para trocar de modelo dentro do OpenCode, use `/models`. Se você já tinha escolhido outro cliente como padrão, execute `axurion default opencode` uma vez.

## Agentes do OpenCode com Slim

O [oh-my-opencode-slim](https://github.com/alvinunreal/oh-my-opencode-slim) permite distribuir tarefas entre agentes. Para habilitar depois da instalação, execute `axurion slim`. A CLI usa o instalador de plugins do próprio OpenCode. Se o Slim já estiver registrado, a CLI aproveita a instalação existente.

O comando **ativa o preset global `axurion`** e preserva os outros presets. Isso também afeta as sessões abertas diretamente com `opencode`. Ao criar o preset, a CLI usa os modelos abaixo. Se algum estiver fora do catálogo da sua chave, o agente correspondente recebe o modelo padrão da CLI.

| Opção | Modelo inicial | Função |
| --- | --- | --- |
| `--orchestrator` | `astra-coding` | Planeja, delega e confere os resultados |
| `--fixer` | `axurion-coding` | Implementa as alterações delegadas |
| `--oracle` | `astra-coding` | Analisa arquitetura e problemas complexos |
| `--explorer` | `astra-flash` | Pesquisa o código e a documentação |
| `--designer` | `astra-coding` | Trabalha na interface e na experiência de uso |

Para aplicar a mesma distribuição a um preset já existente, confira os IDs com `axurion models` e execute o comando abaixo.

```sh
axurion slim --orchestrator astra-coding --fixer axurion-coding --oracle astra-coding --explorer astra-flash --designer astra-coding
```

Você pode mudar uma função por vez. As demais mantêm seus modelos. A CLI valida os IDs no catálogo local do OpenCode, que você atualiza com `axurion sync opencode`. Use `/reload` e abra uma nova sessão. Uma sessão anterior pode manter o modelo escolhido nela. Para conferir se o plugin carregou, use `/plugins`.

Para usar o **Gemini Helium High como executor principal** e manter o Fixer com `axurion-coding` como alternativa, veja [ativar o Antigravity via ACP](docs/helium.md). Essa opção exige uma conta do Antigravity e o comando `agy`.

## Comandos úteis

| O que você quer fazer | Comando |
| --- | --- |
| Retomar a última sessão | `axurion continue` |
| Listar os modelos disponíveis para a chave | `axurion models` |
| Mudar o modelo das próximas sessões | `axurion model ID_DO_MODELO` |
| Consultar a conexão e a autenticação | `axurion status` |
| Ver qual OpenCode foi encontrado | `axurion doctor opencode` |
| Trocar a URL ou refazer a configuração | `axurion setup` |
| Trocar apenas a chave salva | `axurion login` |
| Atualizar os modelos no OpenCode | `axurion sync opencode` |
| Verificar se existe atualização da CLI | `axurion update --check` |
| Atualizar a CLI | `axurion update` |
| Ver todos os comandos | `axurion --help` |

Para testar uma resposta real, execute `axurion test` e confirme o envio. **Esse teste consome cota.** Os comandos `status` e `models` consultam apenas o catálogo.

## Se algo der errado

**O terminal não reconhece `axurion`.** Abra um novo terminal. Se o problema continuar, teste o caminho completo no PowerShell com `& "$env:LOCALAPPDATA\Axurion\bin\axurion.cmd" --version` ou no Linux e macOS com `~/.local/bin/axurion --version`. Se funcionar, adicione a pasta do executável ao `PATH` do usuário.

**O catálogo está vazio ou o gateway retorna 403.** Confira a URL e as permissões de modelos e rotas da chave. Se a configuração inicial foi interrompida, repita `axurion setup`. Se a chave já estiver configurada, execute `axurion sync opencode` após corrigir as permissões.

**O OpenCode mudou de versão ou o provedor sumiu.** Execute `axurion sync opencode`. A CLI detecta o formato do OpenCode v1 ou v2 e preserva os outros provedores e os comentários do arquivo JSONC. Se a entrada `axurion` foi editada manualmente, revise o conflito antes de sincronizar.

## Chave e configurações

A CLI usa o cofre do sistema quando disponível. Sem um cofre compatível, avisa antes de solicitar a chave e usa um **arquivo local sem criptografia**. Para fornecer a chave pelo ambiente, use `axurion setup --storage env`. A variável `AXURION_API_KEY` tem prioridade sobre a chave salva.

Ao iniciar pelo comando `axurion`, a CLI fornece a chave ao processo do OpenCode. O arquivo de configuração do provedor contém apenas uma referência à variável. Se abrir `opencode` diretamente, forneça `AXURION_API_KEY` no ambiente para usar o provedor Axurion.

- `axurion logout` apaga a chave armazenada localmente. A chave continua válida no gateway.
- `axurion uninstall opencode` remove a integração gerenciada e mantém o OpenCode instalado.
- Para outros clientes, consulte o [guia de integrações](docs/multi-harness.md).

## Instalação local

Se recebeu um ZIP completo, extraia o conteúdo e abra o terminal na pasta que contém o script e a subpasta `dist`. A pasta `dist` precisa conter `gateway-cli.pyz`, o executável do seu sistema e os dois arquivos `.sha256`.

**Windows PowerShell**

```powershell
.\install.ps1
```

**Linux e macOS**

```bash
bash ./install.sh
```

Para instalar apenas a CLI sem acessar a rede, use `.\install.ps1 -Offline -NoSetup` no Windows ou `bash ./install.sh --offline --no-setup` no Linux e macOS. Quando tiver conexão, execute `axurion setup`.

<details>
<summary>Desenvolvimento e testes</summary>

O ZIP de código-fonte do GitHub não inclui os executáveis. Para gerar o pacote local no sistema de destino, use Python 3.13 em um ambiente virtual e execute os comandos abaixo na raiz do repositório.

```sh
python -m pip install pyinstaller==6.22.3 keyring==25.7.0
python scripts/build_runtime.py
python -m unittest discover -s tests -v
```

O build grava os arquivos em `dist/`. Depois, siga as instruções de instalação local.

</details>
