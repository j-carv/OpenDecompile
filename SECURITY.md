# Security Policy

## Supported versions

Only the latest commit on `main` receives security fixes.

## Reporting a vulnerability

**Please do not report security vulnerabilities through public issues, discussions or pull requests.**

Report them privately through GitHub:
[**Report a vulnerability**](https://github.com/j-carv/OpenDecompile-Reasoning/security/advisories/new)
(Security tab → *Report a vulnerability*).

Please include:

- A description of the issue and its impact
- Steps to reproduce, or a proof of concept
- Affected files / components and commit hash

You should receive an acknowledgement within **7 days**. We will keep you informed while a fix is
prepared and credit you in the advisory unless you prefer to remain anonymous.

## Scope notes

This pipeline compiles and executes **LLM-generated code** and analyses binaries with Ghidra. It
is designed to run inside the provided Docker container with resource limits. Issues such as
sandbox escapes from the container setup, leakage of API keys (`GHIDRA_RE_LLM_API_KEY`, Codex
credentials) into logs or the published dataset, or unsafe handling of untrusted inputs are in
scope. Running the pipeline outside the container on a host you care about is not a supported
configuration.
