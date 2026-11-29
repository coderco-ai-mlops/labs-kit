"""Shared messages for the practice version of PySpark."""

GO_FURTHER = "If the spelling is right, it is in the real PySpark: see Go further in this lab."


def not_included(what: str) -> str:
    return f"The practice version of PySpark on the labs site does not include {what}. {GO_FURTHER}"


def module_getattr(module: str):
    """A module-level __getattr__ that says, in a plain sentence, that a name is not in the practice version."""
    def __getattr__(name: str):
        if name.startswith("__"):
            raise AttributeError(f"module '{module}' has no attribute '{name}'")
        raise ImportError(not_included(f"`{module}.{name}`"))
    return __getattr__
