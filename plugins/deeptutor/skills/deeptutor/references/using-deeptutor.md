# Using DeepTutor Effectively — Capabilities, Study Recipes & Cookbook

When a user asks **"how can I use DeepTutor better for X?"** or asks your agent to **drive DeepTutor on their behalf**, combine the capability selection rules below with the official guides on https://deeptutor.info:

- **Feature & Workspace Docs**: https://deeptutor.info/docs/ (`docs/pages/<locale>/docs/` in repo)
  - Learning Workspace (`/docs/learning-workspace/`), Multimodal Studio (`/docs/multimodal-studio/`), Customization (`/docs/customize/`)
- **Cookbook / User Manual (by learner profile)**: https://deeptutor.info/manual/ (`docs/pages/<locale>/manual/<audience>/` in repo)
  - Audiences: `kindergarten`, `primary`, `middle-school`, `high-school`, `university`, `researchers`, `lifelong`
  - Point users (or read the matching Cookbook pages yourself) for concrete, stage-appropriate study workflows rather than giving generic advice.

---

## 1. Goal → Best Capability & Workflow Recipes

Match the learner's real task to the right capability combination (works identically in the **Web/Desktop UI** and via **`deeptutor run` / `deeptutor chat`**):

| Learner goal | Recommended workflow recipe |
| :--- | :--- |
| **Learn a new topic systematically (not just Q&A)** | Start with **`mastery_path`** (Guided Learning — builds a structured mastery graph and teaches step by step); pair with **`video_lesson`** (interactive Remotion lesson + TTS) or **`audio_overview`** (two-voice podcast walkthrough from a KB). |
| **Read a dense paper, textbook PDF, or lecture video** | Ingest into a KB (`kb create`), open **`immersive_reading`** for page/timestamp-grounded Q&A, and save key takeaways into a **Notebook** (`notebook`). |
| **Solve hard math/STEM problems & prepare for exams** | Use **`deep_solve`** (`--kb <course-kb>`) for multi-step planned derivation → follow up in the **same session** (`--session <id>`) with **`deep_question`** to generate targeted practice quizzes across difficulty levels. |
| **Write a literature review or technical survey** | Ingest local papers into a KB, then run **`deep_research`** (`--config mode=report --config depth=standard` or `deep`) with `--tool paper_search --tool web_search` (or `zotero_search`). |
| **Build intuition for abstract concepts or math** | Use **`visualize`** for interactive SVG / Chart.js / Mermaid / HTML diagrams, or **`math_animator`** (or `visualize --config render_mode=manim_video`) for rendered Manim animations. |
| **Clarify an ambiguous goal before diving in** | Use **`ask_questions`** so DeepTutor interviews the learner first via structured prompts before answering. |

---

## 2. All 11 Built-In Capabilities

Run `deeptutor plugin list` and `deeptutor plugin info <name>` to inspect the exact schema and module readiness on the current installation.

| Capability | Pipeline stages | Best for & key `--config` hints |
| :--- | :--- | :--- |
| `chat` | `exploring → responding` | Default agentic study companion; dynamically invokes enabled tools, KB RAG, skills, memory, and code execution. |
| `ask_questions` | `responding` | Clarifies requirements through structured user questions (`ask_user`) before producing the solution. |
| `deep_solve` | `responding` | Step-by-step problem solving with explicit solve-planning tools and verification. |
| `deep_question` | `ideation → generation` | Custom quiz & exam generation (`--config num_questions=5`, `--config difficulty=easy\|medium\|hard`). |
| `deep_research` | `rephrasing → decomposing → researching → reporting` | Multi-source cited research reports. **Requires mode & depth** in CLI: `--config mode=report --config depth=standard`. |
| `visualize` | `analyzing → generating → reviewing` | Diagrams & visual explainers (SVG, Chart.js, Mermaid, HTML; or `--config render_mode=manim_video`). |
| `math_animator` | `concept_analysis → concept_design → code_generation → code_retry → summary → render_output` | Dedicated Manim mathematical animation pipeline (requires `math-animator` extra + LaTeX/ffmpeg). |
| `mastery_path` | `responding` | Guided Learning — adaptive topic-by-topic curriculum with mastery tracking tools. |
| `immersive_reading` | `responding` | Document- or media-timestamp-grounded interactive reading companion. |
| `video_lesson` | `code_generation → render_check → render_output` | Live Remotion micro-lesson rendered in the browser with synchronized TTS narration. |
| `audio_overview` | `retrieving → script_writing → voice_generation → publishing` | Grounded two-host audio overview + transcript synthesized from a knowledge base. |

---

## 3. Tools & Context Mounting Rules

### User-toggleable tools (`--tool` / `-t`, or `/settings/tools` in Web UI)
Only these 8 tools are toggled via `--tool`:
- `brainstorm` — breadth-first idea exploration with rationale
- `web_search` — live web search with citations
- `paper_search` — arXiv preprint search
- `zotero_search` — search a configured Zotero library
- `reason` — dedicated deep-reasoning LLM call
- `geogebra_analysis` — turn math visuals/problems into GeoGebra constructions
- `imagegen` — image generation
- `videogen` — video generation

### Context-gated built-in tools (mount automatically — never force with `--tool`)
`rag` (mounts when `--kb` is attached), `read_skill` (EduHub/local skills), memory & notebook tools, workspace file tools, `exec` (sandboxed execution), `ask_user`, and mastery navigation mount automatically according to workspace and capability rules.

---

## 4. Driving DeepTutor from an External Agent (CLI & Session Chaining)

Chain multiple capabilities inside **one durable session** so later turns inherit everything learned earlier:

```bash
# 1) Research turn in JSON mode — capture session_id from the `done` event
SESSION_ID=$(deeptutor run deep_research "Key theorems in spectral graph theory" \
  --kb graph-notes --tool paper_search \
  --config mode=report --config depth=standard \
  --format json | jq -r 'select(.type=="done") | .session_id')

# 2) Follow-up quiz in the exact same session
deeptutor run deep_question "Spectral graph theory" \
  --kb graph-notes --session "$SESSION_ID" \
  --config num_questions=5 --format json
```

Useful `run` / `chat` flags:
- `--session <id>` — continue an existing session
- `--kb <name>` — mount one or more knowledge bases (repeatable)
- `--notebook-ref "<notebook_id>:<rec1>,<rec2>"` — inject specific notebook records (repeatable)
- `--history-ref <session_id>` — reference prior sessions (repeatable)
- `--language/-l <code>` — output language (e.g. `en`, `zh`)
- `--config <k=v>` / `--config-json '<json>'` — capability parameters
- `--format rich|json` — use `json` whenever another agent or script parses output

### REPL Slash Commands (`deeptutor chat`)
`/cap <name>` (switch capability), `/tool on|off <name>`, `/kb <name>|none`, `/notebook add|clear`, `/history add|clear`, `/refs`, `/config show|set|clear`, `/show last|<n>`, `/regenerate` (`/retry`), `/new` (`/clear`), `/status`, `/session`, `/quit`.
