"""把 swarm-core-python 根加入 sys.path，使 `from env.xxx import` 可解析。"""
import os
import sys

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)
