"""Behind the Cloudera AI application proxy the browser addresses the app by its public host, not by loopback.

`V2_ALLOWED_HOSTS` names those hosts. Every other host is still refused, and the same-origin rules still hold."""
import pytest

from semantic_pipeline_v2 import workspace_server as ws


class _Request:
    local_request = ws.WorkspaceRequest.local_request

    def __init__(self, headers, port=8100, path="/"):
        self.headers, self.sent, self.path = headers, None, path
        self.server = type("S", (), {"server_port": port})()

    def send_json(self, status, body):
        self.sent = status


APP = "workspace.ml-1234.example.cloudera.site"


def test_loopback_is_accepted_and_an_unknown_host_is_refused(monkeypatch):
    monkeypatch.delenv("V2_ALLOWED_HOSTS", raising=False)
    assert _Request({"Host": "127.0.0.1:8100"}).local_request()
    refused = _Request({"Host": APP})
    assert not refused.local_request() and refused.sent == 403


def test_a_listed_public_host_is_accepted_with_its_own_origin(monkeypatch):
    monkeypatch.setenv("V2_ALLOWED_HOSTS", f" {APP} , other.example.org")
    assert _Request({"Host": APP}).local_request()
    assert _Request({"Host": APP, "Origin": f"https://{APP}"}).local_request(mutating=True)
    assert _Request({"Host": "other.example.org", "Origin": "http://other.example.org"}).local_request(mutating=True)


@pytest.mark.parametrize("headers", [
    {"Host": "evil.example.org"},                                         # not listed
    {"Host": APP, "Origin": "https://evil.example.org"},                  # another site's page
    {"Host": APP, "Sec-Fetch-Site": "cross-site"},
    {"Host": "127.0.0.1:8100", "Origin": "https://127.0.0.1:8100"},      # loopback stays http only
])
def test_other_hosts_and_other_origins_are_still_refused(monkeypatch, headers):
    monkeypatch.setenv("V2_ALLOWED_HOSTS", APP)
    request = _Request(headers)
    assert not request.local_request(mutating="Origin" in headers) and request.sent == 403


def test_a_write_without_an_origin_is_refused_on_a_public_host(monkeypatch):
    monkeypatch.setenv("V2_ALLOWED_HOSTS", APP)
    assert not _Request({"Host": APP}).local_request(mutating=True)


def test_the_port_defaults_to_the_application_port(monkeypatch):
    monkeypatch.setenv("CDSW_APP_PORT", "8100")
    assert ws.default_port() == 8100
    monkeypatch.delenv("CDSW_APP_PORT")
    assert ws.default_port() == 8137


WILD = "semantic-workspace-*.ml-1234.example.cloudera.site"


def test_a_workbench_suffix_is_accepted_through_one_star(monkeypatch):
    """Found in a Cloudera AI workbench, 9 December 2026: the application's host is `<subdomain>-<random suffix>.<domain>`
    (for example semantic-workspace-vokh42), so the exact name the start script guessed was refused."""
    monkeypatch.setenv("V2_ALLOWED_HOSTS", WILD)
    host = "semantic-workspace-vokh42.ml-1234.example.cloudera.site"
    assert _Request({"Host": host}).local_request()
    assert _Request({"Host": host, "Origin": f"https://{host}"}).local_request(mutating=True)


@pytest.mark.parametrize("host", [
    "semantic-workspace-.ml-1234.example.cloudera.site",              # empty suffix
    "semantic-workspace-a.b.ml-1234.example.cloudera.site",           # the star never spans a dot
    "semantic-workspace-vokh42.ml-1234.example.cloudera.site.evil.org",
    "evil-semantic-workspace-vokh42.ml-1234.example.cloudera.site",
    "semantic-workspace-VOKH42.ml-1234.example.cloudera.site:443x",
])
def test_the_star_matches_one_suffix_label_only(monkeypatch, host):
    monkeypatch.setenv("V2_ALLOWED_HOSTS", WILD)
    request = _Request({"Host": host})
    assert not request.local_request() and request.sent == 403


def test_a_matched_host_still_needs_its_own_origin(monkeypatch):
    monkeypatch.setenv("V2_ALLOWED_HOSTS", WILD)
    host = "semantic-workspace-vokh42.ml-1234.example.cloudera.site"
    other = "semantic-workspace-docs-c8onct.ml-1234.example.cloudera.site"
    assert not _Request({"Host": host, "Origin": f"https://{other}"}).local_request(mutating=True)


NAVIGATION = {"Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document"}


@pytest.mark.parametrize("site", ["same-site", "cross-site"])
def test_opening_the_page_from_the_workbench_link_is_accepted(monkeypatch, site):
    """Found in a Cloudera AI workbench, 14 December 2026: the application link on the workbench page (and the return
    from its sign-in) is a top-level navigation the browser marks `same-site` or `cross-site`; the page was refused with
    "Same-origin loopback request required". The page itself holds no data, so that navigation to `/` is accepted."""
    monkeypatch.setenv("V2_ALLOWED_HOSTS", APP)
    assert _Request({"Host": APP, "Sec-Fetch-Site": site, **NAVIGATION}).local_request()


@pytest.mark.parametrize("headers, path, mutating", [
    ({"Sec-Fetch-Site": "same-site", **NAVIGATION}, "/api/workspace", False),          # data stays same-origin
    ({"Sec-Fetch-Site": "same-site", **NAVIGATION}, "/workspace-data.js", False),      # a data script is no page
    ({"Sec-Fetch-Site": "cross-site", **NAVIGATION}, "/api/original?id=1", False),
    ({"Sec-Fetch-Site": "same-site", "Sec-Fetch-Mode": "cors", "Sec-Fetch-Dest": "empty"}, "/", False),   # a script's fetch
    ({"Sec-Fetch-Site": "same-site", "Sec-Fetch-Mode": "no-cors", "Sec-Fetch-Dest": "script"}, "/", False),
    ({"Sec-Fetch-Site": "same-site", "Sec-Fetch-Mode": "no-cors", "Sec-Fetch-Dest": "document"}, "/", False),   # not a navigation
    ({"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "iframe"}, "/", False),   # framed by another site
    ({"Sec-Fetch-Site": "same-site", **NAVIGATION, "Origin": f"https://{APP}"}, "/", True),          # never a write
    ({"Sec-Fetch-Site": "same-site", **NAVIGATION, "Origin": "https://evil.example.org"}, "/", False),
])
def test_only_the_page_navigation_is_excepted(monkeypatch, headers, path, mutating):
    monkeypatch.setenv("V2_ALLOWED_HOSTS", APP)
    request = _Request({"Host": APP, **headers}, path=path)
    assert not request.local_request(mutating=mutating) and request.sent == 403


def test_the_navigation_exception_never_admits_an_unlisted_host(monkeypatch):
    monkeypatch.setenv("V2_ALLOWED_HOSTS", APP)
    request = _Request({"Host": "evil.example.org", "Sec-Fetch-Site": "same-site", **NAVIGATION})
    assert not request.local_request() and request.sent == 403


# ---- the page reply itself, on a real server (security review, 14 December 2026) ----

@pytest.fixture(scope="module")
def served(tmp_path_factory):
    import os
    from pathlib import Path
    from threading import Thread
    from semantic_pipeline_v2.workspace import review_database
    pg_bin = os.environ.get("V2_PG_BIN")
    if not pg_bin:
        pytest.skip("set V2_PG_BIN for the page reply tests")
    with review_database(tmp_path_factory.mktemp("page-tests") / "state", Path(pg_bin)) as database:
        with ws.create_server(0, database) as server:
            worker = Thread(target=server.serve_forever)
            worker.start()
            try:
                yield server
            finally:
                server.shutdown()
                worker.join()


def _get(server, headers):
    from http.client import HTTPConnection
    connection = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
    try:
        connection.request("GET", "/", headers=headers)
        response = connection.getresponse()
        return response.status, response.getheaders(), response.read()
    finally:
        connection.close()


@pytest.mark.parametrize("site", ["same-site", "cross-site"])
def test_a_navigation_from_another_page_gets_no_session_and_is_sent_round(served, site):
    """The session cookies are SameSite=Strict, so a navigation from another page carries none: answering it with the
    page would start a new admin session over the reader's own. It gets a page with no cookie that loads `/` again from
    this origin; that second request carries the cookies and is answered as before."""
    status, headers, body = _get(served, {"Sec-Fetch-Site": site, **NAVIGATION})
    assert status == 200 and not [v for k, v in headers if k == "Set-Cookie"]
    assert b'http-equiv="refresh"' in body and b"workspace.js" not in body and len(body) < 400
    assert dict(headers).get("Content-Security-Policy") == "frame-ancestors 'self'"


def test_a_direct_visit_still_gets_the_page_and_its_first_session(served):
    status, headers, body = _get(served, {})
    assert status == 200 and b'http-equiv="refresh"' not in body
    assert any(k == "Set-Cookie" and "SameSite=Strict" in v for k, v in headers)
    status, headers, body = _get(served, {"Sec-Fetch-Site": "same-origin", **NAVIGATION})
    assert status == 200 and b'http-equiv="refresh"' not in body
