"""The exceptions of the practice deltalake, with the same names and the same family as the real ones."""


class DeltaError(Exception):
    """The base of every Delta Lake error."""


class CommitFailedError(DeltaError):
    """Another writer committed the same version first."""


class DeltaProtocolError(DeltaError):
    """The table needs a reader or writer feature this client does not have."""


class TableNotFoundError(DeltaError):
    """There is no Delta table at this path."""


class SchemaMismatchError(DeltaError):
    """The data does not match the table's schema."""
