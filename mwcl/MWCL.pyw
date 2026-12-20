import sys
import os
import importlib.util
import ctypes
import traceback
import subprocess
from VERSION.VERSION import NAME_BIG
from PySide6.QtWidgets import QApplication, QWidget, QVBoxLayout
from PySide6.QtCore import Qt
from PySide6.QtGui import QCursor, QPixmap, QIcon
from qfluentwidgets import (
    NavigationItemPosition, FluentIcon, 
    setTheme, Theme, CardWidget, TitleLabel, BodyLabel, 
    InfoBar, InfoBarPosition, MSFluentWindow
)

script_path = os.path.join(os.path.dirname(__file__), "xiazai.py")
subprocess.Popen([sys.executable, script_path])

# ==========================================
# 插件基类
# ==========================================
class BasePlugin(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.plugin_name = "未命名插件"
        # 基类本身不需要设置 objectName，因为通常返回的是 create_ui 里的 widget

    def create_ui(self) -> QWidget:
        raise NotImplementedError


# ==========================================
# 主窗口
# ==========================================
class MainWindow(MSFluentWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(NAME_BIG)
        self.resize(1100, 800)

        setTheme(Theme.DARK) 

        # 设置自定义光标
        if getattr(sys, 'frozen', False):
            base_dir = os.path.dirname(sys.executable)
        else:
            base_dir = os.path.dirname(os.path.abspath(__file__))
            
        cursor_path = os.path.join(base_dir, "png", "cursor.png")
        if os.path.exists(cursor_path):
            pixmap = QPixmap(cursor_path)
            pixmap = pixmap.scaled(32, 32, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            self.custom_cursor = QCursor(pixmap, 0, 0)
            QApplication.setOverrideCursor(self.custom_cursor)

        self._load_plugins()

    def _load_plugins(self):
        if getattr(sys, 'frozen', False):
            base_dir = os.path.dirname(sys.executable)
        else:
            base_dir = os.path.dirname(os.path.abspath(__file__))
            
        plugin_dir = os.path.join(base_dir, "custom_nodes")
        
        if not os.path.isdir(plugin_dir):
            try:
                os.makedirs(plugin_dir, exist_ok=True)
                with open(os.path.join(plugin_dir, "README.txt"), "w", encoding="utf-8") as f:
                    f.write("MWCL 插件目录\n\n")
                    f.write("0. 插件最终解释权为插件作者所有，本程序不做任何安全保证\n")
                    f.write("1. 在此处创建文件夹（例如 my_plugin）\n")
                    f.write("2. 文件夹内放入 main.py 或 main.pyc\n")
                    f.write("3. 如果文件夹内包含 icon.png 或 icon.ico，将自动作为导航栏图标\n")
                    f.write("4. 插件最终解释权为插件作者所有，本程序不做任何安全保证\n")
            except Exception as e:
                print(f"创建插件目录失败: {e}")

        plugins_loaded = False
        folders = sorted(os.listdir(plugin_dir))
        
        for folder in folders:
            plugin_folder = os.path.join(plugin_dir, folder)
            if not os.path.isdir(plugin_folder):
                continue
                
            py_path = os.path.join(plugin_folder, "main.py")
            pyc_path = os.path.join(plugin_folder, "main.pyc")
            
            target_path = None
            if os.path.isfile(py_path):
                target_path = py_path
            elif os.path.isfile(pyc_path):
                target_path = pyc_path
            else:
                continue

            try:
                spec = importlib.util.spec_from_file_location(folder, target_path)
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                
                if hasattr(module, "Plugin"):
                    plugin_instance = module.Plugin()
                    if isinstance(plugin_instance, BasePlugin):
                        self._add_plugin_to_ui(plugin_instance, plugin_folder)
                        plugins_loaded = True
            except Exception as e:
                print(f"加载插件 {folder} 失败！")
                traceback.print_exc() 
                InfoBar.error(
                    title="插件加载失败", 
                    content=f"{folder} 存在错误，请查看控制台", 
                    position=InfoBarPosition.BOTTOM_RIGHT, parent=self
                )

        if not plugins_loaded:
            self._add_welcome_page()

    def _add_plugin_to_ui(self, plugin: BasePlugin, plugin_folder: str):
        widget = plugin.create_ui()
        

        if not widget.objectName():
            widget.setObjectName(plugin.plugin_name)

        # 将插件的界面挂载到堆叠容器中
        self.stackedWidget.addWidget(widget)
        
        # 自动读取当前插件文件夹下的图标
        icon_obj = FluentIcon.APPLICATION 
        png_path = os.path.join(plugin_folder, "icon.png")
        ico_path = os.path.join(plugin_folder, "icon.ico")
        
        if os.path.exists(png_path):
            icon_obj = QIcon(png_path)
        elif os.path.exists(ico_path):
            icon_obj = QIcon(ico_path)

        # 将界面和图标注册到导航栏
        self.addSubInterface(
            interface=widget,
            icon=icon_obj,
            text=plugin.plugin_name,
            position=NavigationItemPosition.TOP
        )
        
        if self.stackedWidget.count() == 1:
            self.stackedWidget.setCurrentWidget(widget)

    def _add_welcome_page(self):
        container = QWidget()
        #欢迎页面也必须有 objectName
        container.setObjectName("WelcomePage") 
        
        layout = QVBoxLayout(container)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        
        card = CardWidget(container)
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(40, 40, 40, 40)
        card_layout.setSpacing(15)
        
        card_layout.addWidget(TitleLabel("欢迎使用 MWCL", card))
        card_layout.addWidget(BodyLabel("插件目录已自动创建完毕。", card))
        card_layout.addWidget(BodyLabel("请将编写好的插件放入 custom_nodes 文件夹中，然后重启启动器。", card))
        
        layout.addWidget(card)
        self.stackedWidget.addWidget(container)
        
        self.addSubInterface(
            interface=container,
            icon=FluentIcon.INFO,
            text="欢迎页面",
            position=NavigationItemPosition.TOP
        )
        self.stackedWidget.setCurrentWidget(container)


# ==========================================
# 程序入口
# ==========================================
if __name__ == "__main__":
    if sys.platform == "win32":
        appid = NAME_BIG
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(appid)
        except Exception:
            pass

    app = QApplication(sys.argv)
    
    if getattr(sys, 'frozen', False):
        base_dir = os.path.dirname(sys.executable)
    else:
        base_dir = os.path.dirname(os.path.abspath(__file__))
        
    icon_path = os.path.join(base_dir, "png", "icon.png")
    if os.path.exists(icon_path):
        app.setWindowIcon(QIcon(icon_path))

    window = MainWindow()
    window.show()

    flag_path = os.path.join(base_dir, ".launcher_ready")
    try:
        with open(flag_path, "w") as f:
            f.write("ready")
    except Exception:
        pass

    sys.exit(app.exec())
