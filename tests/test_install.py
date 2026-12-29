import re
import struct

import pytest
from fastapi.testclient import TestClient

import api.index as server

client = TestClient(server.app)
PAGE = client.get("/")


def test_manifest_can_be_installed_under_any_path():
    response = client.get("/manifest.webmanifest")
    assert response.headers["content-type"].startswith("application/manifest+json")
    data = response.json()
    # /lease/ 아래에서 열리므로 주소는 모두 상대 경로여야 하고, id를 쓰면 같은 서버의 다른 앱과 겹칠 수 있다
    assert data["start_url"] == data["scope"] == "./" and data["display"] == "standalone" and "id" not in data
    assert {i["purpose"] for i in data["icons"]} == {"any", "maskable"}
    for icon in data["icons"]:
        body = client.get("/" + icon["src"]).content
        assert body[:8] == b"\x89PNG\r\n\x1a\n" and "%dx%d" % struct.unpack(">II", body[16:24]) == icon["sizes"]


def test_page_links_exist_and_are_relative():
    links = re.findall(r'<link rel="(?:manifest|icon|apple-touch-icon)" href="([^"]+)"', PAGE.text)
    assert len(links) == 3 and not any(link.startswith("/") for link in links)
    assert all(client.get("/" + link).status_code == 200 for link in links)


def test_new_version_is_checked_every_time():
    assert PAGE.headers["cache-control"] == client.get("/sw.js").headers["cache-control"] == "no-cache"


def test_worker_never_keeps_what_the_user_sends():
    worker = client.get("/sw.js")
    assert worker.headers["content-type"].startswith("text/javascript")
    assert 'request.method !== "GET"' in worker.text
    assert not re.search(r"api/(review|extract|feedback)", worker.text)


@pytest.mark.parametrize("name", ["index.html", "..%2F.env", ".env", "api"])
def test_other_files_are_not_served(name):
    assert client.get("/" + name).status_code == 404


def test_fonts_and_pictures_used_by_the_pages_are_served():
    pages = PAGE.text + client.get("/ops").text
    names = set(re.findall(r'(?:url\(|src=")([\w-]+\.(?:woff2|webp))', pages))
    assert len(names) == 4
    for name in names:
        response = client.get("/" + name)
        assert response.status_code == 200 and response.headers["cache-control"] == "max-age=604800"


def test_page_does_not_start_with_an_example_contract():
    assert re.search(r'<textarea id="text"[^>]*></textarea>', PAGE.text) and 'value = info.samples[0]' not in PAGE.text
