import os
import json
import subprocess
import requests
import shutil
import urllib3
from PySide6.QtCore import QThread, Signal

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

class DownloadThread(QThread):
    progress_signal = Signal(int, int)
    finished_signal = Signal(bool, str)

    def __init__(self, real_version, instance_name, base_dir, mc_dir):
        super().__init__()
        self.real_version = real_version       # 真实版本号（比如 26.4-snapshot-7）
        self.instance_name = instance_name     # 自定义实例名（比如 12345）
        self.base_dir = base_dir
        self.mc_dir = mc_dir
        
        # 寻找 aria2c
        if os.name == "nt":
            self.aria2_path = os.path.join(self.base_dir, "mwcl", "bin", "aria2c.exe")
        else:
            local_aria2 = os.path.join(self.base_dir, "bin", "aria2c")
            self.aria2_path = local_aria2 if os.path.exists(local_aria2) else (shutil.which("aria2c") or "aria2c")

        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "0.1.0"})

    def get_mirror_url(self, url):
        """镜像替换规则（包含所有域名）"""
        url = url.replace("launchermeta.mojang.com", "bmclapi2.bangbang93.com")
        url = url.replace("piston-meta.mojang.com", "bmclapi2.bangbang93.com")
        url = url.replace("piston-data.mojang.com", "bmclapi2.bangbang93.com") 
        url = url.replace("libraries.minecraft.net", "bmclapi2.bangbang93.com/maven")
        url = url.replace("resources.download.minecraft.net", "bmclapi2.bangbang93.com/assets")
        return url

    def run(self):
        try:
            if not os.path.exists(self.aria2_path) and os.name == "nt":
                self.finished_signal.emit(False, f"找不到下载引擎: {self.aria2_path}")
                return

            # 1. 下载版本清单
            manifest_path = os.path.join(self.base_dir, "version_manifest.json")
            if not os.path.exists(manifest_path):
                r = self.session.get("https://bmclapi2.bangbang93.com/mc/game/version_manifest.json", timeout=15, verify=False)
                r.raise_for_status()
                with open(manifest_path, "w", encoding="utf-8") as f:
                    f.write(r.text)

            with open(manifest_path, "r", encoding="utf-8") as f:
                manifest = json.load(f)
            
            version_url = next((v["url"] for v in manifest["versions"] if v["id"] == self.real_version), None)
            if not version_url:
                self.finished_signal.emit(False, "未在清单中找到该原版版本")
                return

            # 2. 确定实例专属目录
            instance_dir = os.path.join(self.mc_dir, "versions", self.instance_name)
            os.makedirs(instance_dir, exist_ok=True)
            instance_json_path = os.path.join(instance_dir, f"{self.instance_name}.json")

            # 3. 下载原版 JSON 并改造
            if not os.path.exists(instance_json_path):
                r = self.session.get(self.get_mirror_url(version_url), timeout=15, verify=False)
                r.raise_for_status()
                version_data = r.json()
                
                # 替换内部 ID
                version_data["id"] = self.instance_name
                # 删掉 inheritsFrom 防止启动时去找原版
                if "inheritsFrom" in version_data:
                    del version_data["inheritsFrom"]

                with open(instance_json_path, "w", encoding="utf-8") as f:
                    json.dump(version_data, f, indent=2, ensure_ascii=False)
            else:
                with open(instance_json_path, "r", encoding="utf-8") as f:
                    version_data = json.load(f)

            # 4. 收集下载任务
            tasks = []
            def add_task(url, out_dir, out_name):
                full_path = os.path.join(out_dir, out_name)
                if os.path.exists(full_path) and os.path.getsize(full_path) > 0:
                    return
                tasks.append((url, out_dir, out_name))

            # 【核心】Client 本体：存在实例目录中
            client_url = self.get_mirror_url(version_data["downloads"]["client"]["url"])
            add_task(client_url, instance_dir, f"{self.instance_name}.jar")
            
            # 【方案一核心】Libraries：存在全局 .minecraft/libraries 中
            # 修复 lwjgl.dll 缺失：除 artifact 外，必须下载 natives 对应的 classifier jar
            # （lwjgl.dll / lwjgl_opengl.dll / lwjgl_stb.dll 等就装在这些 jar 里，
            #   漏掉会让 RenderSystem 静态初始化失败，报 UnsatisfiedLinkError）
            for lib in version_data.get("libraries", []):
                lib_downloads = lib.get("downloads", {})
                download_items = []

                artifact = lib_downloads.get("artifact")
                if artifact:
                    download_items.append(artifact)

                # lib["natives"] 形如 {"windows": "natives-windows", "osx": "natives-macos", ...}
                # 取它的值去 classifiers 里找对应条目；个别 json 大小写不同，做兼容匹配
                classifiers = lib_downloads.get("classifiers", {}) or {}
                for native_key in lib.get("natives", {}) or {}:
                    classifier_name = lib["natives"][native_key]
                    item = classifiers.get(classifier_name)
                    if item is None:
                        lowered = classifier_name.lower()
                        for key, value in classifiers.items():
                            if key.lower() == lowered:
                                item = value
                                break
                    if item:
                        download_items.append(item)

                for item in download_items:
                    if not item.get("url") or not item.get("path"):
                        continue
                    lib_url = self.get_mirror_url(item["url"])
                    # 存到全局 libraries 目录
                    lib_full_path = os.path.join(self.mc_dir, "libraries", item["path"])
                    lib_dir = os.path.dirname(lib_full_path)
                    os.makedirs(lib_dir, exist_ok=True)
                    add_task(lib_url, lib_dir, os.path.basename(lib_full_path))

            # Assets 资源：存在全局 .minecraft/assets 中
            asset_index = version_data.get("assetIndex", {})
            if asset_index:
                index_id = asset_index.get("id")
                index_url = asset_index.get("url")
                index_path = os.path.join(self.mc_dir, "assets", "indexes", f"{index_id}.json")
                
                os.makedirs(os.path.dirname(index_path), exist_ok=True)
                if not os.path.exists(index_path):
                    r = self.session.get(self.get_mirror_url(index_url), timeout=15, verify=False)
                    r.raise_for_status()
                    with open(index_path, "wb") as f:
                        f.write(r.content)
                
                with open(index_path, "r", encoding="utf-8") as f:
                    index_data = json.load(f)
                
                for obj_name, obj_data in index_data.get("objects", {}).items():
                    obj_hash = obj_data["hash"]
                    asset_url = f"https://resources.download.minecraft.net/{obj_hash[:2]}/{obj_hash}"
                    asset_dir = os.path.join(self.mc_dir, "assets", "objects", obj_hash[:2])
                    os.makedirs(asset_dir, exist_ok=True)
                    add_task(asset_url, asset_dir, obj_hash)

            total = len(tasks)
            if total == 0:
                self.finished_signal.emit(True, "文件已全部存在，无需下载！")
                return

            # 5. 生成 aria2c 任务清单
            input_file = os.path.join(self.base_dir, "aria2_tasks.txt")
            with open(input_file, "w", encoding="utf-8") as f:
                for url, out_dir, out_name in tasks:
                    f.write(f"{url}\n")
                    f.write(f"  dir={out_dir}\n")
                    f.write(f"  out={out_name}\n")
                    f.write(f"  header=User-Agent: Mozilla/5.0\n")

            self.progress_signal.emit(0, total)

            # 6. 启动 aria2c (8 线程防封)
            cmd = [
                self.aria2_path,
                "-i", input_file,
                "-x", "8", 
                "-s", "8", 
                "-j", "16",
                "-k", "1M", 
                "-c",
                "--max-tries=10", 
                "--retry-wait=3", 
                "--timeout=15",
                "--auto-file-renaming=false", 
                "--check-certificate=false",
                "--show-console-readout=false", 
                "--summary-interval=0"
            ]

            # Windows隐藏aria2黑框配置
            startupinfo = None
            creationflags = 0
            if os.name == "nt":
                startupinfo = subprocess.STARTUPINFO()
                startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                startupinfo.wShowWindow = 0  # 隐藏窗口
                creationflags = subprocess.CREATE_NO_WINDOW
            
            process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="ignore",
                startupinfo=startupinfo,
                creationflags=creationflags
            )

            downloaded_count = 0
            error_msgs = []

            for line in process.stdout:
                if "Download complete:" in line:
                    downloaded_count += 1
                    self.progress_signal.emit(downloaded_count, total)
                elif "error" in line.lower() or "exception" in line.lower():
                    error_msgs.append(line.strip())

            process.wait()

            if os.path.exists(input_file):
                os.remove(input_file)

            if downloaded_count == total:
                self.finished_signal.emit(True, "全部文件下载完成！")
            else:
                real_error = error_msgs[0] if error_msgs else "部分文件下载失败（可能节点超时）"
                self.finished_signal.emit(False, f"部分文件缺失，请再点一次补齐！\n({real_error})")

        except Exception as e:
            self.finished_signal.emit(False, f"发生错误: {str(e)}")