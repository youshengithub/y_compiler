"""HTTP transport for the Y VM. Response handles stay open until closed."""

from http.client import HTTPException, IncompleteRead
import ssl
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def valid_field_name(name):
    return bool(name) and name.isascii() and all(c.isalnum() or c in "!#$%&'*+-.^_`|~" for c in name)


def open_response(method, url, headers, body, timeout):
    try:
        target = urlsplit(url)
        if target.scheme not in {"http", "https"} or not target.hostname or target.username is not None:
            return None
        if any(ord(char) < 33 or ord(char) == 127 for char in url):
            return None
        fields = {}
        forbidden = {"host", "content-length", "transfer-encoding", "connection"}
        for line in headers.split("\n"):
            if not line:
                continue
            name, separator, value = line.partition(":")
            if (not separator or not valid_field_name(name)
                    or name.lower() in forbidden
                    or any(ord(c) < 32 and c != "\t" or ord(c) > 126 for c in value)):
                return None
            fields[name] = value.strip()
        request = Request(url, data=bytes(body) if method == 1 else None, headers=fields,
                          method="POST" if method == 1 else "GET")
        opener = build_opener(NoRedirect, HTTPSHandler(context=ssl.create_default_context()))
        try:
            return opener.open(request, timeout=timeout / 1000)
        except HTTPError as error:
            return error  # The status and body of a server response are still available.
    except (OSError, URLError, ValueError, HTTPException):
        return None

def read_body(response, capacity):
    data = response.read(capacity)
    # Bounded HTTPResponse.read() may return an empty byte string at a
    # premature close even though its Content-Length has not been satisfied.
    stream = response.fp if isinstance(response, HTTPError) else response
    remaining = getattr(stream, "length", None)
    if not data and remaining is not None and remaining > 0:
        raise IncompleteRead(b"", remaining)
    return data
