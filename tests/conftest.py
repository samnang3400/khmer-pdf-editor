import os
import tempfile


def pytest_configure(config):
    # built font decoders are cached on disk: keep the tests' copies out of the user's cache
    os.environ.setdefault("KHMERPDF_CACHE", tempfile.mkdtemp(prefix="khmerpdf-test-cache-"))
    # pages are read by helper processes (khmerpdf/helpers.py): wait for them, so a page is read by
    # the time render() returns, as before (tests/test_helpers.py covers not waiting)
    os.environ.setdefault("KHMERPDF_PAGE_WAIT", "60")
