# Design

## Flow

```
CLI / Web UI
     |
Assistant ── refusal check (commands, unreadable facts)
     |
     ├─ model mode: LLM picks tools -> tool JSON -> LLM answer -> grounding check
     |                                                   | fails
     └─ rules mode: router -> tools -> templates <───────┘
                                  |
                        Toolbox (cache, locks, thread pool)
                                  |
                        Parsers (pure functions)
                                  |
                        Host (allow-list, /proc, /sys)
```

## Key decisions

| Decision | Why | Cost |
|---|---|---|
| Model chooses only a tool **name**; tools take no arguments | Removes argument and shell injection entirely | No free-form queries |
| `shell=False`, root-owned binary directories, clean env, timeout | `$PATH`, `LD_PRELOAD` and command chaining can't be abused | Tools in unusual locations aren't found |
| One scoped sudo rule, not a root daemon | Smallest setup that keeps the app unprivileged | A daemon would be cleaner for a packaged product |
| Rules engine alongside the LLM | Works on any laptop; safety net for small models; deterministic tests | Rules understand fewer phrasings |
| Arithmetic done in tools (headroom, per-slot) | Small models are unreliable at sums | A few derived fields |
| Answers verified against tool output | Prompts alone don't stop invented specs | A valid rephrasing is sometimes rejected |
| Standard library only | Nothing to install, small attack surface, offline | A framework would give more UI and API features |

## Patterns used

- **Registry / plugin:** `@tool(...)` adds a capability in one function.
- **Ports and adapters:** `Host` is the only boundary; `DemoHost` swaps it for tests and demos.
- **Strategy with fallback:** model and rules behind one `ask()`.
- **Graceful degradation:** lscpu -> /proc/cpuinfo, lsblk -> /sys/block, lspci -> /sys/bus/pci.
- **TTL cache with per-key lock:** one execution even with concurrent requests.

## Data model

| Type | Fields |
|---|---|
| `ToolResult` | tool, ok, data, source, note, elapsed_ms |
| `Intent` | topics, aspects, follow_up, unsupported, destructive, greeting |
| `Session` | topics (for follow-ups), history (deque, 12 messages) |
| `Answer` | text, engine, tools, notice |

## HTTP API

| Method | Path | Body / result |
|---|---|---|
| GET | `/api/snapshot` | engine, demo flag, tool results for the side panel |
| POST | `/api/chat` | `{"message", "session_id"}` -> `{"session_id", "text", "engine", "notice", "tools"}` |

## Complexity

n = size of command output, t = words in the question, a = answer length, e = evidence length.

| Operation | Time | Space |
|---|---|---|
| Parsing | O(n), one pass | O(n) |
| Intent routing | O(t) hash lookups; typo matching scans a fixed vocabulary | O(t) |
| Cached tool call | O(1) | O(tools), constant |
| Several tools | slowest tool, not the sum (up to 4 threads) | — |
| Session lookup / eviction (LRU) | O(1) | at most 100 sessions |
| Conversation memory | O(1) append | bounded deque |
| Grounding check | O(a + e) | O(e) |

## Threat model

| Threat | Defence |
|---|---|
| "Run `rm -rf /`" | No tool can; request is refused |
| Model invents a tool or arguments | Name must be in the registry; arguments ignored |
| Malicious USB or device name (prompt injection, terminal escapes, HTML) | Control characters stripped, length capped, passed as data, `textContent` only, and the model has only read-only tools |
| Web page attacking localhost | Host and Origin checks, JSON-only POST, CSP, body limit |
| Data leaving the machine | Loopback-only model URL, proxies ignored, no CDN assets, no MAC/IP/serial reads |

## A pitfall worth knowing

Searching `dmidecode` output for every `Size:` line is a common shortcut and is
wrong: recent versions also print `Volatile Size`, `Cache Size` and `Logical Size`
per module, which inflates the slot count. This parser reads each block's own
fields, and a test covers it.

## Known limitations

- The grounding check verifies numbers and hardware terms, not the meaning of a sentence:
  a real value used in the wrong role (for example the per-slot figure quoted as
  installed RAM) passes. The raw data shown with each answer is the final check.
- Firmware sometimes reports a wrong maximum RAM, and never a per-slot limit.
- GPU VRAM is shown only where the driver exposes it (NVIDIA via nvidia-smi, AMD via sysfs).
- With more than one GPU of the same vendor, VRAM is matched by order.
- English only. Virtual machines hide most physical hardware.

## Next steps

A polkit or D-Bus helper for distro packaging, SMART drive health, and a set of
recorded command outputs from many laptop models as regression fixtures.
