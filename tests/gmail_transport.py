"""In-memory HTTPS boundary for Gmail GETs. No credentials or real requests."""
import io
import json
from contextlib import ExitStack, contextmanager
from email.message import Message
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlsplit

import providers


class Reply(io.BytesIO):
    def __init__(self, result):
        self.status = result if isinstance(result, int) else 200
        self.reason = "private-response"
        self.headers = Message()
        super().__init__(json.dumps(result).encode())


@contextmanager
def mail_server(route):
    requests = []
    connections = []

    class Connection:
        def __init__(self, host, **kwargs):
            assert host == "gmail.googleapis.com"
            self.closed = False
            connections.append(self)

        def request(self, method, target, body=None, headers=None):
            assert not self.closed and method == "GET" and body is None
            assert target.startswith("/gmail/v1/users/me/")
            self.current = (target, headers["Authorization"])
            requests.append(self.current)

        def getresponse(self):
            return Reply(route(*self.current))

        def close(self):
            self.closed = True

    def open_once(req, timeout):
        url = urlsplit(req.full_url)
        assert url.hostname == "gmail.googleapis.com" and req.get_method() == "GET"
        target = url.path + ("?" + url.query if url.query else "")
        args = target, req.get_header("Authorization")
        requests.append(args)
        response = Reply(route(*args))
        if response.status >= 300:
            raise HTTPError(req.full_url, response.status, response.reason, response.headers, response)
        return response

    with ExitStack() as stack:
        stack.enter_context(patch.object(providers, "urlopen", open_once))
        stack.enter_context(patch.object(providers.http.client, "HTTPSConnection", Connection))
        yield requests, connections
