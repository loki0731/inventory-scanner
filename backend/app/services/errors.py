def classify_error(exc: Exception) -> str:
    message = str(exc).casefold()
    error = f"{type(exc).__name__} {message}".casefold()
    if isinstance(exc, TimeoutError) or any(term in error for term in ("timeout", "timed out")):
        return "TIMEOUT"
    if any(term in error for term in (
        "auth", "permission denied", "permissiondenied", "unauthorized",
        "401", "logon failure", "access is denied",
    )):
        return "AUTH_FAILED"
    if isinstance(exc, ConnectionError) or any(term in error for term in (
        "unreachable", "refused", "name or service", "nodename",
        "connection", "no route to host", "failed to resolve",
    )):
        return "UNREACHABLE"
    return "FAILED"
