"""HiveEnv CLI：python -m env.cli blueprints/island.yaml

直接驱动 run_world，BroadcastSink 打印 IM 风格直播。跑通即 exit 0。
"""
from __future__ import annotations

import argparse
import asyncio
import sys

# Windows：避免 Proactor event loop 关闭时的清理 traceback 噪音
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

from .broadcast import BroadcastSink
from .engine import run_world


def main() -> None:
    ap = argparse.ArgumentParser(prog="hiveenv")
    ap.add_argument("blueprint", help="world.yaml 路径")
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--ticks", type=int, default=None)
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()

    sink = BroadcastSink(verbose=not args.quiet)
    summary = asyncio.run(
        run_world(args.blueprint, seed=args.seed, max_ticks=args.ticks, sink=sink))

    print(f"\n=== 结局：{summary.get('win_condition')} @tick {summary.get('tick')} ===")
    print(f"获救：{summary.get('winners', [])}")
    print(f"存活：{summary.get('alive', [])}")
    sys.exit(0)


if __name__ == "__main__":
    main()
