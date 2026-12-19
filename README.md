# A11ySweep

![License: MIT](https://img.shields.io/badge/license-MIT-green) ![Python 3](https://img.shields.io/badge/python-3-blue) ![CLI](https://img.shields.io/badge/platform-CLI-black)

> A page-wide accessibility audit for an HTML file or a URL. One Python file, standard library only.

A11ySweep reads a page, runs ten common WCAG checks and prints a report grouped by severity. Each finding has the line number, the element and the WCAG success criterion it breaks. Use it for a quick check on a local file, or in a script where a non-zero exit code should fail a build.

## Overview

The page is parsed with Python's `html.parser` into a small element tree that remembers the line of every tag. Each check walks that tree and returns findings with a rule id, a severity, a message and a WCAG reference. The tool does not run a browser, so it checks what the HTML says, not what a screen reader announces. Treat a clean report as a good start, not as a pass.

## Features

- Images without `alt`, with `alt=""` accepted for decoration.
- Form fields without a label: `<label for>`, a wrapping `<label>`, `aria-label`, `aria-labelledby` or `title` all count.
- Missing or empty `lang` on `<html>`.
- Heading levels that skip, such as `h1` to `h3`.
- Links and buttons with no text, label or image alt.
- Duplicate `id` values.
- Missing or empty page `<title>`.
- Low text contrast from inline `color` and `background` styles, with the 3:1 limit for large text.
- Tables with no `<th>` header cells.
- A report grouped into errors and warnings, with the WCAG reference for each finding.
- `--json` output, and exit code 1 when errors are found.

## Usage

```sh
git clone https://github.com/SUDARSHANCHAUDHARI/A11ySweep.git
cd A11ySweep
python3 a11ysweep.py samples/sample.html          # audit a file
python3 a11ysweep.py https://example.com          # audit a URL
python3 a11ysweep.py --json samples/sample.html   # machine-readable report
python3 a11ysweep.py --fail-on warning page.html  # exit 1 on warnings too
python3 a11ysweep.py --list-rules                 # show every check
cat page.html | python3 a11ysweep.py -            # read from stdin
```

Exit codes: `0` no errors, `1` errors found (or warnings with `--fail-on warning`), `2` the input could not be read.

Run the tests:

```sh
python3 -m unittest discover -s tests
```

`samples/sample.html` is a small cafe page with known problems, and `samples/clean.html` passes every check.

## Limits

- Contrast is checked only for inline `style` attributes with hex, `rgb()` or basic named colours. Colours from stylesheets or `var()` are skipped.
- The page is not rendered, so scripts, CSS and ARIA roles added at run time are not seen.
- A URL must answer with `text/html` or `application/xhtml+xml` (or no content type). Anything else, such as a PDF, an image or JSON, is refused with exit code 2. A local file with NUL bytes is refused too.
- A fetch stops after 15 s without data, or 30 s in total. Pages over 5 MB, responses that end before `Content-Length`, and redirects to anything but http or https are errors.
- Elements nested deeper than 200 levels are checked but not opened as parents, so a hostile page cannot overflow the parser.
- Duplicate `id` maps to WCAG 4.1.1, which WCAG 2.2 marked obsolete. It is still worth fixing because it breaks label and ARIA links.

## Requirements

- Python 3.8 or newer, standard library only. Nothing to install.

## Tech Stack

- Python 3 standard library: `html.parser`, `argparse`, `urllib`, `dataclasses`, `unittest`

## License

MIT © 2026 Sudarshan Kishor Chaudhari (SudarshanTechLabs) — see [LICENSE](LICENSE).

---

## About

I'm Sudarshan Kishor Chaudhari, a Senior Quality Engineer, Test Automation specialist, and AI systems builder based in Bangkok, Thailand.

I have 13+ years of experience in software quality engineering, working across SaaS, fintech, gaming, web, mobile, cloud, and digital signage platforms. My background combines hands-on test automation with QA leadership, test strategy, CI/CD, release quality, production investigation, and cross-platform validation.

Alongside my professional QA career, I run [SudarshanTechLabs](https://sudarshantechlabs.com/), my independent engineering and product lab where I design, build, test, and ship software across Android, web, AI, cybersecurity, developer tooling, and cross-platform applications.

### What I work on

- ⚙️ **Quality Engineering & Test Automation** — Playwright, Selenium, Cypress, Appium, API testing, automation frameworks, end-to-end testing, CI/CD, release gates, GitHub Actions, risk-based testing, and production validation
- 🤖 **AI Systems & Automation** — AI agents, multi-agent orchestration, MCP servers, AI-assisted QA, prompt tooling, developer workflows, automation systems, and Claude Code plugins
- 📱 **Mobile & Cross-Platform Applications** — Android applications built with Kotlin and Jetpack Compose, Google Play releases, automated build and publishing pipelines, and cross-platform development spanning iOS, web, Windows, and macOS
- 🌐 **Web Applications & Platforms** — Full-stack applications using Next.js, TypeScript, Firebase, Cloudflare, REST APIs, and modern web infrastructure
- 🛠️ **Developer Tooling & CLI Engineering** — Rust, Python, TypeScript, CLI utilities, multi-repository tooling, build automation, release tooling, and engineering productivity systems
- 🛡️ **Cybersecurity & Observability** — Threat detection, log analysis, security auditing, vulnerability assessment, monitoring, and security-focused developer tools
- 📺 **Digital Signage & Device Platforms** — Content validation, playback testing, device compatibility, production investigation, monitoring, and QA across diverse hardware and operating-system environments

My work sits at the intersection of quality engineering, automation, AI, and software development. I approach products with a QA mindset from the beginning: understanding failure modes, designing for testability, automating repetitive work, and building release confidence into the engineering process.

Through SudarshanTechLabs, I also build products and tools from idea to production, covering architecture, development, testing, CI/CD, release automation, monitoring, and ongoing maintenance.

🌐 [sudarshantechlabs.com](https://sudarshantechlabs.com/) · 💼 [LinkedIn](https://linkedin.com/in/sudarshan-chaudhari) · 🐙 [GitHub](https://github.com/SUDARSHANCHAUDHARI) · ✉️ [sunny.sudarshan@gmail.com](mailto:sunny.sudarshan@gmail.com)
