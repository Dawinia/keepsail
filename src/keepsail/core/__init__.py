"""keepsail.core — the base layer.

Must not import the upper layers (`cli`, `gates`, `sensors`, `engineering`),
directly or transitively, so the core can be imported (e.g. by the daemon)
without dragging in the CLI/gate/sensor/engineering stack. It does not import
`keepsail.store` either. Both are import contracts in `.importlinter`
(`core-is-base`, `core-without-store`).
"""
# @knowledge:d-keepsail-core-is-base
