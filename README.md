# hwqa: ask your Linux laptop about its hardware

A local chat assistant (terminal and web) that answers questions such as
"Can I add more RAM?" or "Is my SSD NVMe?" by reading the machine itself.

- **Read-only and allow-listed.** A fixed table of commands, no shell, no model-written arguments.
- **Honest.** If something can't be read it says "I don't know" and why.
- **Private.** Nothing leaves the laptop. A local model is optional.
- **No Python dependencies.** Python 3.9+ is all you need.

## Quick start

```bash
unzip hwqa-assistant.zip
cd hwqa-assistant

python3 -m hwqa                 # chat in the terminal
python3 -m hwqa web             # web UI at http://127.0.0.1:8765   (or ./run.sh)
python3 -m hwqa ask "Is my SSD NVMe?"
python3 -m hwqa doctor          # what can and can't be read on this machine
```

Not on Linux, or want a predictable demo? Add `--demo` to use a **fictional** laptop:
`python3 -m hwqa web --demo` (on Windows use `python` instead of `python3`).

## Optional: recommended system tools

The app works without these and says what it is missing.

| Distro | Command |
|---|---|
| Ubuntu / Debian | `sudo apt install pciutils util-linux dmidecode` |
| Fedora | `sudo dnf install pciutils util-linux dmidecode` |
| Arch | `sudo pacman -S pciutils util-linux dmidecode` |

## Optional: RAM slots and maximum capacity (needs root once)

`dmidecode` needs root. The app never runs as root. Instead, this installs one
sudo rule that allows your user to run exactly `dmidecode -t memory`:

```bash
sudo ./scripts/setup_dmidecode.sh            # install
sudo ./scripts/setup_dmidecode.sh --remove   # undo
```

Skip it and everything else still works; RAM questions report usable memory and
say the slot details are unknown.

## Optional: local language model

Without a model, a built-in rule engine answers. With [Ollama](https://ollama.com),
a local model chooses the tools and words the answer:

```bash
curl -fsSL https://ollama.com/install.sh | sh
ollama pull qwen2.5:3b
python3 -m hwqa web          # the header shows "local model qwen2.5:3b"
```

Use `--model NAME` (or `HWQA_MODEL`) for another tool-capable model, and `--no-llm`
to force the rules. Only loopback model URLs are accepted.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

## Deploying

This is a local application: it describes the computer it runs on, so there is
nothing to host. "Deploying" means cloning or unzipping it on a Linux laptop and
running it. Optional install as a command: `pipx install .`, then `hwqa`.

Don't expose the web UI on a network: it binds to 127.0.0.1 on purpose and has no login.

## Publishing to GitHub

Create an empty repository on GitHub, then:

```bash
git init && git add . && git commit -m "Local Linux hardware Q&A assistant"
git branch -M main
git remote add origin https://github.com/YOUR_USERNAME/hwqa-assistant.git
git push -u origin main
```

## Troubleshooting

| Symptom | Fix |
|---|---|
| "dmidecode needs root access" | Run the setup script above |
| "lspci is not installed" | Install `pciutils` |
| Port already in use | `python3 -m hwqa web --port 9000` |
| Header says "built-in rules" but Ollama is installed | `ollama list` must show the model name you pass |
| Model replies are slow | Use a smaller model, or `--no-llm` |

## Layout

```
hwqa/host.py        the only OS access: command allow-list, sysfs reads
hwqa/parsers.py     raw text -> structured data
hwqa/tools.py       tool registry, cache, parallel execution
hwqa/router.py      question -> topics, follow-ups
hwqa/answers.py     verified data -> sentences
hwqa/llm.py         loopback-only Ollama client
hwqa/grounding.py   rejects invented specs
hwqa/assistant.py   orchestration and session memory
hwqa/cli.py         terminal interface
hwqa/server.py      local web server   (UI in hwqa/web/)
hwqa/demo.py        fictional laptop
tests/              unit and integration tests
docs/DESIGN.md      architecture, trade-offs, complexity
```
