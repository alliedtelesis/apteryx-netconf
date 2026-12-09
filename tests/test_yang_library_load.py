import apteryx
import html
import os
import pytest
import re
import shutil
import signal
import socket
import subprocess
import tempfile
import time
from conftest import connect

# apteryx-netconf loads the models the YANG library (/yang-library) lists, and
# loads them again when it changes; with no YANG library it loads none, and
# with --all-models every model, whatever the YANG library lists. Its hello
# lists the models loaded when the session started.

BUILD = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".build"))
NETCONF = os.path.abspath(os.path.join(BUILD, "..", "apteryx-netconf"))
TOOL = os.path.join(BUILD, "usr", "bin", "apteryx-yang-library")
APTERYXD = os.path.join(BUILD, "usr", "bin", "apteryxd")
APTERYX = os.path.join(BUILD, "usr", "bin", "apteryx")
MODELS = os.path.join(BUILD, "etc", "apteryx", "schema") + "/"
SOCK = os.path.join(BUILD, "apteryx-netconf.sock")
# The features run.sh writes the YANG library with (and not "magic")
DEFAULT_FEATURES = ["dummy", "test-time", "ether", "fast"]


def write_yang_library(*args, env=None):
    subprocess.run([TOOL, "-m", MODELS] + list(args), env=env, check=True, stdout=subprocess.DEVNULL)


def wait_for(check, timeout=5):
    end = time.time() + timeout
    while time.time() < end:
        if check():
            return True
        time.sleep(0.1)
    return check()


def hello(sock_path=SOCK):
    """The capabilities in the hello of a new session"""
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(5)
    sock.connect(sock_path)
    data = b""
    while b"]]>]]>" not in data:
        chunk = sock.recv(65536)
        if not chunk:
            break
        data += chunk
    sock.close()
    return [html.unescape(c) for c in re.findall(r"<nc:capability>([^<]*)</nc:capability>", data.decode())]


def module(capabilities, name):
    """A module's capability, or None"""
    for c in capabilities:
        if re.search(r"[?&]module=%s(&|$)" % re.escape(name), c):
            return c
    return None


def features(capabilities, name):
    """The features a module's capability lists, or None without the module"""
    c = module(capabilities, name)
    if c is None:
        return None
    m = re.search(r"[?&]features=([^&]*)", c)
    return m.group(1).split(",") if m else []


def default_loaded():
    caps = hello()
    return features(caps, "testing") == ["dummy", "test-time"] and module(caps, "testing-2") is not None


@pytest.fixture
def yang_library():
    """Change the YANG library of the shared apteryx-netconf, and write
    run.sh's back afterwards, waiting for apteryx-netconf to load it."""
    yield write_yang_library
    write_yang_library(*DEFAULT_FEATURES)
    assert wait_for(default_loaded)


def test_yang_library_reload_feature_disabled(yang_library):
    assert default_loaded()
    yang_library("dummy", "ether", "fast")
    assert wait_for(lambda: features(hello(), "testing") == ["dummy"])


def test_yang_library_reload_feature_enabled(yang_library):
    yang_library(*(DEFAULT_FEATURES + ["magic"]))
    assert wait_for(lambda: features(hello(), "testing") == ["dummy", "magic", "test-time"])


def test_yang_library_reload_model_left_out(yang_library):
    yang_library("-x", "testing-2", *DEFAULT_FEATURES)
    assert wait_for(lambda: module(hello(), "testing-2") is None)
    assert module(hello(), "testing") is not None


def test_yang_library_reload_session(yang_library):
    """A session handles each message with the models current when it arrives"""
    apteryx.set("/test/settings/testtime/days", "1")
    m = connect()
    select = '<test><settings/></test>'
    assert "testtime" in m.get(filter=('subtree', select)).data_xml
    yang_library("dummy", "ether", "fast")
    assert wait_for(lambda: features(hello(), "testing") == ["dummy"])
    assert "testtime" not in m.get(filter=('subtree', select)).data_xml
    m.close_session()
    apteryx.prune("/test/settings/testtime")


def test_yang_library_removed_keeps_models(yang_library):
    apteryx.prune("/yang-library")
    time.sleep(1)
    assert default_loaded()


class PrivateNetconf:
    """apteryx-netconf, with its own apteryxd (so with its own YANG library),
    on its own unix socket."""

    def __init__(self, *args):
        self.dir = tempfile.mkdtemp(prefix="nc-yl-")
        self.sock = os.path.join(self.dir, "nc.sock")
        self.env = dict(os.environ, APTERYX_PATH=self.dir)
        subprocess.run([APTERYXD, "-b", "-p", os.path.join(self.dir, "apteryxd.pid")], env=self.env, check=True)
        assert wait_for(lambda: os.path.exists(os.path.join(self.dir, "apteryxd.pid")))
        subprocess.run([NETCONF, "-b", "-m", MODELS, "--unix", self.sock, "-p", os.path.join(self.dir, "nc.pid")] + list(args),
                       env=self.env, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        assert wait_for(lambda: os.path.exists(self.sock))

    def get(self, path):
        return subprocess.run([APTERYX, "-g", path], env=self.env, capture_output=True, text=True).stdout.strip()

    def hello(self):
        return hello(self.sock)

    def stop(self):
        for name in ["nc.pid", "apteryxd.pid"]:
            pidfile = os.path.join(self.dir, name)
            try:
                with open(pidfile) as f:
                    pid = int(f.read())
                os.kill(pid, signal.SIGTERM)
                wait_for(lambda: not os.path.exists("/proc/%d" % pid) or open("/proc/%d/stat" % pid).read().split()[2] == "Z")
            except (OSError, ValueError):
                pass
        shutil.rmtree(self.dir, ignore_errors=True)


@pytest.fixture
def private_netconf():
    servers = []

    def start(*args):
        servers.append(PrivateNetconf(*args))
        return servers[-1]
    yield start
    for server in servers:
        server.stop()


def test_yang_library_start_without(private_netconf):
    nc = private_netconf()
    # No YANG library: no models
    assert module(nc.hello(), "testing") is None
    # The YANG library written: the models it lists, with their features
    write_yang_library(*DEFAULT_FEATURES, env=nc.env)
    assert wait_for(lambda: features(nc.hello(), "testing") == ["dummy", "test-time"])
    assert module(nc.hello(), "testing-2") is not None


def test_yang_library_all_models(private_netconf):
    nc = private_netconf("--all-models")
    # Every model with every feature, with no YANG library (and none written)
    assert "magic" in features(nc.hello(), "testing")
    assert "test-time" in features(nc.hello(), "testing")
    assert nc.get("/yang-library/content-id") in ("", "Not found")
    # What the YANG library lists makes no difference
    write_yang_library("dummy", env=nc.env)
    time.sleep(1)
    assert "magic" in features(nc.hello(), "testing")
    assert "test-time" in features(nc.hello(), "testing")
