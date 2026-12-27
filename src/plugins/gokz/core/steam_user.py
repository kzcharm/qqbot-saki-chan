def validate_steamid64(value: str) -> str:
    """Accept only a public, individual Steam account in canonical form."""
    if not (
        len(value) == 17 and value.isascii() and value.isdecimal()
        and 76561197960265728 < int(value) <= 76561202255233023
    ):
        raise ValueError("Invalid SteamID64")
    return value
