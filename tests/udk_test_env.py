"""Keep the per-user consent key and config inside a temporary folder during tests."""

import atexit
import os
import shutil
import tempfile

if "UDK_TEST_HOME" not in os.environ:
    folder = tempfile.mkdtemp(prefix="udk-home-")
    atexit.register(shutil.rmtree, folder, True)
    os.environ["UDK_TEST_HOME"] = folder
    os.environ["UDK_HOME"] = folder
    # Most tests send partial payloads on purpose; the diagnostics tests turn this back on.
    os.environ["UDK_DIAGNOSTICS"] = "off"
