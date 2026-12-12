import os
import sys
import json
import traceback
import threading

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QFileDialog, QPlainTextEdit,
    QApplication, QSlider,
)
from PySide6.QtCore import Qt, Signal

from qfluentwidgets import (
    CardWidget, TitleLabel, SubtitleLabel, BodyLabel,
    EditableComboBox, PrimaryPushButton, PushButton,
    InfoBar, InfoBarPosition,
)

from launching import launch_sync, LaunchError, format_log
BasePlugin = sys.modules['__main__'].BasePlugin


# ==========================================
# 路径推导（相对，不写绝对路径）
# ==========================================
def _find_base_dir(start_dir, marker=".minecraft", max_depth=10):
    cur = start_dir
    for _ in range(max_depth):
        if os.path.isdir(os.path.join(cur, marker)):
            return cur
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    raise RuntimeError(f"向上查找 {marker} 失败，起点: {start_dir}")


ROOT_DIR          = _find_base_dir(_THIS_DIR)
BASE_DIR          = os.path.dirname(ROOT_DIR)
MC_DIR            = os.path.join(ROOT_DIR, ".minecraft")
VERSIONS_DIR      = os.path.join(MC_DIR, "versions")
CONFIG_DIR        = os.path.join(ROOT_DIR, "config")
JAVA_CFG_PATH     = os.path.join(CONFIG_DIR, "java_config.json")
LAUNCHER_CFG_PATH = os.path.join(CONFIG_DIR, "launcher_config.json")
MAX_USERNAME_HISTORY = 10
DEFAULT_MEMORY_GB    = 4
MIN_MEMORY_GB        = 1
MAX_MEMORY_GB        = 32


# ==========================================
# java_config.json
# ==========================================
def _read_java_config() -> dict:
    if not os.path.isfile(JAVA_CFG_PATH):
        return {}
    try:
        with open(JAVA_CFG_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): v for k, v in data.items() if isinstance(v, str) and v.strip()}


def _write_java_config(cfg: dict):
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        with open(JAVA_CFG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    except OSError as e:
        raise RuntimeError(f"写入 java_config.json 失败: {e}")


# launcher_config.json（昵称历史 + 内存）
def _read_launcher_config() -> dict:
    default = {
        "last_username": "",
        "username_history": [],
        "max_memory_gb": DEFAULT_MEMORY_GB,
    }
    if not os.path.isfile(LAUNCHER_CFG_PATH):
        return default
    try:
        with open(LAUNCHER_CFG_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return default
    if not isinstance(data, dict):
        return default

    history = data.get("username_history", [])
    if not isinstance(history, list):
        history = []
    history = [u.strip() for u in history if isinstance(u, str) and u.strip()]

    last = data.get("last_username", "")
    if not isinstance(last, str):
        last = ""

    mem = data.get("max_memory_gb", DEFAULT_MEMORY_GB)
    if isinstance(mem, bool) or not isinstance(mem, int):
        mem = DEFAULT_MEMORY_GB
    mem = max(MIN_MEMORY_GB, min(MAX_MEMORY_GB, mem))

    return {
        "last_username": last.strip(),
        "username_history": history,
        "max_memory_gb": mem,
    }


def _write_launcher_config(cfg: dict):
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        with open(LAUNCHER_CFG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    except OSError as e:
        raise RuntimeError(f"写入 launcher_config.json 失败: {e}")


def _remember_username(username: str):
    if not username:
        return
    username = username.strip()
    if not username:
        return
    cfg = _read_launcher_config()
    history = [u for u in cfg["username_history"] if u != username]
    history.insert(0, username)
    history = history[:MAX_USERNAME_HISTORY]
    cfg["last_username"] = username
    cfg["username_history"] = history
    _write_launcher_config(cfg)


def _remember_memory(max_memory_gb: int):
    if isinstance(max_memory_gb, bool) or not isinstance(max_memory_gb, int):
        return
    max_memory_gb = max(MIN_MEMORY_GB, min(MAX_MEMORY_GB, max_memory_gb))
    cfg = _read_launcher_config()
    cfg["max_memory_gb"] = max_memory_gb
    _write_launcher_config(cfg)


# 版本扫描
def _scan_versions() -> list:
    if not os.path.isdir(VERSIONS_DIR):
        return []
    out = []
    for name in sorted(os.listdir(VERSIONS_DIR)):
        full = os.path.join(VERSIONS_DIR, name)
        if not os.path.isdir(full):
            continue
        if os.path.isfile(os.path.join(full, f"{name}.json")):
            out.append(name)
    return out


def _read_major_version(instance_name: str):
    ver_json = os.path.join(VERSIONS_DIR, instance_name, f"{instance_name}.json")
    if not os.path.isfile(ver_json):
        return None
    try:
        with open(ver_json, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return None
    jv = data.get("javaVersion")
    if isinstance(jv, dict):
        mv = jv.get("majorVersion")
        if isinstance(mv, int):
            return mv
        if isinstance(mv, str) and mv.strip().isdigit():
            return int(mv.strip())
    return None


# 插件
class Plugin(BasePlugin):
    _mc_output_signal = Signal(str)
    _status_signal    = Signal(str)

    def __init__(self):
        super().__init__()
        self.plugin_name  = "启动游戏"
        self.setObjectName(self.plugin_name)
        self._widget      = None
        self._combo       = None
        self._user        = None
        self._mem_slider  = None
        self._mem_label   = None
        self._btn         = None
        self._refresh_btn = None
        self._status      = None
        self._log_box     = None
        self._launching   = False

        self._saved_memory_gb = _read_launcher_config()["max_memory_gb"]

        self._mc_output_signal.connect(self._append_mc_line)
        self._status_signal.connect(self._set_status)

    def create_ui(self) -> QWidget:
        if self._widget is not None:
            return self._widget

        container = QWidget()
        root_layout = QVBoxLayout(container)
        root_layout.setContentsMargins(24, 24, 24, 24)
        root_layout.setSpacing(16)

        # ---- 主卡片 ----
        card = CardWidget(container)
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(28, 24, 28, 24)
        card_layout.setSpacing(12)

        card_layout.addWidget(TitleLabel("启动 Minecraft", card))
        card_layout.addWidget(BodyLabel("选择实例、填写离线用户名、调节内存，然后点击启动。", card))

        # 实例行
        row1 = QHBoxLayout()
        row1.setSpacing(12)
        lbl1 = BodyLabel("实例：", card)
        lbl1.setFixedWidth(80)
        self._combo = EditableComboBox(card)
        self._combo.setMinimumWidth(280)
        self._refresh_combo()
        self._refresh_btn = PushButton("刷新", card)
        self._refresh_btn.setFixedWidth(100)
        row1.addWidget(lbl1)
        row1.addWidget(self._combo)
        row1.addWidget(self._refresh_btn)
        row1.addStretch(1)
        card_layout.addLayout(row1)

        # 用户名行（EditableComboBox：历史 + 可输入新名）
        row2 = QHBoxLayout()
        row2.setSpacing(12)
        lbl2 = BodyLabel("用户名：", card)
        lbl2.setFixedWidth(80)
        self._user = EditableComboBox(card)
        self._user.setMinimumWidth(280)
        self._load_username_history()
        row2.addWidget(lbl2)
        row2.addWidget(self._user)
        row2.addStretch(1)
        card_layout.addLayout(row2)

        # 内存滑杆行
        row_mem = QHBoxLayout()
        row_mem.setSpacing(12)
        lbl_mem = BodyLabel("内存：", card)
        lbl_mem.setFixedWidth(80)

        self._mem_slider = QSlider(Qt.Orientation.Horizontal, card)
        self._mem_slider.setMinimum(MIN_MEMORY_GB)
        self._mem_slider.setMaximum(MAX_MEMORY_GB)
        self._mem_slider.setSingleStep(1)
        self._mem_slider.setPageStep(2)
        self._mem_slider.setTickPosition(QSlider.TickPosition.TicksBelow)
        self._mem_slider.setTickInterval(4)
        self._mem_slider.setMinimumWidth(280)
        self._mem_slider.setValue(self._saved_memory_gb)

        self._mem_label = BodyLabel(f"{self._saved_memory_gb} GB", card)
        self._mem_label.setFixedWidth(80)

        self._mem_slider.valueChanged.connect(
            lambda v: self._mem_label.setText(f"{v} GB")
        )

        row_mem.addWidget(lbl_mem)
        row_mem.addWidget(self._mem_slider)
        row_mem.addWidget(self._mem_label)
        row_mem.addStretch(1)
        card_layout.addLayout(row_mem)

        # 启动按钮
        row3 = QHBoxLayout()
        self._btn = PrimaryPushButton("启动游戏", card)
        self._btn.setMinimumWidth(160)
        row3.addWidget(self._btn)
        row3.addStretch(1)
        card_layout.addLayout(row3)

        # 状态
        self._status = BodyLabel("状态：就绪", card)
        self._status.setWordWrap(True)
        card_layout.addWidget(self._status)

        root_layout.addWidget(card)

        # ---- 日志区 ----
        root_layout.addWidget(SubtitleLabel("启动日志", container))
        self._log_box = QPlainTextEdit(container)
        self._log_box.setReadOnly(True)
        self._log_box.setMinimumHeight(180)
        self._log_box.setPlaceholderText("启动日志会显示在这里……")
        self._log_box.setMaximumBlockCount(5000)
        root_layout.addWidget(self._log_box)
        root_layout.addStretch(1)

        # 信号槽（lambda 防不触发）
        self._btn.clicked.connect(lambda checked=False: self._on_launch())
        self._refresh_btn.clicked.connect(lambda checked=False: self._on_refresh())

        self._widget = container
        return container

    # ---------- 实例 & 用户名 ----------
    def _refresh_combo(self):
        if self._combo is None:
            return
        cur = self._combo.currentText().strip()
        self._combo.clear()
        versions = _scan_versions()
        for v in versions:
            self._combo.addItem(v)
        if cur and cur in versions:
            self._combo.setCurrentText(cur)
        elif versions:
            self._combo.setCurrentIndex(0)

    def _load_username_history(self):
        if self._user is None:
            return
        cfg = _read_launcher_config()
        self._user.clear()
        for u in cfg["username_history"]:
            self._user.addItem(u)

        last = cfg["last_username"]
        if last:
            self._user.setCurrentText(last)
        elif cfg["username_history"]:
            self._user.setCurrentText(cfg["username_history"][0])
        else:
            self._user.setCurrentText("Player")

    def _on_refresh(self):
        self._refresh_combo()
        self._log(f"已刷新实例列表，共 {self._combo.count()} 个")

    # ---------- 日志 & 状态 ----------
    def _log(self, text: str, level: str = "信息"):
        if self._log_box is not None:
            self._log_box.appendPlainText(format_log(level, text))

    def _append_mc_line(self, line: str):
        if self._log_box is not None:
            self._log_box.appendPlainText(line)

    def _on_mc_output(self, line: str):
        self._mc_output_signal.emit(line)

    def _set_status(self, text: str):
        if self._status is not None:
            self._status.setText(f"状态：{text}")

    def _notify(self, title: str, content: str, ok: bool = True):
        parent = self._widget or self
        if ok:
            InfoBar.success(
                title=title, content=content,
                orient=Qt.Orientation.Horizontal, isClosable=True,
                position=InfoBarPosition.TOP_RIGHT, duration=2000,
                parent=parent,
            )
        else:
            InfoBar.error(
                title=title, content=content,
                orient=Qt.Orientation.Horizontal, isClosable=True,
                position=InfoBarPosition.TOP_RIGHT, duration=4000,
                parent=parent,
            )

    # ---------- 启动 ----------
    def _on_launch(self):
        if self._launching:
            self._notify("请稍候", "上一次启动还在处理中", ok=False)
            return
        self._launching = True
        self._btn.setEnabled(False)
        try:
            self._do_launch()
        except LaunchError as e:
            self._log(str(e), "错误")
            self._set_status(f"启动失败：{e}")
            self._notify("启动失败", str(e), ok=False)
        except Exception as e:
            self._log(str(e), "错误")
            self._log(traceback.format_exc(), "错误")
            self._set_status(f"异常：{e}")
            self._notify("异常", str(e), ok=False)
        finally:
            self._launching = False
            self._btn.setEnabled(True)

    def _do_launch(self):
        if self._combo is None or self._user is None or self._mem_slider is None:
            raise LaunchError("UI 尚未初始化")

        instance_name = self._combo.currentText().strip()
        if not instance_name:
            raise LaunchError("请先选择或输入实例名")

        username = self._user.currentText().strip()
        if not username:
            raise LaunchError("请填写离线用户名")

        max_memory_gb = int(self._mem_slider.value())

        ver_json = os.path.join(VERSIONS_DIR, instance_name, f"{instance_name}.json")
        if not os.path.isfile(ver_json):
            raise LaunchError(f"实例 '{instance_name}' 不存在（缺少 {instance_name}.json）")

        major = _read_major_version(instance_name)
        key = str(major) if major is not None else "default"

        self._log("-" * 48)
        self._log(f"实例: {instance_name}")
        self._log(f"用户名: {username}")
        self._log(f"内存: {max_memory_gb} GB")
        self._log(f"Java 需求 majorVersion: {major if major is not None else '未声明'}")
        self._log(f"java_config 键: {key}")

        # Java
        cfg = _read_java_config()
        java_path = cfg.get(key)

        if java_path and os.path.isfile(java_path):
            self._log(f"命中已保存 Java: {java_path}")
        else:
            prompt = (
                f"实例 '{instance_name}' 需要 Java {major}，请选择对应的 javaw.exe"
                if major is not None else
                f"实例 '{instance_name}' 未声明 Java 版本，请手动选择 javaw.exe"
            )
            self._log(prompt)
            self._set_status("等待选择 Java 路径……")
            QApplication.processEvents()

            selected, _ = QFileDialog.getOpenFileName(
                self._widget or self,
                "选择 Java 可执行文件",
                "",
                "Java 可执行文件 (java.exe javaw.exe);;所有文件 (*.*)",
            )
            if not selected:
                raise LaunchError("未选择 Java 路径，已取消启动")
            java_path = selected
            if not os.path.isfile(java_path):
                raise LaunchError(f"选择的 Java 不存在: {java_path}")

            cfg[key] = java_path
            _write_java_config(cfg)
            self._log(f"已保存 Java[{key}]: {java_path}")

        # 启动
        self._log(f"使用的 Java: {java_path}")
        self._set_status("正在启动……")
        QApplication.processEvents()

        result = launch_sync(
            java_path=java_path,
            username=username,
            instance_name=instance_name,
            max_memory=f"{max_memory_gb}G",
            on_output=self._on_mc_output,
        )

        pid = result.get("pid")
        process = result.get("process")
        self._log(f"启动成功，PID={pid}")
        self._log(f"game_jar: {result.get('game_jar', '')}")

        # 记住昵称 + 内存
        try:
            _remember_username(username)
            _remember_memory(max_memory_gb)
            self._load_username_history()
            self._log(f"已记住用户名: {username}")
            self._log(f"已记住内存: {max_memory_gb} GB")
        except Exception as e:
            self._log(f"保存配置失败: {e}", "警告")

        self._set_status(f"运行中（PID={pid}）")
        self._notify("启动成功", f"实例 {instance_name} 已启动（{max_memory_gb} GB）")

        # 等游戏退出
        if process is not None:
            threading.Thread(
                target=self._wait_exit, args=(process, pid), daemon=True,
            ).start()

    def _wait_exit(self, process, pid):
        code = process.wait()
        self._mc_output_signal.emit(format_log("信息", f"[启动器] 游戏已退出，PID={pid}，返回码={code}"))
        self._status_signal.emit(f"已退出（返回码 {code}）")