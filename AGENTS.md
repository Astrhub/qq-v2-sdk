# AGENTS.md — Repository Engineering Guidelines

These guidelines apply to coding agents and contributors working in this repository.

## 1. Architecture & Dependencies

- **Framework-agnostic by default**: Keep library code independent of specific host applications or frameworks unless explicitly scoped as an adapter.
- **Layered API design**: Keep high-level convenience facades thin and ergonomic while preserving direct, backward-compatible access to low-level primitives for advanced integrations.
- **Minimal runtime dependencies**: Do not add new runtime dependencies without explicit approval. Keep optional tooling in `[project.optional-dependencies]`.
- **Explicit safety boundaries**: Do not silently swallow errors, hide breaking behavior, or auto-retry non-idempotent writes whose outcome is uncertain.

## 2. Code, Typing & Comments

Follow **Google-style docstrings** for structure and **Cloudflare-style restraint** for content:

- **Public docstrings (Google style, English)**:
  - Start with a single concise imperative sentence describing what the symbol does; do not restate its name.
  - Rely on Python type annotations (with `py.typed`); **do not repeat type names** inside `Args:` or `Returns:`.
  - Include `Args:`, `Returns:`, or `Raises:` only for non-obvious constraints, invariants, defaults, or failure modes. Skip boilerplate for self-evident parameters.
- **Private helpers & inline comments (Why, not What)**:
  - Keep docstrings on private helpers (`_name`) to one line only when behavior is non-obvious.
  - **Remove** comments that merely narrate the code (e.g., `# fetch token`, `# return response`).
  - **Keep** concise comments explaining *why* (ordering requirements, concurrency invariants, upstream API quirks, or security checks).

## 3. README & Documentation

- **Clean language separation**: When maintaining bilingual docs (e.g., `README.md` + `README.zh-CN.md`, or i18n doc sites), keep each page in a single language. Never interleave English and Chinese paragraphs on the same page, and keep content parity across locales.
- **Natural, user-facing prose**:
  - Write cohesive paragraphs and scannable feature bullets; avoid choppy checklist-like micro-sentences, stiff literal translations, and internal project jargon.
  - Keep the README focused on what the library does, installation, and a minimal working example. Move deep concepts, error taxonomy, and operational edge cases into `docs/`.
  - Use **absolute URLs** in README files for repository links, examples, license files, and documentation so they render cleanly on package registries (e.g., PyPI).
- **Consistent domain terminology**: Use standard industry and upstream platform terms consistently across code, English docs, and localized docs.

## 4. Licensing, Packaging & Releases

- **Legal files & PEP 639 metadata**:
  - Keep `LICENSE` and `NOTICE` as clean plain text (never embed Markdown link syntax in plain-text legal files).
  - In `pyproject.toml`, declare `license` (SPDX expression) and `license-files`; **do not** duplicate legacy `License :: OSI Approved :: ...` entries in `classifiers`.
- **Release hygiene**:
  - Keep `project.version` and `CHANGELOG` dates synchronized before tagging a release.
  - Prefer OIDC Trusted Publishing for automated registry releases and keep post-release notifications non-blocking (`continue-on-error: true`).

## 5. Testing, Git & Verification

- **Minimal, high-signal tests**: Prefer concise regression assertions in existing test files over bloated test matrices.
- **Git boundaries**: Make local commits only in the active workspace. **Never** run `git push`, create tags, open PRs, or publish packages unless explicitly requested.
- **Local hooks**: If the pre-commit hook is missing, ask once per session whether to install it in this checkout. Run `pre-commit install` only with approval. If the user declines or skips the prompt, continue without installing it.
- **Pre-commit verification**: Run the project's test suite, linter, strict docs build (if configured), and package build before completing a task:
  ```bash
  pytest -q
  ruff check
  ruff format --check
  mkdocs build --strict   # if docs are present
  python -m build         # when packaging/metadata changes
  ```
