# Locked Hirsel libraries

`lash.hpkg-set` is the output of `hirsel vendor . --archive vendor/lash.hpkg-set`.
It contains the published library frames referenced by [hirsel.lock](../hirsel.lock).
The development compiler uses package encoding 7, and some of these roots are
unavailable from the public registry. Import checks the exact lock and every
library before admitting the closure. Regenerate it with the pinned compiler
whenever the lock changes. Never edit the binary or lock manually.

The source of the toolchain libraries is the Hirsel revision in
[hirsel.rev](../hirsel.rev). The additional encoding 7 inputs come from
hirsel-lang/unicode at 0f516a3, regex at 5402d00, jsonschema at b052898,
mcp at 1ab7fcc and search at bf9f41d. Their dependency roots were updated
for the new encoding. The exact json_value frame and all transitive roots
are identified in the lock.

## Notices

The MIT terms in [LICENSE](../LICENSE) apply to analytics, h2, h3, http_wire,
quic, search, unicode and MCP's router, bearer admission, session registry
and raw JSON-RPC helpers. Copyright (c) 2026 Samuel Galanakis.

The same MIT terms apply to aws_sigv4, bitpack, jsonschema, regex and s3.
Copyright (c) 2026 Hirsel.

The MCP SDK is distributed under [Apache 2.0](LICENSE-APACHE).
