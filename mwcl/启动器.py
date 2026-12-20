import os
import sys
import subprocess
import tkinter as tk
import time

def show_splash_and_launch():
    # 获取当前 EXE（或源码）所在的真实目录
    if getattr(sys, 'frozen', False):
        current_dir = os.path.dirname(sys.executable)
    else:
        current_dir = os.path.dirname(os.path.abspath(__file__))

    python_exe = os.path.join(current_dir, "python312", "pythonw.exe")
    main_script = os.path.join(current_dir, "MWCL.pyw")
    splash_img = os.path.join(current_dir, "png", "icon.png")
    ready_flag = os.path.join(current_dir, ".launcher_ready")

    # 检查核心文件是否存在
    if not os.path.exists(python_exe) or not os.path.exists(main_script):
        import ctypes
        ctypes.windll.user32.MessageBoxW(
            0, 
            "核心文件缺失！\n请确保 python 文件夹和 MWCL.pyw 存在。", 
            "启动失败", 16
        )
        return

    # 清理可能残留的旧标记文件
    if os.path.exists(ready_flag):
        try:
            os.remove(ready_flag)
        except:
            pass

    # 创建 Tkinter 加载窗口
    root = tk.Tk()
    root.overrideredirect(True) # 无边框
    
    # 设置窗口在屏幕正中间
    window_width, window_height = 256, 256
    screen_width = root.winfo_screenwidth()
    screen_height = root.winfo_screenheight()
    x = (screen_width - window_width) // 2
    y = (screen_height - window_height) // 2
    root.geometry(f"{window_width}x{window_height}+{x}+{y}")

    # 尝试加载图片，如果没找到图片就显示纯色和文字
    try:
        img = tk.PhotoImage(file=splash_img)
        bg_label = tk.Label(root, image=img, bg="#1e1e2e")
        bg_label.pack(fill="both", expand=True)
    except Exception:
        root.configure(bg="#1e1e2e")
        tk.Label(
            root, 
            text="正在加载启动器...\n请稍候", 
            fg="white", bg="#1e1e2e", font=("微软雅黑", 14)
        ).pack(expand=True)

    # 异步启动主程序
    subprocess.Popen([python_exe, main_script], cwd=current_dir)

    # 轮询检测：主程序是否已加载完毕
    start_time = time.time()
    
    def check_ready():
        nonlocal start_time
        # 如果主程序生成了 ready 文件，说明加载完毕
        if os.path.exists(ready_flag):
            try:
                os.remove(ready_flag) # 删掉标记
            except:
                pass
            root.destroy() # 关闭加载窗口
            return
        
        # 超时保护：如果超过 15 秒，强制关闭加载窗口
        if time.time() - start_time > 15:
            root.destroy()
            return

        # 没准备好，100毫秒后再检查一次
        root.after(100, check_ready)

    root.after(100, check_ready)
    root.mainloop()

if __name__ == "__main__":
    show_splash_and_launch()
