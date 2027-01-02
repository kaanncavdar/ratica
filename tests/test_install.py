import hashlib
import io
import sys
import tarfile
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from ratica import install
from ratica.install import Asset, ChecksumError, download, engine_assets, install_engine

DATA = bytes(range(256)) * 400  # 100 KiB
SHA = hashlib.sha256(DATA).hexdigest()


@pytest.fixture
def file_server():
    """Serves DATA at /file, honouring Range requests as a real server does (416 for a range past the end);
    counts bytes sent."""
    sent = {"bytes": 0}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            start = 0
            if "Range" in self.headers:
                start = int(self.headers["Range"].split("=")[1].split("-")[0])
                if start >= len(DATA):
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{len(DATA)}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(206)
            else:
                self.send_response(200)
            body = DATA[start:]
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            sent["bytes"] += len(body)

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}/file", sent
    srv.shutdown()


def test_download_verifies_and_reports_progress(file_server, tmp_path):
    url, _ = file_server
    seen = []
    path = download(url, tmp_path / "f.bin", SHA, on_progress=lambda done, total: seen.append((done, total)))
    assert path.read_bytes() == DATA
    assert seen[-1] == (len(DATA), len(DATA))


def test_download_resumes_a_partial_file(file_server, tmp_path):
    url, sent = file_server
    (tmp_path / "f.bin.part").write_bytes(DATA[:60000])
    download(url, tmp_path / "f.bin", SHA)
    assert sent["bytes"] == len(DATA) - 60000
    assert (tmp_path / "f.bin").read_bytes() == DATA


def test_a_download_stopped_after_its_last_byte_is_finished_without_asking_again(file_server, tmp_path):
    url, sent = file_server
    (tmp_path / "f.bin.part").write_bytes(DATA)
    download(url, tmp_path / "f.bin", SHA)
    assert (tmp_path / "f.bin").read_bytes() == DATA
    assert sent["bytes"] == 0


def test_a_partial_file_longer_than_the_file_is_downloaded_again(file_server, tmp_path):
    url, _ = file_server
    (tmp_path / "f.bin.part").write_bytes(DATA + b"left over")
    download(url, tmp_path / "f.bin", SHA)
    assert (tmp_path / "f.bin").read_bytes() == DATA
    assert not (tmp_path / "f.bin.part").exists()


def test_download_rejects_a_wrong_checksum(file_server, tmp_path):
    url, _ = file_server
    with pytest.raises(ChecksumError):
        download(url, tmp_path / "f.bin", "0" * 64)
    assert not (tmp_path / "f.bin").exists()
    assert not (tmp_path / "f.bin.part").exists()


def test_existing_verified_file_is_not_downloaded_again(file_server, tmp_path):
    url, sent = file_server
    download(url, tmp_path / "f.bin", SHA)
    download(url, tmp_path / "f.bin", SHA)
    assert sent["bytes"] == len(DATA)


def _zip(files: dict[str, bytes]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return out.getvalue()


def _tar(files: dict[str, bytes]) -> bytes:
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as t:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))
    return out.getvalue()


@pytest.fixture
def engine_release(tmp_path, monkeypatch):
    """The llama.cpp release page as a local server: ``publish({name: archive})`` puts archives on it and makes
    them this machine's engine; returns how many each was asked for."""
    monkeypatch.setenv("RATICA_HOME", str(tmp_path / "home"))
    files, asked = {}, {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            name = self.path.rsplit("/", 1)[-1]
            asked[name] = asked.get(name, 0) + 1
            self.send_response(200)
            self.send_header("Content-Length", str(len(files[name])))
            self.end_headers()
            self.wfile.write(files[name])

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(install, "LLAMA_URL", f"http://127.0.0.1:{srv.server_address[1]}/")

    def publish(archives: dict[str, bytes]):
        files.update(archives)
        assets = [Asset(name, hashlib.sha256(data).hexdigest(), len(data)) for name, data in archives.items()]
        monkeypatch.setattr(install, "engine_assets", lambda system, backend: assets)
        return asked

    yield publish
    srv.shutdown()


def test_the_engine_and_its_runtime_are_unpacked_together(engine_release, tmp_path):
    asked = engine_release({"engine.zip": _zip({"build/bin/llama-server.exe": b"exe", "build/bin/ggml.dll": b"d"}),
                            "cudart.zip": _zip({"cudart64_12.dll": b"rt"})})
    server = install_engine("Windows", "cuda")
    assert server.read_bytes() == b"exe"
    assert server.is_relative_to(tmp_path / "home" / "engines")
    assert (server.parent / "ggml.dll").exists()
    assert sorted(p.name for p in server.parents[2].rglob("*.dll")) == ["cudart64_12.dll", "ggml.dll"]
    assert not (tmp_path / "home" / "downloads").exists()  # the archives go once unpacked
    assert install_engine("Windows", "cuda") == server
    assert asked == {"engine.zip": 1, "cudart.zip": 1}  # installed once


def test_a_linux_engine_comes_in_a_tarball_and_can_be_run(engine_release):
    engine_release({"engine.tar.gz": _tar({"build/bin/llama-server": b"#!/bin/sh"})})
    server = install_engine("Linux", "cpu")
    assert server.read_bytes() == b"#!/bin/sh"
    if sys.platform != "win32":  # Windows has no execute bit
        assert server.stat().st_mode & 0o100


def test_an_archive_without_the_server_is_not_taken_for_an_installed_engine(engine_release):
    asked = engine_release({"engine.zip": _zip({"README.md": b"no server here"})})
    for _ in range(2):
        with pytest.raises(RuntimeError, match="llama-server was not found"):
            install_engine("Windows", "cpu")
    assert asked == {"engine.zip": 1}  # the verified archive is kept, not asked for again


def test_windows_cuda_needs_the_engine_and_the_cuda_runtime():
    names = [a.name for a in engine_assets("Windows", "cuda")]
    assert names == ["llama-b11211-bin-win-cuda-12.4-x64.zip", "cudart-llama-bin-win-cuda-12.4-x64.zip"]


def test_cpu_fallback_uses_a_build_without_gpu_libraries():
    assert [a.name for a in engine_assets("Windows", "cpu")] == ["llama-b11211-bin-win-cpu-x64.zip"]
    assert [a.name for a in engine_assets("Linux", "cpu")] == ["llama-b11211-bin-ubuntu-x64.tar.gz"]


def test_every_supported_platform_has_pinned_assets():
    for system, backend in [("Windows", "vulkan"), ("Windows", "cpu"), ("Linux", "vulkan"), ("Linux", "cuda"),
                            ("Linux", "cpu"), ("Darwin", "metal")]:
        assets = engine_assets(system, backend)
        assert assets and all(len(a.sha256) == 64 for a in assets)


def test_a_download_stopped_midway_keeps_what_it_has_for_later(file_server, tmp_path):
    url, _ = file_server
    with pytest.raises(InterruptedError):
        download(url, tmp_path / "f.bin", SHA, should_stop=lambda: True)
    assert not (tmp_path / "f.bin").exists()
    assert (tmp_path / "f.bin.part").exists()  # resumed by the next download


def test_an_installed_engine_that_lost_its_server_is_installed_again(engine_release, tmp_path):
    """An antivirus took llama-server.exe away, or a deletion stopped halfway: the new engine could not take the
    place of the folder left, and every setup failed after its download."""
    engine_release({"engine.zip": _zip({"llama-server.exe": b"exe", "ggml.dll": b"d"})})
    server = install_engine("Windows", "cpu")
    server.unlink()
    assert install_engine("Windows", "cpu").read_bytes() == b"exe"
