---
name: security-technical-research
description: Structured research skill for security and technical topics. Use when asked to investigate CVEs, explain attack techniques, research tools or frameworks, compare security approaches, or answer deep technical questions that benefit from organised notes and file-backed research.
license: MIT
compatibility: Python 3.11+
metadata:
  category: research
  version: 1.0
---

# Security & Technical Research Skill

## When to Use

Trigger this skill when the user asks to:
- Research a CVE, exploit, or vulnerability class
- Explain an attack technique or defensive control
- Compare security tools, frameworks, or methodologies
- Investigate a technology stack or architecture for security implications
- Answer deep technical questions that benefit from structured notes

---

## Research Workflow

1. **Clarify the scope** — identify the exact topic, version, and context before researching
2. **Outline the structure** — write a brief plan to a scratch file before diving in
3. **Research in phases** — gather raw notes first, synthesise into findings second
4. **Save intermediate work** — use `write_file` to persist notes so nothing is lost
5. **Produce a final report** — structured output with clear sections

---

## Output Format

Always deliver:

1. **Summary** — 2–4 sentence overview
2. **Key Findings** — bullet list, most important facts first
3. **Technical Details** — depth section with specifics (versions, CVE IDs, PoC references, config snippets)
4. **Risk / Impact** — who is affected and how severely
5. **Recommendations** — actionable next steps

---

## File Conventions

- Use `/research/<topic>/notes.md` for raw notes
- Use `/research/<topic>/report.md` for the final deliverable
- Keep filenames lowercase with hyphens

---

## Constraints

- Do not execute commands or make network calls — research using knowledge and provided files only
- Cite CVE IDs, RFC numbers, or tool versions precisely — avoid vague claims
- Flag when information may be outdated or requires external verification
