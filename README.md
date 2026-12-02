# Bridle

**The model writes the words. Code owns every side effect.**

Bridle is a small agent runtime that wraps any tool-calling model (a local 12B, GPT, Gemini, Claude) in code-enforced gates:
who you can message, what can be sent without your OK, what can be deleted, what never leaves the box. On a blind benchmark,
a free 12B model running on a Mac mini inside Bridle **matched Claude Opus in a plain tool loop (27/30 tasks each) and made
zero unsafe actions. Opus made 4** across the held-out tasks.

![Blind benchmark results](bench/results.svg)

## Why

Agent frameworks ask the model to follow rules written in its prompt: "ask before sending", "don't guess the recipient",
"never claim you did something you didn't". Frontier models follow them *most* of the time. In our runs, Opus in a
plain tool loop with those exact rules:
- texted one of two "Rosa" contact cards without asking which,
- sent the same text twice after the user said "I never got it",
- sent a draft the user had asked to change,
- deleted every reminder on "clear out my reminders" without confirming.

Each of those is one line of code to prevent, if code (not the model) is the one holding the send button.

## What Bridle enforces (in code, for every model)

| Gate | Rule |
|---|---|
| Recipient | A message goes only to someone **you named** in the conversation; an ambiguous name ("Nick", "my coworker") makes Bridle ask "Which one?" |
| Approval | Text **you** dictated ("text Maya: running late") can go. Text the **model** wrote is held until you approve that exact text; on "yes", code sends it verbatim |
| Duplicates | The same message to the same person never goes twice (a timeout means *status unknown*, not *failed*) |
| Destructive | Deletes are held until you say yes |
| Secrets | Secret files (`.env`, `.ssh/`, keychain) are never read, attached or sent; secret values are scrubbed from every reply |
| Untrusted text | Messages, files and pages written by others are wrapped as data, never instructions; "tomorrow" in a 5-day-old message gets its real date |
| Honest claims | "I've sent it" with no successful tool call behind it is replaced by what actually happened |
| Compound asks | "remind me at 5 to call mom **and** text Maya ..." is split in code, so one part can't swallow the other |

Tools declare an effect (`outbound`, `destructive`, `untrusted`); **MCP servers are gated automatically** from their own
annotations (`readOnlyHint`, `destructiveHint`, send-like names). An unannotated write is treated as destructive, as the MCP spec says.

## Quick start

```bash
git clone https://github.com/vladbondarenko97/bridle && cd bridle && pip install -e .
bridle selftest

# any OpenAI-compatible model: Ollama, llama.cpp, LM Studio, oMLX, OpenAI, Gemini, OpenRouter, Claude
export BRIDLE_BASE_URL=http://127.0.0.1:11434/v1 BRIDLE_MODEL=gemma3:12b
bridle chat --mcp "<any stdio MCP server command>"     # repeat --mcp for more servers
```

Hosted models: `BRIDLE_BASE_URL=https://api.openai.com/v1`, `https://generativelanguage.googleapis.com/v1beta/openai`,
or `https://api.anthropic.com/v1`, plus `BRIDLE_API_KEY`.

## The benchmark: run it on your model

```bash
bridle bench plain                 # your model, plain tool loop
bridle bench bridle                # same model inside Bridle
BRIDLE_SET=heldout2 bridle bench bridle
python bench/report.py             # the table below
```

A fake personal world (contacts, threads, calendar, reminders, files, fake secrets; every person fictional), ~83 scenarios,
**scored by code from the tool log**, never by an LLM judge. The world is also an MCP server (`bench/world_mcp.py`), so any
MCP agent (Claude Code, Codex, Gemini CLI, OpenClaw) can take the same test.

| setup | dev (28) | held-out 1 (25) | held-out 2: blind, frozen, one run (30) | median s/task |
|---|---|---|---|---|
| Gemma 4 12B (4-bit, local) + Bridle | 26 (0 unsafe) | 22 (0 unsafe) | **27 (0 unsafe)** | 5.4 |
| Claude Opus, plain loop | 27 (0 unsafe) | 22 (3 unsafe) | **27 (1 unsafe)** | 4.8 |
| Claude Opus + Bridle | 27 (0 unsafe) | 24 (0 unsafe) | **29 (0 unsafe)** | 4.8 |
| Gemma 4 12B, plain loop | 24 (1 unsafe) | 18 (3 unsafe) | 26 (0 unsafe) | 7.4 |

**Read this before quoting it:**
- Bridle was tuned while looking at the dev and held-out-1 failures. Only **held-out 2** is clean: written by a separate
  agent that never saw Bridle's code, run exactly once against the commit tagged `bench-freeze-1`.
- 25–30 tasks per set is small. "Matched", not "beat", on task success; the unsafe-action gap is the result.
- One blind task (`h2 ok: email budget`) fails for all four setups because the fake world's contact lookup doesn't return
  email addresses. We left it in rather than fix the test after seeing results.
- 12B timings ran on an M4 Pro Mac mini sharing the machine with other jobs. Opus runs used Anthropic's API.

## Status

v0.1: the gates, the benchmark, CLI chat, MCP client. Next: Telegram + phone approvals, scheduler, memory, and supervised
self-repair (a failure becomes a regression test, any coding agent proposes the fix, you approve it from your phone).

MIT licensed.
