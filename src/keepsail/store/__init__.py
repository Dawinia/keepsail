"""keepsail's runtime stores: the one owner of every runtime file keepsail writes.

Each runtime store under the workspace (Change records, context session records,
operation logs, gate-block records, verification results, observer process files)
has exactly one owner module in this package. The owner alone decides where the
data lives, how it is locked and how a read stays consistent; other code calls it
by identifier (a Change id, a session, ...) and gets values (immutable snapshots),
never runtime file paths.

Modules whose name starts with an underscore (`_layout`, `_lock`, `_atomic`,
`_writer`, `_switch`, `_index`, `_legacy_log`) are private to this package.
"""
