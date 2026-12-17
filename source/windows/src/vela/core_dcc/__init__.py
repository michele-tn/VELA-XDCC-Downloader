"""Pure DCC core (no Qt), port of `android/core-dcc`.

Modules: `messages` (CTCP DCC parser), `ip` (offer literals),
`address_policy` (address classes and post-DNS check), `errors`
(`AREA-NNN` codes), `ack` (32-bit ACK), `filenames` (sanitization),
`validator` (offer acceptance), `state_machine` (CONTRACTS §1),
`receiver` (active/passive receive), `content_safety` (warnings and SHA-256).
"""
