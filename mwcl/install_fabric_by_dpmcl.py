import os
import sys
from dpmcl import Config, Launcher

MC_VERSION = sys.argv[1] if len(sys.argv) > 1 else "1.21.1"
BASE_DIR = sys.argv[2] if len(sys.argv) > 2 else r"E:\mwcl"
LOADER_VERSION = sys.argv[3] if len(sys.argv) > 3 else None


def log(msg):
    print(f"[Fabric] {msg}")


def on_progress(event):
    log(f"{event.stage} - {event.status} ({event.current}/{event.total})")


def main():
    log(f"MC 版本:      {MC_VERSION}")
    log(f"base_dir:     {BASE_DIR}")
    log(f"Loader 版本:  {LOADER_VERSION or '自动获取最新'}")

    config_path = os.path.join(BASE_DIR, "launcher.json")
    config = Config(config_path, home=BASE_DIR)
    launcher = Launcher(config=config)

    result = launcher.install(
        MC_VERSION,
        loader="fabric",
        loader_ver=LOADER_VERSION,
        progress=on_progress,
    )

    log(f"版本名: {result.version_name}")
    log(f"状态:   {result.status}")

    if result.status == "OK":
        log("安装完成 ✅")
    else:
        log("安装失败 ❌")
        for issue in result.issues:
            log(f"  问题: {issue.code} @ {issue.stage}")
        sys.exit(1)


if __name__ == "__main__":
    main()
