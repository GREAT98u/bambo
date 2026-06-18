# 🎋 bambo

A local AI coding agent that actually reads your files before touching them. Revolutionary concept, I know.

Runs entirely on your machine. No cloud. No subscription. No API key required. Just you, your code, and a language model that will occasionally misunderstand what you wanted but at least tries.

---

## What it does

You type a thing. Bambo thinks about it (you'll see a spinner — it's working, we promise). Then it either:

- **reads your files** before doing anything (unlike that other agent you tried)
- **writes or edits code** directly to disk
- **runs terminal commands** like `npm install`, `git status`, `python app.py`
- **searches your codebase** for a function name, file, or that one line you remember writing six months ago
- **deletes files** when you ask it to (correctly, not by overwriting them with nothing)
- **answers questions** about code without pretending it needs to "check the documentation"

---

## Requirements

- Python 3.9+
- [Ollama](https://ollama.com) running locally

That's it. No Docker. No API keys. No 47-step setup process.

---

## Setup

```bash
# 1. Install Ollama
# → https://ollama.com/download

# 2. Pull the model (one time, ~4.5GB)
ollama pull qwen2.5-coder:7b

# 3. Clone the repo and install
git clone https://github.com/your-username/bambo.git
cd bambo
pip install -e .

# 4. Open a NEW terminal, then go to any project and run bambo
cd path/to/your-project
bambo
```

> **Windows note:** After `pip install -e .`, always open a **new** terminal window before running `bambo`. The install adds it to your PATH but the current terminal session won't see it until restarted.

---

## Usage

```bash
# Work on the current directory (like Claude Code)
bambo

# Work on a specific project
bambo --workspace ./my-project
bambo -w C:\projects\my-app
```

Inside the session:

```
You: add a delete button to the user table in index.html
You: find all the places where we call fetch()
You: delete demo.html
You: fix the bug where login returns 401
You: create a REST API for managing tasks in Node.js
```

Commands:
- `clear` — wipe conversation history (start fresh context)
- `help` — list available tools
- `exit` / `quit` — leave

---

## Tools the model can use

| Tool | What it does |
|---|---|
| `read_file` | Read a file before touching it (required before editing) |
| `write_file` | Create new files |
| `edit_file` | Modify existing files — by exact text, line range, or fuzzy match |
| `append_file` | Add content to end of a file |
| `delete_file` | Delete a file (actually deletes it, not empties it) |
| `search_files` | Find files by name glob or grep text across all files |
| `run_terminal` | Run shell commands in the project directory |
| `get_project_context` | Scan the project structure |
| `list_directory` | List a directory |

---

## Hardware requirements

| Setup | Model | Experience |
|---|---|---|
| 4GB VRAM (RTX 3050/3060) | `qwen2.5-coder:7b` | Good — fits on GPU |
| 8GB VRAM | `qwen2.5-coder:14b` | Better |
| 24GB RAM, no GPU | `qwen2.5-coder:7b` | Works, slower |
| Gaming PC with 12GB VRAM | `qwen2.5-coder:32b` | Excellent |

To switch models, change `MODEL` in [`llm.py`](llm.py).

---

## How it works

1. You type a message
2. Bambo loads your project context (file tree, small files)
3. The model decides what to do — call a tool, write a file, or answer
4. Tool results are fed back; the model continues until done
5. History is compressed as the conversation grows so context doesn't overflow

The model never writes to a file it hasn't read first. If it tries, the safety gate stops it and forces a read.

---

## What model should I use?

`qwen2.5-coder:7b` is the sweet spot for most hardware. It follows instructions well, understands multi-file codebases, and knows how to call tools without being told seventeen times.

The old DeepSeek 6.7B is still in the codebase but performs noticeably worse on anything involving tool use. Switch at your own risk.

---

## License

MIT. Do whatever you want with it.
