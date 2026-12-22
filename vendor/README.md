# Locked Hirsel libraries

`lash.hpkg-set` is the output of `hirsel vendor . --archive vendor/lash.hpkg-set`.
It contains the published library frames referenced by [hirsel.lock](../hirsel.lock).
The [harness manifest](../harness/hirsel.hdata) uses `Store` locators because
the preview registry lacks some of these encoding 7 roots. Follow the
[import instructions](../README.md#the-hirsel-toolchain) before using a new
cache. Import checks the exact lock and every library before admitting it.

`hirsel audit harness --locked` checks the pinned libraries and their authority
from this store. It does not establish availability in the preview registry.
Regenerate the archive with the pinned compiler whenever the lock changes.
Never edit the binary or lock manually.

The source of the toolchain libraries is the Hirsel revision in
[hirsel.rev](../hirsel.rev). The additional encoding 7 inputs come from
hirsel-lang/unicode at 15a2dd4, regex at b35542b, jsonschema at 7764f06,
mcp at a5bbd0b and search at 719388f. Their dependency roots were updated
for the new encoding. The exact json_value frame and all transitive roots
are identified in the lock.

## Notices

The MIT terms in [LICENSE](../LICENSE) apply to analytics, h2, h3, http_wire,
quic, search, unicode and MCP's router, bearer admission, session registry
and raw JSON-RPC helpers. Copyright (c) 2026 Samuel Galanakis.

The same MIT terms apply to aws_sigv4, bitpack, jsonschema, regex and s3.
Copyright (c) 2026 Hirsel.

The MCP SDK is distributed under [Apache 2.0](LICENSE-APACHE).
