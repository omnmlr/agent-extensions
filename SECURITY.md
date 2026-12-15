# Security policy

## Report a concern privately

Do **not** put sensitive details in a public issue, pull request, discussion,
commit, CI log or attachment.

1. Open the [repository security page](https://github.com/omnmlr/agent-extensions/security).
   If **Report a vulnerability** is available, use GitHub's
   [private reporting form](https://docs.github.com/en/code-security/how-tos/report-and-fix-vulnerabilities/report-privately).
2. If the form is unavailable, keep the details private until a maintainer
   establishes a verified private contact through this repository. You can
   ask for that contact publicly **without describing the issue**. Do not
   send files to an unverified account.

Privately include the affected revision, OS, Python and client versions,
expected behavior, observed impact and a minimal example with synthetic data.
Remove credentials, leases, personal paths, conversations and user media. Do
not include a real task database or agent export.

This project is in development. Report findings against the affected commit;
there is no published stable support window or guaranteed response time.

## Use the toolkit safely

- Install reviewed code into a trusted Python environment. Keep project skill
  changes in preview until you understand which files will change. Respect
  client approval prompts. A skill does not grant permissions.
- Keep local state private, outside shared worktrees. It is not encrypted by
  the toolkit. Worker names and project labels do not separate users.
- Treat handoffs, model replies, tool output and media as untrusted data.
  Review a handoff before import. A digest identifies bytes, not the sender.
- Run local decoders from trusted locations. Resource limits and Python's
  isolated mode do not replace operating system isolation.
- Review what your host sends to its provider. Local processing does not
  make a host's conversation, logs or uploaded files private.

See [architecture and trust boundaries](docs/architecture.md) for the data
paths, controls and limits of each component.
