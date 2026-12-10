import json
import os


def write_token_file(filepath, token):
    """
    Write an OAuth access token to disk as JSON, readable only by the current user.

    The token is a bearer credential, so other local users must not be able to read it.
    os.open only applies the mode when it creates the file, so chmod also tightens
    files that were created earlier with looser permissions, before the new token is written.

    Example token: {"access_token": "...", "token_type": "Bearer", "expires_in": 3600, "expires_at": 1700000000}
    """
    fd = os.open(filepath, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.chmod(filepath, 0o600)
    with os.fdopen(fd, "w") as file:
        json.dump(token, file)
