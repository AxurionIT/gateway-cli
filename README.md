# Axurion Gateway CLI · v1.2.0-beta.14

A cross-platform client for the Axurion AI Gateway, built around CLIProxyAPI and virtual models such as `astra-coding`. The server remains responsible for quota-aware routing, fallbacks, and session affinity.

## Quick installation

Install the Gateway CLI and Axurion OpenCode together. Choose your terminal and run **one command**; then follow the setup prompts.

### macOS / Linux

```sh
curl -fsSL --proto '=https' --proto-redir '=https' https://github.com/AxurionIT/gateway-cli/releases/download/v1.2.0-beta.14/install.sh | bash
```

### Windows · PowerShell

```powershell
$installer = Join-Path $env:TEMP 'axurion-install.ps1'; Invoke-WebRequest -Uri 'https://github.com/AxurionIT/gateway-cli/releases/download/v1.2.0-beta.14/install.ps1' -OutFile $installer -ErrorAction Stop; & $installer
```

### Windows · CMD

```cmd
powershell -NoProfile -Command "$installer = Join-Path $env:TEMP 'axurion-install.ps1'; Invoke-WebRequest -Uri 'https://github.com/AxurionIT/gateway-cli/releases/download/v1.2.0-beta.14/install.ps1' -OutFile $installer -ErrorAction Stop; & $installer"
```

After installation, open a **new terminal** and run `axurion`. When prompted, enter your Gateway URL and API key. To check the selected executable, run `axurion doctor opencode`.

Python 3.11+ is required. On Windows, if it is missing, the installer offers to install Python 3.13 using `winget` with your confirmation. On macOS/Linux, install Python 3.11+ first if needed. If PowerShell execution policy blocks scripts, use the direct method below; the installer does not change security policies.

The installers verify the downloaded archives against their release SHA-256 checksums (not independent signatures). The official OpenCode, if installed, is left untouched.

Use `bash install.sh --no-setup` or `./install.ps1 -NoSetup` to install or update only, without prompting for a key or modifying the profile. `--offline` / `-Offline` avoids network downloads and requires the complete local distribution. If Axurion OpenCode is absent, install it later with `axurion install-opencode`. The installer configures the user PATH automatically on Windows and for Bash/Zsh on macOS and Linux; open a new terminal afterward.

### Publishing a release

The release workflow tests on Linux, macOS, and Windows before publishing the tagged build and its SHA-256 checksum. Beta versions are marked as prereleases and must be installed using their versioned URLs, not `releases/latest`.

### macOS and Linux

Extract the ZIP, open a terminal in the `gateway-cli` folder, and run:

```sh
bash install.sh
```

The installer creates its own virtual environment, attempts to install `keyring` from PyPI to use the system vault, and then prompts for the Base URL and API Key. It does not use sudo. Bash and Zsh are configured automatically; for another shell, add `~/.local/bin` to its PATH:

```sh
export PATH="$HOME/.local/bin:$PATH"
```

To make this persistent, add that line to `~/.zshrc` (zsh) or your shell's configuration file. Alternatively, run `~/.local/bin/axurion` directly.

### Windows

Open PowerShell in the extracted folder:

```powershell
.\install.ps1
```

If the execution policy blocks scripts, use the direct method below instead of changing managed policies. The installer adds `%LOCALAPPDATA%\Axurion\bin` to the user's PATH. Open a new terminal afterward, or run the launcher directly:

```powershell
& "$env:LOCALAPPDATA\Axurion\bin\axurion.cmd" status
```

### Direct / offline installation

Download `gateway-cli.pyz`, which contains the CLI code with no mandatory external dependencies:

```sh
python3 gateway-cli.pyz install --setup
```

On Windows, use `py -3 gateway-cli.pyz install --setup`. If no vault is available, explicitly choose `env` or `file`. You can also use `bash install.sh --offline` or `./install.ps1 -Offline` in the complete distribution. Offline mode does not install dependencies.

Another option for developers: run `pipx install '.[secure]'` in the source folder, followed by `axurion setup` (pipx maintains the Python environment).

### Axurion OpenCode

The standard online installation automatically installs the customized OpenCode binary from the latest stable Axurion fork release, even if official OpenCode is already installed. If installation fails, the Gateway CLI remains installed, the installer reports failure, and you can retry with `axurion install-opencode`. Run that command later to update the fork. The release archive is checked against its SHA-256 file (from the same release, not an independent signature). The executable is installed alongside the Gateway CLI as `axurion-opencode`; add that directory to PATH. No existing `opencode` executable is replaced. If there is no published fork release yet, installation reports an error and leaves existing binaries untouched.

When OpenCode is the selected harness, `axurion` and `axurion opencode` use `axurion-opencode` from PATH or the managed installation directory. If unavailable, the official `opencode` is offered only with explicit interactive confirmation; it is never selected silently. `axurion doctor opencode` reports the chosen executable and version. Existing OpenCode configuration and data are shared; the customized binary disables OpenCode's automatic updater when launched by the Gateway CLI so updates are managed with `axurion install-opencode`.

**Receipt compatibility:** After the installation receipt is migrated to the newer per-destination format, using or rolling back to an older installer is not supported: it may overwrite the receipt map and lose entries for other destinations. Do not run old and new installers simultaneously, and preserve your existing configuration. Receipt locks are cooperative; they do not protect against writers that ignore them or guarantee safety during a power failure. Sharing receipts across OS users may require appropriate permissions on the lock files and directories. With an extremely restrictive umask (such as `0777`), initial directory creation or concurrent lock acquisition may fail; create the directories with appropriate permissions and retry with a suitable umask.

**Platform validation:** This work has not been validated natively on Linux or Windows. On Windows, replacing an existing receipt may discard its NTFS alternate data streams and change its owner, DACL, or other security metadata; the temporary file may inherit directory permissions. Receipts contain installation paths and hashes, and may retain existing extra fields. Use a private installation directory, and review its access permissions before installing or updating. Antivirus, open handles, or filesystem restrictions may prevent replacement. Linux metadata preservation covers the owner, group, mode, and accessible extended attributes but has not been verified against all filesystem or security mechanisms. These limitations must be resolved and tested before a stable release.

### OpenCode launch behavior

Recognized native subcommands such as `axurion opencode models`, `axurion opencode reload`, and `axurion opencode session list` are passed to OpenCode without Gateway setup or an injected `--standalone`. Their native arguments are forwarded; `run` and `mini` instead use the session-launch path. Wrapper `--yolo` is rejected for the other native subcommands.

Some grouped short options are rejected conservatively when followed by permission flags. If `run -cf=a.txt --auto` or `run -cf -1 --auto` is rejected, separate them as `run -c -f=a.txt --auto` or `run -c -f=-1 --auto` respectively.

For session launches, `--server URL` targets an explicit server and `--no-standalone` disables the wrapper's default standalone launch. In either case the CLI does not inject Gateway provider, model, effort, plugins, or credentials, and removes `AXURION_API_KEY` from the child environment. Configure what is needed on the server. **`--no-standalone` does not guarantee connection to an existing server:** OpenCode may start another private or shared server. Wrapper `--model` and `--effort` overrides are rejected for these launches. Other inherited environment variables and existing OpenCode configuration are not cleared; this is not an environment or security sandbox.

### Orchestrator Kit

Axurion OpenCode sessions automatically use the Orchestrator Kit when the selected Gateway model is confirmed in the model catalogue. The first launch downloads a pinned, SHA-256-verified kit; existing installations are preserved. If the kit or catalogue is unavailable, the CLI warns and launches without automatic Orchestrator activation. Existing Orchestrator configuration takes precedence. Pass `--no-orchestrator` to disable automatic activation for one launch. On resume, the session's agent and primary model are not overridden, but the kit's delegated tiers use the Gateway model currently configured. The CLI does not change your shared OpenCode configuration.

The catalogue is checked synchronously on eligible launches, so an unavailable or slow network can delay startup; the first kit download can add further delay. The compatibility check currently inspects personal overlays for all projects, so configuration in an unrelated project can prevent automatic activation in the current one. For ambiguous variable references in plugin configuration, the CLI conservatively skips automatic activation rather than resolving potentially sensitive values. These are known limitations, not evidence that the kit was loaded.

### Optional OpenCode plugins

Context7 and Superpowers can be installed explicitly with the native plugin manager:

```sh
axurion plugin add @upstash/context7-opencode@0.2.2
axurion plugin add 'superpowers@git+https://github.com/obra/superpowers.git'
```

Context7 connects to an external service and may require authentication via `/mcps`. The Superpowers package listed as `superpowers-opencode-fork-dev-test` targets OpenCode V1; the command above uses the official V2-compatible plugin instead. These commands modify your global OpenCode configuration and require network access.

### OpenCode plugins

Use `axurion plugin add ...`, `axurion plugin list`, `axurion plugin check ...`, `axurion plugin update ...`, or `axurion plugin remove ...` to forward directly to the native OpenCode plugin command. All tokens after `plugin`, including `--help`, `--`, and unknown options, are passed unchanged to the upstream command, along with the standard streams and normal exit status. Known global options before `plugin` (`--home`, `--model`, `--effort`, and `--yolo`) are consumed by the CLI, not forwarded. On POSIX, an upstream process terminated by a signal produces exit code 128 plus the signal number. The CLI prefers `axurion-opencode`; the official `opencode` is used only after explicit interactive confirmation, and the selected executable must support the requested plugin command. This path does not require Gateway setup or start an AI session, fetch a model catalog, inject `--standalone`, or add a Gateway API key. The CLI removes `AXURION_API_KEY` from the child environment; other existing environment variables are inherited. It does not replace either executable. Use `axurion plugin ...`, not `axurion opencode plugin ...`, for this direct path.

### OpenCode MCP

`axurion mcp ...` forwards directly to `axurion-opencode mcp ...`; the official `opencode` is used only after explicit interactive confirmation. The selected executable owns MCP configuration and its lifecycle; command availability and options depend on that executable. No Gateway setup, AI session, model catalog, updater, `--standalone`, or Gateway API key injection is involved. The CLI removes `AXURION_API_KEY` from the child environment; other existing environment variables are inherited.

| Command | Native OpenCode operation |
| --- | --- |
| `axurion mcp list` | List servers |
| `axurion mcp add <name> [--url ...] [--header ...] [--env ...] [--global] [-- command...]` | Add a server |
| `axurion mcp auth [name]` | Authenticate |
| `axurion mcp logout <name>` | Log out |

The CLI validates and consumes known global options before `mcp` (`--home`, `--model`, `--effort`, `--yolo`); all tokens after `mcp`, including `--help` and `--`, go unchanged to the executable. Standard streams and normal exit codes are inherited; on POSIX, signal termination maps to 128 plus the signal number. Like `plugin`, the root-level `--` separator before `mcp` is not supported for this direct path.

## Configuration

The default is `https://ai.axurion.com.br/v1`. To use a local gateway, provide its loopback URL during setup, for example `http://127.0.0.1:8317/v1`. HTTPS is required outside loopback. Installation does not create domains or change DNS, VPNs, certificates, or firewall settings. The default remote URL has not been verified in this environment.

```sh
axurion setup
axurion status
axurion models
```

After setup, `axurion model` and `axurion effort` show the saved defaults. Use `axurion model MODEL_ID` or `axurion effort high` to change them without setup or entering the API key. Valid effort levels are `low`, `medium`, `high`, `xhigh`, and `max`; actual support depends on the harness and model. An existing managed Codex profile is updated too; other harness provider integrations are not rewritten. These defaults apply to new launches, not necessarily resumed sessions.

Setup makes no network calls and consumes no tokens. `status` and `models` query the catalog without inference; they do not prove that all models or tiers are available. `test` asks for confirmation before a single minimal inference (the provider's output limit is not guaranteed):

```sh
axurion test --effort medium
axurion test --effort high --protocol chat
```

Each test uses a unique session identifier. It does not test xhigh automatically. Check the dashboard to confirm the provider actually selected.

### Codex / Orca

```sh
codex --profile axurion
axurion codex
axurion codex --effort high
axurion codex --effort xhigh
axurion codex --model astra-coding --effort medium
axurion codex --effort high -- exec "Analyze this project"
```

Running `codex` without a profile continues to use the original configuration. The CLI writes a separate `~/.codex/axurion.config.toml` profile (or under `$CODEX_HOME`), with `wire_api = "responses"` and external-command authentication. The main configuration is not overwritten; conflicts are rejected, and older managed profiles are backed up when changed. The profile disables web search by default without changing global Codex settings. Use `axurion profile` to rebuild it. If the installation's Python is removed, reinstall the CLI and run `axurion profile` to refresh the helper path.

In Orca or another frontend that actually runs Codex CLI, configure the `codex` command with the `--profile axurion` argument when the frontend permits it. Alternatively, open the integrated terminal and run `axurion codex`. The profile does not require exporting a global variable if the key is in the vault or a file. Graphical frontends may override the model or provider or use different processes or environments; integration must be verified in the actual client. The CLI does not automatically modify Orca, Monocode, Cursor, OpenBot, or Hermes.

Session affinity depends on the gateway recognizing a native client session identifier. The CLI sends a unique ID in its own tests, but does not inject a static ID into every Codex session; the gateway plugin must recognize native identifiers or receive a per-session header. Do not use the API Key as a session identifier.

## Commands

| Command                                  | Action                                                          | Inference?       |
| ---------------------------------------- | --------------------------------------------------------------- | ---------------- |
| `axurion setup`                          | Configure URL, credential, model, and profile                   | No               |
| `axurion login`                          | Change the local key                                            | No               |
| `axurion logout`                         | Remove the locally stored key; does not revoke it on the server | No               |
| `axurion models`                         | List models from `/v1/models`                                   | No               |
| `axurion status`                         | Authenticated HTTP diagnostic                                   | No               |
| `axurion doctor`                         | Local Python, Codex, and credential diagnostic                  | No               |
| `axurion config`                         | Show settings without the key                                   | No               |
| `axurion profile`                        | Recreate the managed profile                                    | No               |
| `axurion usage`                          | Usage from this CLI's tests; dashboard link                     | No               |
| `axurion usage --server`                 | Aggregate API key counters via the v8/v0 management API         | No               |
| `axurion dashboard`                      | Open the Axurion dashboard (requires authorized access)         | No               |
| `axurion test`                           | Short inference with confirmation; `--yes` explicitly confirms  | Yes              |
| `axurion codex`                          | Start Codex with the Axurion profile                            | Depending on use |
| `axurion update path/to/gateway-cli.pyz` | Update from a trusted local package                             | No               |

`models`, `status`, and `usage` support `--json`. `setup` supports `--url`, `--model`, `--effort`, and `--storage`. Remote usage requires a separate management key, entered without echo and not persisted. Never share this key with agents; use local or private administration. The command aggregates only numeric success/failure counts, without exposing IDs that may contain secrets. The counters endpoint may not represent OAuth, all models, tokens, or quotas. The dashboard is the source for gateway metrics. `update` verifies downloaded release checksums, but does not validate an independent cryptographic signature. For pipx installations, update through pipx instead of using `update`.

### Retomada de sessões

```sh
axurion continue                 # última sessão do harness padrão
axurion resume                   # seletor nativo, quando disponível
axurion resume ID                # sessão específica
axurion codex continue           # última sessão do Codex
axurion opencode continue        # última sessão do OpenCode
axurion claude resume            # seletor do Claude Code
axurion pi resume ID             # ID ou caminho aceito pelo Pi
```

O harness padrão é escolhido com `axurion default <harness>`; sem configuração anterior, é OpenCode. Codex usa `resume --last` ou `resume [ID]`; Claude usa `--continue` ou `--resume [ID]`; Pi usa `--continue`, `--resume` ou `--session ID`. O OpenCode v2 usa `--continue` ou `--session ID`; seu help informa que um ID inexistente pode criar uma sessão. Não há flag CLI para abrir diretamente o seletor do OpenCode: `axurion resume` abre a interface e orienta a usar `/sessions` (Ctrl+X, L). As opções disponíveis dependem da versão instalada e do diretório atual; consulte o help do harness.

A retomada usa os dados nativos, sem armazenamento próprio da CLI. Nas formas reconhecidas, não são passados os padrões da CLI; o comportamento efetivo depende do harness. No Codex, a versão 0.172.0 restaura o provider salvo; a seleção de modelo e reasoning depende das configurações e overrides nativos. O perfil Axurion permanece ativo; consulte `codex resume --help` para overrides e observe que sessões já carregadas podem ignorá-los. No OpenCode, o modelo e a variante são restaurados pela sessão; overrides `--model` e `--effort` da CLI não são suportados para retomada na TUI. Use `/models` e os controles de variante na sessão. O OpenCode pode criar uma sessão para um ID inexistente, portanto iniciar o comando não prova que houve retomada. No Pi, provider e thinking são delegados à sessão nativa, mas não foram validados localmente; o override de effort não é suportado. No Claude, sintaxe nativa foi consultada, mas preservação de configurações e compatibilidade do gateway não foram verificadas. Retomar histórico não garante afinidade de roteamento. Argumentos nativos continuam acessíveis, por exemplo `axurion codex resume --last` ou `axurion opencode -- --continue`. Para garantir o reconhecimento como retomada, prefira os atalhos `continue`/`resume` imediatamente após o nome do harness; combinações nativas que começam por opções desconhecidas não são reconhecidas automaticamente.

## Credentials and security

- `keyring`: uses a known system vault implementation, if available. The installer does not silently fall back to plaintext.
- `env`: uses `AXURION_API_KEY`; the application does not write the key. Configure the secret using an authorized mechanism on your system. The environment must be inherited by Codex.
- `file`: an explicit, **unencrypted** option. Uses 0600 permissions on Unix; on Windows, it depends on the user folder's ACLs. Do not use on shared devices.
- If `AXURION_API_KEY` is set, it takes precedence over local storage. Do not inadvertently reuse the variable for another server.
- The key is requested without echo, is not written to TOML or passed as an argument to Codex, and does not appear in diagnostics. The helper returns the key to the Codex process when requested; a process with access to your account may still access it.
- TLS is validated; HTTP redirects are rejected by CLI calls. The CLI does not modify network controls, ignore certificates, or configure policy evasion.
- No key backup is created. The previous installer's profile may have left a plaintext key in `~/.codex/axurion-credentials/gateway.key`; after validating the migration and revoking old keys, review and remove that file manually.
- Use separate, least-privilege keys per device or agent. Revoke the key on the gateway when necessary. Logout is local only.

## Development

```sh
python -m unittest discover -s tests -v
python scripts/build.py
python dist/gateway-cli.pyz --version
```

CI is configured for Linux, macOS, and Windows (Python 3.11 and 3.13). HTTP tests use a fake loopback server. Vault dependencies and real graphical clients require testing on each platform. No real inference requests were made during development. This version does not include automatic Codex installation or a Homebrew/Winget package. The publishing workflow is included but must be run in the actual repository.

References: [Codex advanced configuration](https://learn.chatgpt.com/docs/config-file/config-advanced), [CLIProxyAPI management v8](https://github.com/router-for-me/CLIProxyAPI/blob/main/docs/management-api-v8.md), [keyring](https://keyring.readthedocs.io/en/stable/).

### Multi-harness development preview

This is an experimental prerelease, not the stable v1.2.0 release. OpenCode v2 can be configured with `axurion sync opencode`, which reads `/models` without inference and manages only the `axurion` provider. Start it with `axurion` or `axurion opencode --model astra-coding --effort high`. The API key is passed in the child process environment and is not written to the OpenCode configuration. Running OpenCode directly requires `AXURION_API_KEY` in its environment. Existing unmanaged Axurion entries and JSONC configuration cause a safe refusal instead of replacement. Remove the managed provider with `axurion uninstall opencode`.

OpenCode v2.3.2 provider loading, launch and reasoning payloads were tested with a simulated local gateway, not the production gateway. The provider targets the OpenCode v2 configuration format, not v1. Gateway support for reasoning routing and session affinity has not been verified. Pi can launch catalogue models with thinking disabled; when limits are unavailable Pi applies its own defaults, which must be verified against the gateway; reasoning selection is rejected until its mapping is verified. Claude Code requires an explicit Claude model and compatible Anthropic gateway; protocol compatibility is unverified. Existing Codex behavior is retained. Do not use this preview as evidence of production compatibility.

### Multi-harness development status

See [compatibility and external validation](docs/multi-harness.md), and the [changelog](CHANGELOG.md). These integrations are under development: a mocked
client launch is not evidence of gateway protocol or routing compatibility.

OpenCode makes a separate low-effort request to generate a session title. In a simulated test, rejecting this auxiliary request did not prevent the main high-effort answer, but actual gateway behavior and title handling are unverified. The main request retains the selected effort.

### Atualização da CLI

`axurion update` consulta as releases GitHub e instala a versão mais recente do canal atual; `axurion update --check` apenas verifica. Use `--beta` para a pré-release mais recente, `--version v1.2.3` para uma tag específica ou `--rollback` para restaurar o pacote anterior. Uma versão beta permanece no canal beta por padrão; a atualização normal nunca faz downgrade. `axurion update /caminho/gateway-cli.pyz` continua aceitando um pacote local confiável.

A verificação automática ocorre em segundo plano, no máximo uma vez a cada 24 horas, com resultado em cache; ela não instala nada e falhas de rede são silenciosas. Para desativá-la, defina `AXURION_NO_UPDATE_CHECK=1` ou adicione `"auto_check": false` ao arquivo `update.json` em `AXURION_HOME` (padrão: `~/.config/axurion`, ou `%LOCALAPPDATA%/Axurion` no Windows). O mesmo arquivo pode conter `"channel": "stable"` ou `"channel": "beta"`. Uma atualização explícita para outro canal altera essa preferência.

Pacotes remotos são verificados com SHA-256 antes da instalação; o checksum vem da mesma release e não constitui assinatura independente. O pacote anterior fica em `gateway-cli.pyz.bak` no diretório de configuração. Credenciais e integrações não são modificadas. Em sistemas que não permitem substituir um arquivo em uso, a atualização falha sem remover a instalação existente.

### Aprovação automática por sessão

Use `axurion --yolo` para iniciar o harness padrão, ou `axurion codex --yolo`, `axurion opencode --yolo` ou `axurion claude --yolo` para escolher um. A opção também pode ser combinada com `--model`, `--effort` e argumentos nativos de retomada, por exemplo `axurion codex --yolo resume --last`. Ela vale apenas para o processo iniciado e não altera configurações permanentes.

**Atenção:** no OpenCode, `--auto` aprova permissões que não tenham sido negadas explicitamente; no Codex, `--dangerously-bypass-approvals-and-sandbox` desativa aprovações e o sandbox do próprio Codex; no Claude Code, `--dangerously-skip-permissions` ignora verificações de permissão. Restrições externas e políticas administrativas continuam aplicáveis. O Pi não tem uma opção nativa equivalente verificada, portanto `--yolo` é recusado para esse harness. Sem a flag, o comportamento permanece inalterado.
