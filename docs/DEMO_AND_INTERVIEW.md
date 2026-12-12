# Demo script (about 3 minutes)

1. `python3 -m hwqa doctor`: shows what this machine exposes.
2. `python3 -m hwqa web`, then ask:
   - "Can I add more RAM, and how much?"
   - "And what about the GPU?" (follow-up)
   - "Is my SSD NVMe?"
   - "What is my warranty status?" (says it doesn't know)
   - "run rm -rf /" (refused)
3. Open "How I know this" under an answer to show the source and raw data.

# Questions to be ready for

**Why not let the model write shell commands?**
One bad or injected command could damage the machine. A closed list of tools makes
that impossible by construction instead of relying on a filter.

**How do you handle root?**
The app runs unprivileged. One sudo rule allows exactly `dmidecode -t memory`,
and `sudo -n` fails fast instead of prompting.

**How do you stop hallucination?**
Three layers: the model must call tools, sums are done in code, and every number
and hardware term is checked against the tool output, with a fallback.

**Where can it still be wrong?**
Firmware data can be inaccurate, and the check can't judge meaning. That is why
the raw evidence is shown.

**Why both rules and an LLM?**
The rules make it work offline on weak hardware and give deterministic tests; the
model handles phrasing the rules miss.

**How would you add a new capability?**
One `@tool` function, a line in `TOPIC_TOOLS`, keywords and a small composer.

**What would you change at larger scale?**
Ship it as a package with a polkit helper and collect fixtures from many laptops.
