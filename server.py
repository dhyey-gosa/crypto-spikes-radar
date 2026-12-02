"""Host entry point kept at the repo root for services started with `python server.py`.
The real code is radar/server.py."""
import os
import runpy
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "radar"))
runpy.run_path(os.path.join(os.path.dirname(os.path.abspath(__file__)), "radar", "server.py"), run_name="__main__")
