import os
import sys
import re
import json
import asyncio
import platform
import shutil
import zipfile
import threading
import subprocess
import datetime
import MC_UUID
from launcher_core.command import get_minecraft_command


class LaunchError(Exception):
    pass


# ==========================================
# 路径推导
# ==========================================
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))


def _find_base_dir(start_dir, marker=".minecraft", max_depth=10):
    cur = start_dir
    for _ in range(max_depth):
        if os.path.isdir(os.path.join(cur, marker)):
            return cur
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    raise LaunchError(f"向上查找 {marker} 失败，起点: {start_dir}")


BASE_DIR      = _find_base_dir(SCRIPT_DIR)
MINECRAFT_DIR = os.path.join(BASE_DIR, ".minecraft")
VERSIONS_DIR  = os.path.join(MINECRAFT_DIR, "versions")

LAUNCHER_NAME    = "MWCL"
LAUNCHER_VERSION = "0.1.0"

MAIN_CLASS = "net.minecraft.client.main.Main"


# ==========================================
# 统一日志格式：[级别][YYYY-MM-DD-HH:MM]:内容
# ==========================================
def _now():
    return datetime.datetime.now().strftime('%Y-%m-%d-%H:%M')


def format_log(level, text):
    return '[%s][%s]:%s' % (level, _now(), text)


def log(level, text):
    print(format_log(level, text))


# ==========================================
# 校验工具
# ==========================================
_MEM_RE = re.compile(r"^\d+[MGmg]?$")


def _require_str(name, value):
    if not isinstance(value, str):
        raise LaunchError(f"{name} 必须是 str，实际 {type(value).__name__}: {value!r}")
    s = value.strip()
    if not s:
        raise LaunchError(f"{name} 不能为空")
    return s


def _require_file(name, path):
    p = _require_str(name, path)
    if not os.path.isfile(p):
        raise LaunchError(f"{name} 不存在: {p}")
    return p


def _opt_memory(name, value):
    if value is None:
        return None
    if isinstance(value, bool):
        raise LaunchError(f"{name} 不能是 bool: {value!r}")
    if isinstance(value, int):
        if value <= 0:
            raise LaunchError(f"{name} 必须是正整数: {value!r}")
        return f"{value}M"
    if isinstance(value, str):
        s = value.strip()
        if not _MEM_RE.match(s):
            raise LaunchError(f"{name} 格式非法（4096 / 4096M / 4G）: {value!r}")
        return s
    raise LaunchError(f"{name} 类型非法: {type(value).__name__}")


def _opt_str_list(name, value):
    if value is None:
        return []
    if isinstance(value, str):
        raise LaunchError(f"{name} 应为列表，不能是单个 str: {value!r}")
    if not isinstance(value, (list, tuple)):
        raise LaunchError(f"{name} 必须是 list/tuple: {type(value).__name__}")
    out = []
    for i, item in enumerate(value):
        if not isinstance(item, str) or not item.strip():
            raise LaunchError(f"{name}[{i}] 必须是非空 str: {item!r}")
        out.append(item)
    return out


def _opt_positive_int(name, value):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise LaunchError(f"{name} 必须是正整数或 None: {value!r}")
    if value <= 0:
        raise LaunchError(f"{name} 必须 > 0: {value!r}")
    return value


def _require_bool(name, value):
    if not isinstance(value, bool):
        raise LaunchError(f"{name} 必须是 bool: {type(value).__name__}")
    return value


# ==========================================
# 自动推导 game_jar
# ==========================================
def _resolve_game_jar(minecraft_dir, version):
    ver_dir  = os.path.join(minecraft_dir, "versions", version)
    ver_json = os.path.join(ver_dir, f"{version}.json")

    if os.path.isfile(ver_json):
        try:
            with open(ver_json, "r", encoding="utf-8") as f:
                jar_field = json.load(f).get("jar")
            if jar_field:
                cand = os.path.join(minecraft_dir, "versions", jar_field, f"{jar_field}.jar")
                if os.path.isfile(cand):
                    return cand
                cand = os.path.join(ver_dir, f"{jar_field}.jar")
                if os.path.isfile(cand):
                    return cand
                if jar_field.lower().endswith(".jar"):
                    cand = os.path.join(ver_dir, jar_field)
                    if os.path.isfile(cand):
                        return cand
        except (OSError, json.JSONDecodeError):
            pass

    default_jar = os.path.join(ver_dir, f"{version}.jar")
    if os.path.isfile(default_jar):
        return default_jar

    if os.path.isdir(ver_dir):
        jars = [f for f in os.listdir(ver_dir) if f.lower().endswith(".jar")]
        if len(jars) == 1:
            return os.path.join(ver_dir, jars[0])
        if len(jars) > 1:
            raise LaunchError(f"{ver_dir} 下多个 jar，无法自动选择: {jars}")

    raise LaunchError(f"找不到 game jar，检查 {ver_dir}")


# ==========================================
# 原生库(natives)检测与补挂  —— 修复 lwjgl.dll 找不到导致的崩溃
# ==========================================
def _natives_keys():
    """返回当前平台可接受的 natives classifier 键，按优先级排列。"""
    system = platform.system()
    machine = platform.machine().lower()
    arm = machine in ("aarch64", "arm64")
    if system == "Windows":
        if arm:
            return ("natives-windows-arm64", "natives-windows-x86", "natives-windows")
        return ("natives-windows", "natives-windows-x86")
    if system == "Linux":
        if arm:
            return ("natives-linux-arm64", "natives-linux-arm32", "natives-linux")
        return ("natives-linux",)
    if system == "Darwin":
        if arm:
            return ("natives-macos-arm64", "natives-macos")
        return ("natives-macos",)
    return ()


def _version_json_chain(minecraft_dir, version, max_depth=8):
    """沿 inheritsFrom / jar 向上收集版本 json（兼容 Forge / Fabric 等派生版本）。"""
    chain = []
    cur = version
    for _ in range(max_depth):
        path = os.path.join(minecraft_dir, "versions", cur, cur + ".json")
        if not os.path.isfile(path):
            break
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, json.JSONDecodeError):
            break
        chain.append(data)
        parent = data.get("inheritsFrom") or data.get("jar")
        if not parent or parent == cur:
            break
        cur = parent
    return chain


def _native_library_path(minecraft_dir, lib):
    """从 library 定义里解析出 natives jar 的期望落盘路径，非 natives 返回 None。"""
    if not isinstance(lib, dict):
        return None
    classifiers = ((lib.get("downloads") or {}).get("classifiers")) or {}
    key = next((k for k in _natives_keys() if k in classifiers), None)
    if key is None:
        return None
    info = classifiers[key] or {}
    name = str(lib.get("name", ""))
    rel = info.get("path")
    if not rel:
        url = info.get("url") or ""
        fname = url.rsplit("/", 1)[-1] if "/" in url else ""
        seg = name.split(":")
        if len(seg) >= 4 and fname:
            rel = "/".join([seg[0].replace(".", "/"), seg[1], seg[3], fname])
    if not rel:
        return None
    full = os.path.join(minecraft_dir, "libraries", *rel.split("/"))
    return key, os.path.normpath(full), name


def _classpath_parts(command):
    if "-cp" not in command:
        return None, None
    idx = command.index("-cp")
    if idx + 1 >= len(command):
        return None, None
    return idx, command[idx + 1].split(os.pathsep)


def _set_classpath(command, idx, parts):
    command[idx + 1] = os.pathsep.join(parts)
    return command


def _extract_native_jar(jar_path, dest_dir):
    """
    把 natives jar 里的动态库释放到 dest_dir。
    LWJGL2(MC <= 1.12)的 Sys.loadLibrary 只走 System.loadLibrary(java.library.path)，
    不会像 LWJGL3 那样从 classpath 的 jar 里自动加载，所以必须真解压。
    返回本次释放的文件数。
    """
    released = 0
    try:
        with zipfile.ZipFile(jar_path) as zf:
            for info in zf.infolist():
                name = info.filename.replace("\\", "/")
                if name.endswith("/") or name.startswith("__MACOSX/"):
                    continue
                if name.upper().startswith("META-INF/"):
                    continue
                if not name.lower().endswith((".dll", ".so", ".dylib", ".jnilib")):
                    continue
                target = os.path.normpath(os.path.join(dest_dir, *name.split("/")))
                dest_abs = os.path.abspath(dest_dir) + os.sep
                if not os.path.abspath(target).startswith(dest_abs):
                    continue                      # 防 zip slip
                os.makedirs(os.path.dirname(target), exist_ok=True)
                if os.path.isfile(target) and os.path.getsize(target) == info.file_size:
                    continue                      # 已释放过，复用
                with zf.open(info) as src_f, open(target, "wb") as dst_f:
                    dst_f.write(src_f.read())
                released += 1
    except zipfile.BadZipFile as e:
        log("错误", "[natives] 原生库 jar 已损坏, 需要重新下载: %s (%s)" % (jar_path, e))
    except OSError as e:
        log("错误", "[natives] 释放原生库失败: %s (%s)" % (jar_path, e))
    return released


def _sync_natives_dir(jar_paths, dest_dir):
    """
    把一组 natives jar 同步到 dest_dir，并保证 jar 换版后重解压。
    用 manifest 记录 jar 名 -> 文件字节数；集合变化就清空目录重来。
    返回 (是否可用, 本次释放文件数)。
    """
    manifest_path = os.path.join(dest_dir, ".natives_manifest.json")
    wanted = {}
    for p in jar_paths:
        try:
            wanted[os.path.basename(p)] = os.path.getsize(p)
        except OSError:
            pass

    cached = None
    if os.path.isfile(manifest_path):
        try:
            with open(manifest_path, "r", encoding="utf-8") as f:
                cached = json.load(f)
        except (OSError, ValueError):
            cached = None

    released = 0
    if cached != wanted:
        try:
            if os.path.isdir(dest_dir):
                shutil.rmtree(dest_dir, ignore_errors=True)
            os.makedirs(dest_dir, exist_ok=True)
        except OSError as e:
            log("错误", "[natives] 无法准备原生库目录: %s (%s)" % (dest_dir, e))
            return False, 0
        for p in jar_paths:
            if os.path.isfile(p):
                released += _extract_native_jar(p, dest_dir)
        try:
            with open(manifest_path, "w", encoding="utf-8") as f:
                json.dump(wanted, f, indent=0, sort_keys=True)
        except OSError:
            pass

    try:
        present = [f for f in os.listdir(dest_dir)
                   if f.lower().endswith((".dll", ".so", ".dylib", ".jnilib"))]
    except OSError:
        present = []
    return bool(present), released


def _prepare_natives(minecraft_dir, version, command, natives_dir=None, debug=False):
    """
    保证 LWJGL 等原生库可被 JVM 找到。
    1) 扫描版本 json(含继承链)声明的 natives 库；已下载但没进 classpath 的补进去
       (LWJGL3 能直接从 classpath 的 natives jar 里取 dll)
    2) 同时把 natives jar 解压到 versions/<实例>/natives 并注入 java.library.path
       (LWJGL2 只认 java.library.path，这是 1.12 及更早版本 no lwjgl64 的正解)
    3) 声明了却没下载到位的，收集为缺项清单并明确报错
    返回需要追加的 JVM 参数列表。
    """
    extra_jvm = []
    idx, parts = _classpath_parts(command)
    if parts is None:
        log("信息", "[natives] 未找到 -cp，跳过原生库检查")
        return extra_jvm

    cp_norm = {os.path.normcase(os.path.abspath(p)) for p in parts}
    expected, missing, appended = [], [], []

    for data in _version_json_chain(minecraft_dir, version):
        for lib in data.get("libraries", []):
            parsed = _native_library_path(minecraft_dir, lib)
            if parsed is None:
                continue
            key, path, name = parsed
            expected.append((key, path, name))
            if not os.path.isfile(path):
                missing.append(name)
                continue
            if os.path.normcase(os.path.abspath(path)) in cp_norm:
                continue
            parts.append(path)
            cp_norm.add(os.path.normcase(os.path.abspath(path)))
            appended.append(name)

    if appended:
        _set_classpath(command, idx, parts)
        log("信息", "[natives] 已补挂 %d 个未加入 classpath 的原生库: %s" % (len(appended), ", ".join(appended)))

    if missing:
        uniq = sorted(set(missing))
        log("警告", "[natives] 以下原生库在 libraries 目录中缺失: %s" % ", ".join(uniq))

    # 收集原生库搜索目录：手动目录优先，其次自动解压目录
    lib_paths = []
    if natives_dir:
        if not os.path.isdir(natives_dir):
            raise LaunchError("natives_dir 不存在: " + natives_dir)
        libs = [f for f in os.listdir(natives_dir)
                if f.lower().endswith((".dll", ".so", ".dylib", ".jnilib"))]
        if libs:
            lib_paths.append(os.path.realpath(natives_dir))
            log("信息", "[natives] 使用手动原生库目录: %s (%d 个文件)" % (lib_paths[-1], len(libs)))
        else:
            log("信息", "[natives] natives_dir 内没有 dll/so/dylib，注入无意义: " + natives_dir)

    jar_paths = [p for _k, p, _n in expected if os.path.isfile(p)]
    if jar_paths:
        auto_dir = os.path.join(minecraft_dir, "versions", version, "natives")
        usable, released = _sync_natives_dir(jar_paths, auto_dir)
        if usable:
            real = os.path.realpath(auto_dir)
            if real not in lib_paths:
                lib_paths.append(real)
            log("信息", "[natives] 原生库目录: %s (本次释放 %d 个文件, 来自 %d 个 natives jar)"
                  % (real, released, len(jar_paths)))

    if lib_paths:
        extra_jvm.append("-Djava.library.path=" + os.pathsep.join(lib_paths))
        extra_jvm.append("-Dorg.lwjgl.librarypath=" + lib_paths[0])

    # 关键门禁：classpath 里有 lwjgl 主体 jar，却没有任何原生库来源 -> 必然 UnsatisfiedLinkError
    basenames = [os.path.basename(p).lower() for p in parts]
    has_lwjgl = any(
        b.endswith(".jar") and b.startswith("lwjgl") and "natives" not in b
        for b in basenames
    )
    has_native_cp = any(
        b.endswith(".jar") and ("natives" in b or b.startswith("lwjgl-platform"))
        for b in basenames
    )
    if has_lwjgl and not has_native_cp and not lib_paths:
        detail = "；缺失: " + ", ".join(sorted(set(missing))) if missing else ""
        raise LaunchError(
            "检测到 classpath 中存在 LWJGL 主库，但没有任何原生库(natives)来源，"
            "启动后必然报 UnsatisfiedLinkError(LWJGL3: Failed to locate library: lwjgl.dll / "
            "LWJGL2: no lwjgl64 in java.library.path)%s。"
            "解决办法：在启动器里重新下载 libraries，确认 .minecraft/libraries 下存在 "
            "lwjgl-*-natives-windows.jar；或把已解压的 dll 目录通过 natives_dir 参数传给 launch()。" % detail
        )

    if debug:
        extra_jvm.extend(["-Dorg.lwjgl.util.Debug=true", "-Dorg.lwjgl.util.DebugLoader=true"])

    # 顺带报告 classpath 里根本不存在的 jar，便于定位 libraries 未下全
    gone = [p for p in parts if p.lower().endswith(".jar") and not os.path.isfile(p)]
    if gone:
        log("警告", "[classpath] %d 个 jar 不存在于磁盘, 如: %s"
              % (len(gone), "; ".join(gone[:5])))

    return extra_jvm


# ==========================================
# 版本隔离目录
# ==========================================
def _init_version_isolation(game_dir):
    try:
        os.makedirs(game_dir, exist_ok=True)
        for name in (
            "saves", "mods", "config", "logs", "resourcepacks", "shaderpacks",
            "crash-reports", "screenshots", "advancements", "stats", "datapacks",
        ):
            os.makedirs(os.path.join(game_dir, name), exist_ok=True)
    except OSError as e:
        raise LaunchError(f"创建 game_dir 结构失败: {game_dir}: {e}") from e


# ==========================================
# 命令后处理
# ==========================================
def _force_offline_args(command, username, uuid, game_dir):
    remove_keys = {
        "--username", "--uuid", "--accessToken", "--userType",
        "--clientId", "--xuid", "--gameDir", "--demo",
    }
    new_cmd, i = [], 0
    while i < len(command):
        if command[i] in remove_keys:
            i += 2
            continue
        new_cmd.append(command[i])
        i += 1
    new_cmd.extend([
        "--username",    username,
        "--uuid",        uuid,
        "--accessToken", "null",
        "--userType",    "legacy",
        "--clientId",    "null",
        "--xuid",        "null",
        "--gameDir",     game_dir,
    ])
    return new_cmd


def _apply_game_jar(command, game_jar):
    game_jar_norm = os.path.normcase(os.path.abspath(game_jar))

    if "-cp" in command:
        idx = command.index("-cp")
        if idx + 1 >= len(command):
            raise LaunchError("-cp 后没有 classpath 值")
        parts = command[idx + 1].split(os.pathsep)

        if any(os.path.normcase(os.path.abspath(p)) == game_jar_norm for p in parts):
            return command

        replaced = False
        for i, p in enumerate(parts):
            if p.lower().endswith(".jar") and "versions" in p.lower().replace("\\", "/"):
                parts[i] = game_jar
                replaced = True
                break
        if not replaced:
            parts.append(game_jar)

        command[idx + 1] = os.pathsep.join(parts)
        return command

    if "-jar" in command:
        idx = command.index("-jar")
        if idx + 1 >= len(command):
            raise LaunchError("-jar 后没有值")
        command[idx + 1] = game_jar
        return command

    raise LaunchError("命令里找不到 -cp 或 -jar，无法注入 game_jar")


def _deduplicate_classpath(command):
    """
    移除 classpath 中重复的 jar 路径，保留第一次出现的顺序。
    解决 Forge securejarhandler 遇到重复 key 抛 DuplicateKeyException 的问题。
    """
    if "-cp" not in command:
        return command
    idx = command.index("-cp")
    if idx + 1 >= len(command):
        return command

    parts = command[idx + 1].split(os.pathsep)
    seen = set()
    unique = []
    for p in parts:
        key = os.path.normcase(os.path.abspath(p))
        if key not in seen:
            seen.add(key)
            unique.append(p)

    dup_count = len(parts) - len(unique)
    if dup_count > 0:
        command[idx + 1] = os.pathsep.join(unique)
        log("信息", f"[classpath] 已移除 {dup_count} 个重复项")
    return command


def _apply_runtime_overrides(command, cfg):
    jvm_injected = []
    if cfg["min_memory"]:
        jvm_injected.append(f"-Xms{cfg['min_memory']}")
    if cfg["max_memory"]:
        jvm_injected.append(f"-Xmx{cfg['max_memory']}")
    jvm_injected.extend(cfg["jvm_args"])
    if jvm_injected:
        command = [command[0]] + jvm_injected + command[1:]

    remove_flag   = {"--fullscreen", "--demo"}
    remove_valued = {"--width", "--height"}
    filtered, i = [], 0
    while i < len(command):
        tok = command[i]
        if tok in remove_flag:
            i += 1
            continue
        if tok in remove_valued:
            i += 2
            continue
        filtered.append(tok)
        i += 1
    command = filtered

    if cfg["width"] is not None:
        command.extend(["--width", str(cfg["width"])])
    if cfg["height"] is not None:
        command.extend(["--height", str(cfg["height"])])
    if cfg["fullscreen"]:
        command.append("--fullscreen")
    if cfg["demo"]:
        command.append("--demo")
    if cfg["game_args"]:
        command.extend(cfg["game_args"])
    return command


def _pump_output(stream, on_output):
    """后台线程：逐行读取进程输出"""
    try:
        for line in iter(stream.readline, ""):
            if not line:
                break
            on_output(line.rstrip("\r\n"))
    except Exception:
        pass
    finally:
        try:
            stream.close()
        except Exception:
            pass


# ==========================================
# 主入口
# ==========================================
async def launch(
    java_path,
    username,
    instance_name,
    *,
    max_memory=None,
    min_memory=None,
    jvm_args=None,
    game_args=None,
    width=None,
    height=None,
    fullscreen=False,
    demo=False,
    natives_dir=None,
    lwjgl_debug=False,
    on_output=None,
) -> dict:
    java_path     = _require_file("java_path", java_path)
    username      = _require_str("username", username)
    instance_name = _require_str("instance_name", instance_name)

    version       = instance_name
    minecraft_dir = MINECRAFT_DIR
    game_dir      = os.path.join(VERSIONS_DIR, version)

    ver_json = os.path.join(game_dir, f"{version}.json")
    if not os.path.isfile(ver_json):
        raise LaunchError(f"版本 json 不存在: {ver_json}")

    game_jar = _resolve_game_jar(minecraft_dir, version)
    uuid     = MC_UUID.get_offline_uuid_no_hyphen(username)

    max_memory = _opt_memory("max_memory", max_memory)
    min_memory = _opt_memory("min_memory", min_memory)
    jvm_args   = _opt_str_list("jvm_args", jvm_args)
    game_args  = _opt_str_list("game_args", game_args)
    width      = _opt_positive_int("width", width)
    height     = _opt_positive_int("height", height)
    fullscreen = _require_bool("fullscreen", fullscreen)
    demo       = _require_bool("demo", demo)

    log("信息", f"实例:       {instance_name}")
    log("信息", f"用户名:     {username}")
    log("信息", f"UUID:       {uuid}")
    log("信息", f"java:       {java_path}")
    log("信息", f".minecraft  {minecraft_dir}")
    log("信息", f"gameDir:    {game_dir}")
    log("信息", f"game_jar:   {game_jar}")

    _init_version_isolation(game_dir)

    options = {
        "username":        username,
        "uuid":            uuid,
        "token":           "-",
        "user_type":       "legacy",
        "executablePath":  java_path,
        "gameDirectory":   game_dir,
        "launcherName":    LAUNCHER_NAME,
        "launcherVersion": LAUNCHER_VERSION,
        "demo_mode":       demo,
    }

    try:
        command = await get_minecraft_command(
            version=version,
            minecraft_directory=minecraft_dir,
            options=options,
        )
    except Exception as e:
        raise LaunchError(f"构建启动命令失败: {e}") from e

    command = _force_offline_args(command, username, uuid, game_dir)
    command = _apply_game_jar(command, game_jar)
    command = _deduplicate_classpath(command)          # ★ 去重
    native_jvm_args = _prepare_natives(
        minecraft_dir=minecraft_dir,
        version=version,
        command=command,
        natives_dir=natives_dir,
        debug=lwjgl_debug,
    )
    command = _apply_runtime_overrides(command, {
        "min_memory": min_memory,
        "max_memory": max_memory,
        "jvm_args":   list(jvm_args) + native_jvm_args,
        "game_args":  game_args,
        "width":      width,
        "height":     height,
        "fullscreen": fullscreen,
        "demo":       demo,
    })

    try:
        if on_output is not None:
            process = subprocess.Popen(
                command,
                cwd=game_dir,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
            )
            threading.Thread(
                target=_pump_output,
                args=(process.stdout, on_output),
                daemon=True,
            ).start()
        else:
            process = subprocess.Popen(command, cwd=game_dir)
    except OSError as e:
        raise LaunchError(f"启动 Java 进程失败: {e}") from e

    return {
        "pid":      process.pid,
        "command":  command,
        "username": username,
        "uuid":     uuid,
        "version":  version,
        "game_dir": game_dir,
        "game_jar": game_jar,
        "process":  process,
    }


def launch_sync(**kwargs) -> dict:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(launch(**kwargs))
    raise LaunchError(
        "当前线程已有运行中的事件循环，请改用 `await launch(...)`，"
        "或在子线程里调用 launch_sync(...)。"
    )