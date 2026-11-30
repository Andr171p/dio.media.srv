
class StorageCleanupIncompleteError(Exception):
    """Storage key still requires physical cleanup."""


class DeletionNotDueError(Exception):
    pass
