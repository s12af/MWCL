import os
import json
import requests

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
save_path = os.path.join(BASE_DIR, "version_manifest.json")
url = "https://bmclapi2.bangbang93.com/mc/game/version_manifest.json"

print("正在下载中，请不要关闭窗口......")

# 1. 如果文件存在，直接删掉
if os.path.exists(save_path):
    try:
        os.remove(save_path)
    except Exception as e:
        print(f"删除旧文件失败，可能文件被占用了: {e}")

try:
    # 2. 发起请求并检查状态
    response = requests.get(url, timeout=10)
    response.raise_for_status()

    # 3. 解析数据
    data = response.json()

    # 4. 写入本地文件
    with open(save_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)

    print("下载完成！")

except Exception as e:
    print(f"下载失败: {e}")