import os
import sys
import json
from PySide6 import QtCore, QtWidgets
from qfluentwidgets import EditableComboBox, PrimaryPushButton, BodyLabel, ProgressBar, LineEdit

# 【保持不变】强行把同目录（bin文件夹）加入 sys.path
current_dir = os.path.dirname(os.path.abspath(__file__))
if current_dir not in sys.path:
    sys.path.insert(0, current_dir)

try:
    import downloader
except ImportError:
    downloader = None

BasePlugin = sys.modules['__main__'].BasePlugin

class Plugin(BasePlugin):
    # 需要传两个参数：真实版本号、实例名
    download_requested = QtCore.Signal(str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.plugin_name = "版本列表"
        
        # 【修正】：在原有的基础上再套一层 dirname，使 base_dir 向上移动一级
        # 原逻辑：向上3级 -> 新逻辑：向上4级
        self.base_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
        
        # 这些路径会自动基于新的 base_dir 生成
        self.json_path = os.path.join(self.base_dir, "version_manifest.json")
        self.mc_dir = os.path.join(self.base_dir, ".minecraft")
        
        self.dl_thread = None

        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self.load_json)

        self.download_requested.connect(self.execute_download)

    def create_ui(self) -> QtWidgets.QWidget:
        container = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(container)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignTop)

        # 第一行：下拉框和按钮
        h_layout = QtWidgets.QHBoxLayout()
        self.combo = EditableComboBox(container)
        self.combo.setFixedWidth(400)
        self.combo.setPlaceholderText("加载中...")
        h_layout.addWidget(self.combo)

        self.button = PrimaryPushButton("下载", container)
        self.button.setFixedWidth(130)
        h_layout.addWidget(self.button)

        layout.addLayout(h_layout)

        # 第二行：自定义实例名称输入框
        self.name_input = LineEdit(container)
        self.name_input.setFixedWidth(540)
        self.name_input.setPlaceholderText("自定义实例名称 (留空则使用默认版本号)")
        layout.addWidget(self.name_input)

        # 第三行：状态文字
        self.status_label = BodyLabel("加载中...", container)
        self.status_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight)
        layout.addWidget(self.status_label)

        # 第四行：进度条
        self.progress_bar = ProgressBar(container)
        self.progress_bar.setFixedWidth(540) # 宽度等于下拉框+按钮
        self.progress_bar.setValue(0)
        self.progress_bar.hide() # 初始隐藏，下载时再显示
        layout.addWidget(self.progress_bar)

        # 绑定信号
        self.test()
        self.timer.start(1000)
        return container

    def test(self) -> None:
        @QtCore.Slot()
        def test_slot() -> None:
            self.on_button_click()
        self.button.clicked.connect(test_slot)

    def load_json(self):
        # 保持逻辑不变
        if not os.path.exists(self.json_path):
            return
        try:
            with open(self.json_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            versions = data.get("versions", [])
            if versions:
                self.combo.clear()
                self.combo.addItems([v["id"] for v in versions])
                self.combo.setCurrentIndex(0)
                self.combo.setPlaceholderText("请选择版本")
                self.status_label.setText("列表加载完成")
                self.timer.stop()
        except Exception:
            pass

    def on_button_click(self):
        version = self.combo.currentText()
        custom_name = self.name_input.text().strip()
        
        if not version or "加载" in version or "请选择" in version:
            self.status_label.setText("请先选择一个有效版本")
            return
        if self.dl_thread is not None and self.dl_thread.isRunning():
            self.status_label.setText("正在下载中，请勿重复点击！")
            return

        instance_name = custom_name if custom_name else version
        
        self.status_label.setText(f"准备下载: {version}")
        self.download_requested.emit(version, instance_name)

    def execute_download(self, real_version: str, instance_name: str):
        if downloader:
            self.status_label.setText(f"正在获取文件列表...")
            self.button.setText("正在下载...")
            self.button.setEnabled(False)
            self.combo.setEnabled(False)
            self.name_input.setEnabled(False)
            
            self.progress_bar.show()
            self.progress_bar.setValue(0)
            
            # 传递更新后的 base_dir
            self.dl_thread = downloader.DownloadThread(real_version, instance_name, self.base_dir, self.mc_dir)
            self.dl_thread.finished_signal.connect(self.on_finished)
            self.dl_thread.progress_signal.connect(self.update_progress)
            self.dl_thread.start()
        else:
            self.status_label.setText(f"未找到 downloader.py")

    def update_progress(self, current: int, total: int):
        self.progress_bar.setMaximum(total)
        self.progress_bar.setValue(current)
        self.status_label.setText(f"下载中: {current} / {total}")

    def on_finished(self, success: bool, msg: str):
        self.button.setEnabled(True)
        self.combo.setEnabled(True)
        self.name_input.setEnabled(True)
        
        if success:
            self.status_label.setText(f"🎉 {msg}")
            self.button.setText("下载完成")
            self.progress_bar.setValue(self.progress_bar.maximum())
            QtCore.QTimer.singleShot(3000, lambda: self.button.setText("下载"))
        else:
            self.status_label.setText(f"❌ 下载失败: {msg}")
            self.button.setText("下载")
        
        if self.dl_thread:
            self.dl_thread.deleteLater()
            self.dl_thread = None