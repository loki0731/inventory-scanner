def task_credential_ids(configuration: dict) -> list[int]:
    """Read both current task settings and older single-credential runs."""
    ids = configuration.get("credential_ids")
    if ids is None:
        primary = configuration.get("credential_id")
        return [primary] if primary is not None else []
    return list(dict.fromkeys(ids))
