"""程序入口：GUI / root helper / 认证服务 / 命令行切换。"""
from __future__ import annotations

import sys


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv if argv is None else argv)
    if len(argv) > 1 and argv[1] == "--helper":
        from .helper import helper_main

        return helper_main(argv[2:])
    if len(argv) > 1 and argv[1] == "--service":
        from .ops import service_main

        return service_main()
    if len(argv) > 1 and argv[1] == "--netctl":
        from .cli import netctl_main

        return netctl_main(argv[2:])
    from .gui import gui_main

    return gui_main(argv)


if __name__ == "__main__":
    sys.exit(main())
