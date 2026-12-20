# Axurion Gateway CLI

Run **`axurion`** in your project directory to open [OpenCode](https://opencode.ai/) with Axurion as the default provider. Your other providers and subscriptions stay available.

The installer uses your existing OpenCode installation. If it can't find OpenCode, it offers to install the official version. **You don't need to install Python, Node.js, or WSL.**

## Quick install

Have your gateway URL and API key ready. Paste the block for your operating system into an interactive terminal. Both installers download [v1.3.0-beta.1](https://github.com/AxurionIT/gateway-cli/releases/tag/v1.3.0-beta.1). If you already have a complete ZIP package, follow the [local installation instructions](#local-installation).

### Windows x64 · PowerShell

Open PowerShell and paste the entire block to download [install.ps1](install.ps1) to a temporary directory and run it.

```powershell
$script = Join-Path $env:TEMP "axurion-$([guid]::NewGuid()).ps1"
Invoke-WebRequest -UseBasicParsing -Uri 'https://github.com/AxurionIT/gateway-cli/releases/download/v1.3.0-beta.1/install.ps1' -OutFile $script -ErrorAction Stop
& $script
```

After setup, run `axurion` in the same PowerShell window.

### Linux and macOS · Terminal

The [install.sh](install.sh) script detects your operating system and CPU architecture. It supports Linux with glibc on x64 and ARM64, and macOS on Intel and Apple Silicon. You'll need `curl` and Bash.

```bash
curl -fsSL --proto '=https' --proto-redir '=https' https://github.com/AxurionIT/gateway-cli/releases/download/v1.3.0-beta.1/install.sh | bash
```

After setup, open a new terminal and run `axurion`. To start in the current terminal, run `~/.local/bin/axurion`.

## First-time setup

The installer prompts you in Portuguese. Press Enter to accept the default shown in brackets.

1. **Base URL** — Press Enter to use `https://ai.axurion.com.br/v1` or enter the URL of your OpenAI-compatible gateway, including `/v1`.
2. **OpenCode** — If prompted, press Enter to install OpenCode. If you skip this step, run `axurion install opencode` later to finish setup.
3. **API key** — Paste your key and press Enter. The terminal hides your input.
4. **Slim (optional)** — On OpenCode 2.4.3 or later, enter `y` or `s` to install the plugin and activate the global Axurion preset. Press Enter to keep your current configuration.

The CLI queries `/models` without sending a prompt. On a fresh install, it selects `astra-coding` if your key has access to it. Otherwise, it selects the only available model or asks you to choose from the list if there are several.

To start a session, run this command in your project directory.

```sh
axurion
```

This launches the standard `opencode` command with your selected Axurion model. Use `/models` inside OpenCode to switch models. If you previously set a different default client, run `axurion default opencode` once to switch back.

## OpenCode agents with Slim

[oh-my-opencode-slim](https://github.com/alvinunreal/oh-my-opencode-slim) lets you delegate tasks to specialized agents. To enable it after setup, run `axurion slim`. The CLI uses OpenCode's built-in plugin installer and reuses Slim if it's already installed.

> [!NOTE]
> This command **activates the global `axurion` preset** for all OpenCode sessions, including those you start directly with `opencode`. It preserves your other presets.

A new preset uses the models below. If your API key doesn't have access to a listed model, the CLI assigns its default model to that agent.

| Option | Default model | Role |
| --- | --- | --- |
| `--orchestrator` | `astra-coding` | Plans tasks, delegates work, and reviews results |
| `--fixer` | `axurion-coding` | Implements delegated changes |
| `--oracle` | `astra-coding` | Reviews architecture and investigates complex problems |
| `--explorer` | `astra-flash` | Searches the codebase and documentation |
| `--designer` | `astra-coding` | Designs user interfaces and interactions |

To apply these assignments to an existing preset, check the model IDs with `axurion models`, then run the following command.

```sh
axurion slim --orchestrator astra-coding --fixer axurion-coding --oracle astra-coding --explorer astra-flash --designer astra-coding
```

You can also pass a single option to change one agent's model. The other agents keep their current models. The CLI validates model IDs against OpenCode's local catalog. Run `axurion sync opencode` to refresh it.

In OpenCode, run `/reload` and start a new session. Existing sessions may retain their previous model. Use `/plugins` to check that Slim loaded.

To use **Gemini Helium High** as the primary executor and keep the Fixer on `axurion-coding` as a fallback, sign in to the Antigravity CLI and check that `agy models` lists Gemini Helium. Then run `axurion slim --helium --orchestrator astra-coding --fixer axurion-coding` and start a new OpenCode session. Antigravity uses its own quota and may process task details and files you share with it.

## Common commands

| Task | Command |
| --- | --- |
| Resume the last session | `axurion continue` |
| List models available to your API key | `axurion models` |
| Set the model for future sessions | `axurion model MODEL_ID` |
| Check connectivity and authentication | `axurion status` |
| Check which OpenCode installation the CLI found | `axurion doctor opencode` |
| Change the gateway URL or repeat setup | `axurion setup` |
| Replace the saved API key | `axurion login` |
| Refresh the model list in OpenCode | `axurion sync opencode` |
| Check for CLI updates | `axurion update --check` |
| Update the CLI | `axurion update` |
| List all commands | `axurion --help` |

To test a live response, run `axurion test` and confirm the request. **This uses your quota.** The `status` and `models` commands only query the model catalog.

## Troubleshooting

### The terminal can't find `axurion`

Open a new terminal. If the problem persists, try the full path for your system.

- **Windows PowerShell** — `& "$env:LOCALAPPDATA\Axurion\bin\axurion.cmd" --version`
- **Linux and macOS** — `~/.local/bin/axurion --version`

If that works, add the directory containing the launcher to your user `PATH`.

### The model catalog is empty or the gateway returns HTTP 403

Check the gateway URL and your API key's permissions for models and routes. If setup stopped early, run `axurion setup` again. If you already saved your key, run `axurion sync opencode` after fixing the permissions.

### OpenCode changed versions or the Axurion provider disappeared

Run `axurion sync opencode`. The CLI detects the OpenCode v1 or v2 configuration format and preserves other providers and JSONC comments. If you edited the `axurion` entry manually, review any conflicts before syncing.

## API keys and configuration

The CLI stores your API key in the system credential store when available. If it can't find a compatible store, it warns you before prompting for your key and saves it in an **unencrypted local file**. To supply the key through the environment, run `axurion setup --storage env`. The `AXURION_API_KEY` environment variable takes precedence over the saved key.

When you run `axurion`, the CLI passes the key to the OpenCode process. The provider configuration stores only a reference to the environment variable.

**Direct OpenCode and ACP clients (source builds)** — With OpenCode 2.6.5 or later, setup and `axurion sync opencode` also save a separate **Axurion CLI** credential in OpenCode's native store. This lets apps such as Aeris use the same OpenCode profile without starting through `axurion`. After syncing, restart the app to open a fresh ACP session. Use `opencode auth list` to check the account and `axurion login` to rotate the key.

To avoid storing a key in either location, use `axurion setup --storage env` and supply `AXURION_API_KEY` to every app that starts OpenCode. Older versions and the published v1.3.0-beta.1 installer also require that variable when launching OpenCode directly.

- `axurion logout` removes the CLI's saved key and its managed OpenCode credential. The key remains valid on the gateway.
- `axurion uninstall opencode` removes the managed provider and credential, leaving OpenCode and the CLI's own key in place.
- Run `axurion harnesses` to see which other clients the CLI detects.

## Local installation

If you received a complete ZIP package, extract it and open a terminal in the directory containing the installer and the `dist` subdirectory. Check that `dist` contains `gateway-cli.pyz`, the runtime executable for your platform, and both `.sha256` files.

**Windows PowerShell**

```powershell
.\install.ps1
```

**Linux and macOS**

```bash
bash ./install.sh
```

To install just the CLI offline, run `.\install.ps1 -Offline -NoSetup` on Windows or `bash ./install.sh --offline --no-setup` on Linux and macOS. Run `axurion setup` once you're online.

<details>
<summary>Development and testing</summary>

GitHub's source ZIP doesn't include the runtime executables. To build a local package on the target system, activate a Python 3.13 virtual environment and run these commands from the repository root.

```sh
python -m pip install pyinstaller==6.22.3 keyring==25.7.0
python scripts/build_runtime.py
python -m unittest discover -s tests -v
```

The build writes the files to `dist/`. Follow the [local installation instructions](#local-installation) to install the package.

</details>
